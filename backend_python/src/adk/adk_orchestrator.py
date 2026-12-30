"""
ADK Orchestrator implementation.
Wraps the Vertex API Agent Engine runner into the BaseOrchestrator interface for drop-in compatibility.

Stream format: Data Stream Protocol v1 (compatible with Vercel AI SDK v6 / @ai-sdk/react v3).
Protocol: https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol#data-stream-protocol
"""
import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

# Documented ADK import path (adk.dev RunConfig); StreamingMode is re-exported
# there without being listed in __all__.
from google.adk.agents.invocation_context import LlmCallsLimitExceededError
from google.adk.agents.run_config import (
    RunConfig,
    StreamingMode,  # pyright: ignore[reportPrivateImportUsage]
    ToolThreadPoolConfig,
)
from google.adk.events import Event, EventActions
from google.adk.sessions import BaseSessionService, Session
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError

from src.adk.agents import syd_orchestrator
from src.adk.app_factory import APP_NAME, SydRunner, build_app
from src.adk.background import run_in_background
from src.adk.filters import MASKED_REPLY, StreamingOutputGuard, filter_agent_output, sanitize_before_agent
from src.adk.session import get_artifact_service, get_session_service
from src.adk.session_context import (
    ACTIVE_ROOM_STATE_KEY,
    CARD_EVENT_STATE_KEY,
    CARD_PENDING_STATE_KEY,
    HOUSE_QUOTE_STATE_KEY,
    HOUSE_STATE_KEY,
    ROOMS_STATE_KEY,
    TURN_MESSAGE_STATE_KEY,
    house_quote_entry,
    room_index_entry,
    session_context_delta,
    turn_message_entry,
)
from src.adk.turn_reading import RESTORED_CONTEXT_PREFIX, RESTORED_TOOL_PREFIX
from src.adk.video_attachments import (
    UNREADABLE_VIDEOS_STATE_KEY,
    is_media_rejection,
    prepare_video_parts,
    skipped_model_note,
    skipped_notice_text,
    video_uris_in,
)
from src.core.chat_timing import current_turn
from src.core.context import bind_session
from src.core.exceptions import (
    AppException,
    DocumentNotScannableError,
    DocumentRejectedError,
    DocumentScanUnavailableError,
    ImageTooLargeError,
)
from src.core.media_policy import MAX_TURN_MEDIA_BYTES
from src.db.firebase_client import get_async_firestore_client
from src.repositories.conversation_repository import get_conversation_repository
from src.repositories.room_repository import get_room_repository
from src.schemas.room import RoomSchema
from src.services.base_orchestrator import BaseOrchestrator
from src.services.card_event import CARD_EVENT_TEXTS
from src.services.chat_attachments import turn_photos
from src.services.confirmation_service import confirmation_state
from src.services.house_facts import read_house_line
from src.services.model_armor.document_scan import ensure_pdf_is_safe
from src.services.photo_question_store import read_photo_questions
from src.services.quote_drafts import read_quote_status
from src.services.quote_state import QuoteStatus
from src.services.room_brief import BriefTurn, schedule_room_brief_refresh
from src.services.room_mentions import lists_photos_of_several_rooms, room_named_by
from src.services.room_photo_vision import measured_at
from src.tools.room_tools import brief_lines, media_label, room_of
from src.utils.circuit_breaker import vertex_ai_breaker
from src.utils.data_sanitizer import sanitize_input, sanitize_line, sanitize_values
from src.utils.download import MediaBudget, MediaBudgetExceededError, download_session_media, session_media_path
from src.utils.security import detect_image_type
from src.utils.stream_protocol import (
    redact_chunk,
    stream_active_room,
    stream_artifact_event,
    stream_data,
    stream_error,
    stream_notice,
    stream_status,
    stream_tool_call,
    stream_tool_result,
    stream_ui_widget,
    text_delta_chunk,
    to_ui_message_stream,
)
from src.utils.vision_image import prepare_vision_image

logger = logging.getLogger(__name__)

# Token streaming + bounded agentic loop (audit F-18):
# - streaming_mode=SSE: first words reach the user as Gemini produces them
# - max_llm_calls=12: hard ceiling against runaway tool-call loops
# - tool_thread_pool_config: parallel thread pool for sync/blocking tool helpers
_RUN_CONFIG = RunConfig(
    streaming_mode=StreamingMode.SSE,
    max_llm_calls=12,
    tool_thread_pool_config=ToolThreadPoolConfig(),
)

# What the client reads while a tool runs: one line for every tool of the agents,
# never the name of the function. The chat shows about 40 characters.
_TOOL_STATUS_MESSAGES: dict[str, str] = {
    "assign_media_to_room": "Syd sta sistemando i file nelle stanze...",
    "check_service_area": "Syd sta controllando la tua zona...",
    "get_company_info": "Syd sta cercando i dati dell'azienda...",
    "get_room_context": "Syd sta rileggendo i dati della stanza...",
    "list_project_files": "Syd sta guardando i tuoi file...",
    "rename_room": "Syd sta rinominando la stanza...",
    "request_login": "Syd sta preparando l'accesso...",
    "retrieve_knowledge": "Syd sta consultando le normative...",
    "save_contact_phone": "Syd sta salvando il tuo numero...",
    "select_room": "Syd sta aprendo la stanza giusta...",
    "show_project_gallery": "Syd sta aprendo la tua galleria...",
    "generate_render": "Syd sta generando il tuo rendering (potrebbe volerci un momento)...",
    "suggest_quote_items": "Syd sta preparando le voci del tuo preventivo...",
}


def _tool_status_message(fname: str) -> str:
    """User-facing Italian status message shown while a tool runs."""
    return _TOOL_STATUS_MESSAGES.get(fname, "Syd ci sta lavorando...")

# data-notice code for attached videos the model could not use (frontend: ChatWidget)
VIDEO_SKIPPED_NOTICE = "VIDEO_SKIPPED"

# Longest wait for the card of a draft before the turn (`_card_pending`): it only feeds a log.
_CARD_READ_TIMEOUT_S = 1.0


@dataclass(frozen=True)
class _VideosRefused:
    """Yielded by the turn runner when the model refused the videos and the turn
    is retried without them. `notice` is the full user-facing text: it also
    counts the videos already skipped before the call (the UI shows only the
    latest notice)."""

    notice: str


_APP_NAME = APP_NAME

# History restored into a new ADK session: the last _HISTORY_MESSAGES chat
# messages plus the tool results between them (render URLs, room analysis, quote
# items live only there), read from a larger window. Tool results are capped.
_HISTORY_FETCH_LIMIT = 60
_HISTORY_MESSAGES = 30
_TOOL_RESULT_MAX_CHARS = 2000

@dataclass(frozen=True)
class SyncMarker:
    """What the in-memory session of THIS instance reflects of Firestore."""

    reply_id: str | None  # newest assistant reply it contains (None: no reply yet)
    history_revision: int  # `sessions/{id}.historyRevision` when it was restored


# (user_id, session_id) → SyncMarker. Process-local like the sessions themselves:
# a key is present exactly while this instance holds the session. When Firestore
# has a newer reply (another instance served later turns) or a new history
# revision (a chat was merged into this one), the session is rebuilt from
# Firestore (see `_stream_events`).
_synced_marker: dict[tuple[str, str], SyncMarker] = {}


def _is_session_not_found(exc: BaseException) -> bool:
    return type(exc).__name__ == "SessionNotFoundError" or "Session not found" in str(exc)


async def _get_session(session_service: BaseSessionService, user_id: str, session_id: str) -> Session | None:
    try:
        return await session_service.get_session(app_name=_APP_NAME, user_id=user_id, session_id=session_id)
    except Exception as e:
        if _is_session_not_found(e):
            return None
        raise


def _carried_state_for_resync(
    state: dict[str, Any],
    held: SyncMarker | None,
    stored: SyncMarker | None,
) -> dict[str, Any] | None:
    """Carry ADK session state across a stale resync only when historyRevision matches.

    When historyRevision changed (chat merge or chat clear on another container),
    drop stale cached state so the rebuilt session starts cleanly from Firestore.
    """
    if held is not None and stored is not None and stored.history_revision != held.history_revision:
        return None
    return dict(state)


async def invalidate_adk_session(user_id: str, session_id: str) -> None:
    """Remove any in-memory ADK session and sync marker for ``(user_id, session_id)``."""
    _synced_marker.pop((user_id, session_id), None)
    try:
        await get_session_service().delete_session(
            app_name=_APP_NAME, user_id=user_id, session_id=session_id
        )
    except Exception as exc:
        if not _is_session_not_found(exc):
            raise
    logger.info("[ADK] Invalidated in-memory session")


@dataclass(frozen=True)
class _RestoreContext:
    """What a restored session gets besides the messages (Phase 138 PR-5): the
    room index, the brief of the active room and the media labels. The project
    files (for the labels) are read only when the history has attachments."""

    session_id: str
    rooms: list[RoomSchema]
    active_room_id: str | None
    files_by_path: dict[str, dict[str, Any]] = field(default_factory=dict)


def _restore_context(session_id: str, rooms: list[RoomSchema] | None, room_id: str | None) -> _RestoreContext:
    return _RestoreContext(session_id=session_id, rooms=rooms or [], active_room_id=room_id)


async def _turn_message_room(user_id: str, session_id: str) -> str | None:
    """The room `select_room` left on the turn's message in the session state (it tags
    and untags it as rooms are picked), None for none. Read once after the run: parallel
    calls finish in any order, and the state holds the last word."""
    session = await _get_session(get_session_service(), user_id, session_id)
    entry = session.state.get(TURN_MESSAGE_STATE_KEY) if session is not None else None
    room_id = entry.get("room_id") if isinstance(entry, dict) else None
    return room_id if isinstance(room_id, str) else None


async def _files_by_path(session_id: str) -> dict[str, dict[str, Any]]:
    """Project files by Storage path, for the attachment labels. Never raises:
    unreadable files only cost the labels, never the history."""
    files: dict[str, dict[str, Any]] = {}
    try:
        for doc in await get_room_repository().list_files(session_id):
            path = (doc.get("metadata") or {}).get("storage_path")
            if isinstance(path, str):
                files[path] = doc
    except GoogleAPIError as e:
        logger.warning(f"[ADK] Could not read the project files for the restore: {type(e).__name__}")
    return files


def _media_label_for(doc: dict[str, Any] | None, file_type: str, room_labels: dict[str, str]) -> str:
    """`[Foto <file_id> · <stanza>]` of a media, from its `files` document (None:
    not registered). Same label in a live turn and in a restored history."""
    room_id = room_of(doc)
    return media_label(
        (doc or {}).get("type") or file_type,
        (doc or {}).get("id"),
        room_labels.get(room_id, room_id) if room_id else None,
    )


def _restore_note(context: _RestoreContext, history: list[dict[str, Any]]) -> str | None:
    """Room index and active room brief, read first by the restored session."""
    if not context.rooms:
        return None
    by_id = {r.room_id: r for r in context.rooms}
    active_id = context.active_room_id or next(
        (m["room_id"] for m in reversed(history) if m.get("room_id") in by_id), None
    )
    active = by_id.get(active_id or "")
    lines = [
        f"{RESTORED_CONTEXT_PREFIX}: la conversazione riprende dopo una pausa del servizio]",
        "Stanze del progetto: " + ", ".join(f"{sanitize_line(r.label)} ({r.room_id})" for r in context.rooms),
        f"Stanza attiva: {sanitize_line(active.label)}" if active else "Stanza attiva: nessuna",
    ]
    if active is not None:
        brief = brief_lines(active, open_questions=True)
        lines += [f"Scheda della stanza {sanitize_line(active.label)}:", *brief] if brief else []
    return "\n".join(lines)


def _attachment_labels(msg: dict[str, Any], context: _RestoreContext) -> list[str]:
    """`[Foto f_123 · Bagno]` for each media of a user message, as in a live turn."""
    attachments = msg.get("attachments")
    if not isinstance(attachments, dict):
        return []
    labels = {r.room_id: r.label for r in context.rooms}
    found = []
    for kind, key in (("image", "images"), ("video", "videos"), ("document", "documents")):
        for ref in attachments.get(key) or []:
            path = session_media_path(ref if isinstance(ref, str) else None, context.session_id)
            found.append(_media_label_for(context.files_by_path.get(path or ""), kind, labels))
    return found


def _clean_tool_result(text: str) -> str:
    """A stored tool result, cleaned value by value: in its JSON text a line break or
    an invisible character is an escape, which the patterns would not recognise."""
    try:
        value = json.loads(text)
    except ValueError:
        return sanitize_input(text)
    return json.dumps(sanitize_values(value, sanitize_input), ensure_ascii=False)


def _history_events(history: list[dict[str, Any]], context: _RestoreContext | None = None) -> list[Event]:
    """ADK events for Firestore messages: the last _HISTORY_MESSAGES user /
    assistant messages and the tool results between them; with a restore
    context, first a note with the room index and the active room's brief, and
    the media labels of each user message.

    Assistant replies are authored by the root agent with role "model": under
    any other author ADK would replay them to the model as user text
    ("For context: [assistant] said: ..."). Tool results go in as context notes
    (their function calls are not stored, so they cannot be replayed as such).
    """
    def text_of(m: dict[str, Any]) -> str:
        text = m["content"].strip() if isinstance(m.get("content"), str) else ""
        # Firestore keeps the raw text: cleaned here as in a live turn.
        if m.get("role") == "tool":
            text = _clean_tool_result(text)
        elif m.get("role") == "user":
            text = sanitize_input(text)
        labels = _attachment_labels(m, context) if context is not None and m.get("role") == "user" else []
        return "\n".join([text, *labels]).strip()

    # From the newest back, so only the messages the model will read are cleaned.
    window: list[tuple[dict[str, Any], str]] = []
    chat_messages = 0
    for m in reversed(history):
        if m.get("role") not in ("user", "assistant", "tool") or not (text := text_of(m)):
            continue
        window.append((m, text))
        chat_messages += m["role"] != "tool"
        if chat_messages == _HISTORY_MESSAGES:
            break
    while window and window[-1][0]["role"] == "tool":
        window.pop()  # a tool result before the first message
    if not window:
        return []
    window.reverse()
    stamp = int(time.time() * 1000)
    note = _restore_note(context, [m for m, _ in window]) if context is not None else None
    items = ([("note", note)] if note else []) + [(m["role"], text) for m, text in window]
    events = []
    for idx, (kind, text) in enumerate(items):
        if kind == "assistant":
            author, role = syd_orchestrator.name, "model"
        else:
            author = role = "user"
            if kind == "tool":
                text = f"{RESTORED_TOOL_PREFIX} usato in precedenza]\n{text[:_TOOL_RESULT_MAX_CHARS]}"
        events.append(Event(
            invocation_id=f"history_restore_{stamp}_{idx}",
            author=author,
            content=types.Content(role=role, parts=[types.Part(text=text)]),
            actions=EventActions(),
        ))
    return events


async def _rehydrate_session(
    session_service: BaseSessionService,
    session: Session,
    session_id: str,
    context: _RestoreContext | None = None,
) -> str | None:
    """Re-inject the Firestore history into a freshly created ADK session, so the
    agent continues mid-conversation after a restart or on another instance.

    Returns the id of the newest assistant reply in Firestore (the sync marker).
    """
    history = await get_conversation_repository().get_context(session_id, limit=_HISTORY_FETCH_LIMIT)
    if context is not None and any(m.get("attachments") for m in history):
        context = replace(context, files_by_path=await _files_by_path(session_id))
    events = _history_events(history, context)
    # One at a time: the append order is the order the model reads.
    for event in events:
        await session_service.append_event(session, event)
    logger.info(
        f"[ADK] Injected {len(events)} history events into restored session",
        extra={"rooms": len(context.rooms) if context else 0},
    )
    return next((m.get("id") for m in reversed(history) if m.get("role") == "assistant"), None)


async def _open_restored_session(
    session_service: BaseSessionService,
    user_id: str,
    session_id: str,
    state: dict[str, Any] | None = None,
    context: _RestoreContext | None = None,
) -> Session:
    """Create the ADK session and restore its Firestore history; records the sync
    marker. A half-built session never survives: if the restore fails it is
    deleted, so the next turn tries again instead of answering without history."""
    session = await session_service.create_session(
        app_name=_APP_NAME, user_id=user_id, session_id=session_id, state=state
    )
    try:
        # The revision before the history: a merge landing in between leaves the
        # marker behind, so the next turn rebuilds again.
        revision = await get_conversation_repository().history_revision(session_id)
        reply_id = await _rehydrate_session(session_service, session, session_id, context)
    except Exception:
        await session_service.delete_session(app_name=_APP_NAME, user_id=user_id, session_id=session_id)
        raise
    _synced_marker[(user_id, session_id)] = SyncMarker(reply_id, revision)
    return session


def _is_stale(held: SyncMarker | None, stored: SyncMarker | None) -> bool:
    """Whether Firestore moved on from the in-memory session: a new history
    revision, or a reply it does not have. No reply in the read window (a burst
    of tool rows) says nothing about other instances."""
    if held is None or stored is None:
        return False
    if stored.history_revision != held.history_revision:
        return True
    return stored.reply_id is not None and stored.reply_id != held.reply_id


async def _firestore_marker(session_id: str) -> SyncMarker | None:
    """Newest assistant reply and history revision in Firestore; None when they
    cannot be read (the turn then trusts the in-memory session). Never raises."""
    repo = get_conversation_repository()
    try:
        reply_id, revision = await asyncio.gather(
            repo.latest_assistant_message_id(session_id), repo.history_revision(session_id)
        )
    except Exception:
        logger.warning("[ADK] Could not check the session for newer turns", exc_info=True)
        return None
    return SyncMarker(reply_id, revision)


async def _project_rooms(session_id: str) -> list[RoomSchema] | None:
    """Rooms of the project for the room index; None when they cannot be read
    (the session keeps the index of the previous turn). Never raises."""
    try:
        return await get_room_repository().list_rooms(session_id)
    except (GoogleAPIError, ValidationError) as e:
        logger.warning(f"[ADK] Could not read the project rooms: {type(e).__name__}")
        return None


async def _house_quote(session_id: str) -> dict[str, Any] | None:
    """Where the house quote stands, for the session block; None when it cannot
    be read (the turn goes on without the line). A read error never fails the turn."""
    try:
        db = get_async_firestore_client()
        view, asked = await asyncio.gather(read_quote_status(db, session_id), read_photo_questions(db, session_id))
        return house_quote_entry(view, question_open=bool(asked.open))
    # ValueError: bad service-account credentials or a malformed stored version;
    # GoogleAuthError: no default credentials. Firestore down: GoogleAPIError.
    except (GoogleAPIError, GoogleAuthError, ValueError) as e:
        logger.warning(f"[ADK] Could not read the house quote: {type(e).__name__}")
        return None


async def _card_pending(session_id: str, house_quote: Awaitable[dict[str, Any] | None]) -> bool | None:
    """Whether the confirmation card of the draft still asks the client something,
    for the quote step (session state, `CARD_PENDING_STATE_KEY`). Read before the
    turn, alongside its other reads: no tool of the turn has written the card yet,
    and nothing of it runs while the reply streams. None without a draft, or when
    it cannot be read in time. Never fails the turn: the value only feeds a log."""
    entry = await house_quote
    if not entry or entry.get("status") != QuoteStatus.DRAFT:
        return None
    try:
        async with asyncio.timeout(_CARD_READ_TIMEOUT_S):
            card = await confirmation_state(session_id)
    # Slow; Firestore down; no credentials; a malformed spec (ValueError); the store's errors.
    except (TimeoutError, GoogleAPIError, GoogleAuthError, ValueError, AppException) as e:
        logger.warning(f"[ADK] Could not read the confirmation card: {type(e).__name__}")
        return None
    except Exception:  # noqa: BLE001 - a bug here must not fail the turn; logged with its trace
        logger.error("[ADK] Confirmation card read failed", exc_info=True)
        return None
    return any(section.pending for section in card.sections)


def _normalized_mime(mime: str | None) -> str:
    """"Image/PNG; charset=x" -> "image/png"."""
    return (mime or "").split(";", 1)[0].strip().lower()


def _looks_like_pdf(data: bytes) -> bool:
    """PDF readers accept the "%PDF-" header anywhere in the first 1024 bytes."""
    return b"%PDF-" in data[:1024]


# What the model reads in place of a PDF the safety scan did not let through
# (SYD-SEC-08): it tells the client why, without guessing at the content.
def _document_not_read_note(reason: str) -> str:
    """The refusal's own message (what to fix, how to reach SYD), for the model to relay."""
    return (
        f"\n[Documento non letto. Motivo da riferire al cliente con parole tue, contatti compresi: {reason} "
        "In alternativa può riassumerne il contenuto in chat.]\n"
    )


_PHOTO_TOO_LARGE_NOTE = (
    "\n[Foto non letta: supera i 50 megapixel. Non descriverne il contenuto: di' al cliente che questa foto "
    "non è stata letta e chiedigli di rimandarla più piccola.]\n"
)

_FILE_OVER_LIMIT_NOTE = (
    "\n[File non letto: gli allegati di questo messaggio superano insieme il peso massimo. Non descriverne il "
    "contenuto: di' al cliente che questo file non è stato letto e chiedigli di rimandarlo in un altro messaggio.]\n"
)


async def _media_label_part(ref: str, file_type: str, session_id: str, room_labels: dict[str, str]) -> types.Part:
    """`[Foto <file_id> · <stanza>]` before a media of the turn: the model knows
    which file and which room it is looking at, and passes the id to the room
    tools. Never the URL: a signed URL is a bearer credential and expires."""
    doc: dict[str, Any] | None = None
    path = session_media_path(ref, session_id)
    if path:
        try:
            doc = await get_room_repository().find_file_by_storage_path(session_id, path)
        except GoogleAPIError as e:
            # The label falls back to "senza stanza": the media itself still goes to the model.
            logger.warning(f"[ADK] Could not look up a media of the turn: {type(e).__name__}")
    return types.Part(text=f"\n{_media_label_for(doc, file_type, room_labels)}\n")


# The model stopped before any text (output cap, safety block, empty reply) and no
# tool ran: without this the client sees nothing at all.
NO_REPLY_MESSAGE = (
    "Non sono riuscito a rispondere. Riprova, magari scrivendo la richiesta in modo diverso o più breve."
)
NO_REPLY_AFTER_SIGNAL_MESSAGE = "Non sono riuscito a rispondere. Riprova."  # a card signal: nothing was typed


class _TurnText:
    """Visible assistant text of one turn, streamed token by token.

    Output guardrails run on complete text: the leak filter on what has been
    accumulated (StreamingOutputGuard, per model call) and Model Armor on the
    final aggregated response. When either replaces text that was already
    streamed, the whole message is retracted with a `data-redact` part carrying
    the safe text ("stream-then-verify"); after a retraction every update is
    sent as a new redact so the shown message stays authoritative.

    With `stream=False` (OUTPUT_GUARDRAIL_STREAMING off: verify-then-stream)
    partial chunks are ignored and each model call's text is sent only from the
    final response, i.e. after Model Armor approved it.

    `feed_partial` / `feed_final` return the UI chunks to emit.
    """

    def __init__(self, stream: bool = True) -> None:
        self._stream = stream
        self.text = ""
        self.redacted = False
        self._guard = StreamingOutputGuard()
        self._call_retracted = False

    def _append(self, released: str) -> list[dict[str, Any]]:
        if not released:
            return []
        self.text += released
        return [redact_chunk(self.text)] if self.redacted else [text_delta_chunk(released)]

    def _retract(self, replacement: str) -> list[dict[str, Any]]:
        if self._call_retracted:
            return []
        self._call_retracted = True
        shown_this_call = len(self._guard.emitted)
        self.text = self.text[: len(self.text) - shown_this_call] + replacement
        self.redacted = True
        return [redact_chunk(self.text)]

    def feed_partial(self, chunk: str) -> list[dict[str, Any]]:
        if not self._stream:
            return []
        released = self._guard.feed(chunk)
        if self._guard.tripped:
            return self._retract(MASKED_REPLY)
        return self._append(released)

    async def feed_final(self, final_text: str) -> list[dict[str, Any]]:
        guard = self._guard
        if not guard.started:
            # Nothing was streamed for this model call (e.g. input blocked by
            # Model Armor, or a non-streaming response): filter the whole text.
            out = self._append(await filter_agent_output(final_text))
        elif self._call_retracted:
            out = []
        elif final_text != guard.raw:
            # An after-model guardrail replaced the streamed reply.
            out = self._retract(await filter_agent_output(final_text))
        else:
            tail = guard.finish()
            out = self._retract(MASKED_REPLY) if guard.tripped else self._append(tail)
        self._guard = StreamingOutputGuard()
        self._call_retracted = False
        return out


class ADKOrchestrator(BaseOrchestrator):
    def __init__(self):
        # The Gemini backend (AI Studio vs Vertex AI, project, region) is chosen by
        # the google-genai client from GOOGLE_GENAI_USE_VERTEXAI /
        # GOOGLE_CLOUD_PROJECT / GOOGLE_CLOUD_LOCATION. A `vertexai.init()` call
        # here used to cost ~14s of import time (google-cloud-aiplatform) on every
        # cold start while having no effect on the ADK model client.
        # App (plugins, history compaction, context cache) from app_factory, shared
        # with the evals; SydRunner compacts the history after the reply, not before
        # the end of the stream.
        self.runner = SydRunner(
            app=build_app(),
            session_service=get_session_service(),
            artifact_service=get_artifact_service(),
        )

    async def stream_chat(
        self,
        request: Any,       # ChatRequest
        user_session: Any,  # UserSession
        background_tasks: Any = None,  # FastAPI BackgroundTasks (unused here, required by BaseOrchestrator)
        user_message_saved: asyncio.Future[None] | None = None,  # /chat/stream's save of the user message
    ) -> AsyncIterator[str]:
        """
        Public streaming entry point.

        `_stream_events` yields v6 UI message chunk dicts; `to_ui_message_stream`
        serializes them as the AI SDK v6 SSE protocol (start / text-start /
        text-delta / text-end / finish / [DONE]) that `@ai-sdk/react` parses.

        A single stable `assistant_msg_id` is generated up front and used BOTH
        as the v6 `start.messageId` (so the SDK adopts it) AND as the Firestore
        document id when the assistant message is persisted. Aligning the two
        identities removes the post-turn id swap that re-mounts the bubble and
        causes flicker.
        """
        assistant_msg_id = uuid.uuid4().hex
        bind_session(request.session_id)
        turn = current_turn()
        outcome = "ok"
        # Set when the client goes away: ADK then seals the turn in the session
        # (a tool call left open gets an INVOCATION_ABORTED response), so the
        # next turn never finds an orphan function_call (audit F-13).
        abort_signal = asyncio.Event()
        try:
            async with aclosing(to_ui_message_stream(
                self._stream_events(
                    request, user_session, background_tasks, assistant_msg_id,
                    user_message_saved=user_message_saved, abort_signal=abort_signal,
                ),
                message_id=assistant_msg_id,
            )) as chunks:
                try:
                    async for sse in chunks:
                        if turn is not None:
                            turn.mark("first_chunk")
                        yield sse
                except (GeneratorExit, asyncio.CancelledError):
                    # Set before `aclosing` closes the chain down to the ADK
                    # runner, which reads it while closing.
                    abort_signal.set()
                    raise
        except (GeneratorExit, asyncio.CancelledError):
            # Starlette closes the generator or cancels its task (anyio) when the
            # client goes away.
            outcome = "client_disconnected"
            logger.info("chat_turn_aborted", extra={"event": "chat_turn_aborted"})
            raise
        except Exception:
            if abort_signal.is_set():
                # Winding the turn down after the client left failed (e.g. ADK
                # sealing it): nobody is listening, so log it and end quietly.
                outcome = "client_disconnected"
                logger.warning(
                    "chat_turn_aborted: winding down the turn failed",
                    extra={"event": "chat_turn_aborted"}, exc_info=True,
                )
                return
            outcome = "error"
            raise
        finally:
            if turn is not None:
                turn.mark("finish")
                turn.emit(outcome=outcome)

    async def _stream_events(
        self,
        request: Any,       # ChatRequest
        user_session: Any,  # UserSession
        background_tasks: Any = None,  # FastAPI BackgroundTasks (unused here, required by BaseOrchestrator)
        assistant_msg_id: str | None = None,  # stable id shared with start.messageId + Firestore doc id
        user_message_saved: asyncio.Future[None] | None = None,  # the room briefs read the chat after it
        abort_signal: asyncio.Event | None = None,  # set by stream_chat when the client goes away
    ) -> AsyncGenerator[dict, None]:
        """
        Main streaming chat method for Vertex AI Agent Builder.

        Yields v6 UI message **chunk dicts** (via the `stream_protocol` helpers);
        lifecycle framing and SSE serialization are added by `to_ui_message_stream`.

        Responsibilities:
        - Use the already verified user_session (H1 fix)
        - Session + conversation history loading via ADK Session Service
        - Multimodal handling (GCS images/video integration)
        - Native ADK Runner execution (Agent Engine)
        """
        from src.core.config import settings

        session_id = request.session_id
        user_id = user_session.uid
        # Room of this turn, already checked against the project by /chat/stream:
        # tool results and the reply are tagged with it, like the user message.
        room_id = getattr(request, "room_id", None)
        sent_room_id = room_id  # the chip the message was sent with: select_room never changes it
        room_selected = False

        # 0. Stream status immediately to unlock UI
        async for chunk in stream_status("Syd sta analizzando la tua richiesta..."):
            yield chunk

        # Extract user message from the messages array
        user_message_text = ""
        # A hidden signal (e.g. the card confirmed): the agent reads the backend's fixed
        # words, never the text the client sent with it.
        event = getattr(request, "event", None)
        if event in CARD_EVENT_TEXTS:
            user_message_text = CARD_EVENT_TEXTS[event]
        elif hasattr(request, "messages") and request.messages:
            last_msg_content = request.messages[-1].content
            user_message_text = last_msg_content if isinstance(last_msg_content, str) else str(last_msg_content)

        sanitized_input = await sanitize_before_agent(user_message_text or "")
        # FIX: Use the client's session_id to ensure chats don't mix up across projects
        session_id = getattr(request, "session_id", "default-session")

        is_guest = user_session.is_guest
        sync_key = (user_id, session_id)
        # When this instance already holds the session, check in parallel with the
        # profile lookup whether another instance served newer turns.
        firestore_marker_task = (
            asyncio.create_task(_firestore_marker(session_id)) if sync_key in _synced_marker else None
        )
        # Room index (session block and media labels), read alongside the profile lookup.
        rooms_task = asyncio.create_task(_project_rooms(session_id))
        # The house quote (status, PRV, revision) for a registered user: a guest has none.
        quote_task = None if is_guest else asyncio.create_task(_house_quote(session_id))
        # The card of a draft, for the quote step: read once the quote is known, before the turn.
        card_task = None if quote_task is None else asyncio.create_task(_card_pending(session_id, quote_task))
        # What the house already holds (town, floors, lift), so the quote agent does not ask it.
        house_task = None if is_guest else asyncio.create_task(read_house_line(session_id))
        # Check if phone is already on file (avoids asking again in quote flow)
        phone_on_file = False
        if not is_guest:
            try:
                _db = get_async_firestore_client()
                _user_doc = await _db.collection("users").document(user_id).get()
                phone_on_file = bool((_user_doc.to_dict() or {}).get("phone")) if _user_doc.exists else False
            except Exception:  # noqa: BLE001
                pass  # Non-fatal: agent will ask for phone if lookup fails
        turn = current_turn()
        if turn is not None:
            turn.mark("user_profile_ready")

        logger.info(f"[ADK] Session context: is_guest={is_guest}, phone_on_file={phone_on_file}")
        # Login state, phone and session id reach the model through the session
        # state (session_context → the agents' dynamic instruction), not the user message.
        context_delta: dict[str, Any] = session_context_delta(
            is_guest=is_guest, phone_on_file=phone_on_file, session_id=session_id
        )
        # Rooms of the project and the room chosen in the client (already checked
        # against the project); without a chip the room picked by `select_room`
        # in an earlier turn stays active.
        rooms = await rooms_task
        room_labels = {r.room_id: r.label for r in rooms or []}
        if rooms is not None:
            context_delta[ROOMS_STATE_KEY] = [
                room_index_entry(r.room_id, r.label, r.room_type, r.summary, measured_at=measured_at(r)) for r in rooms
            ]
        if room_id:
            context_delta[ACTIVE_ROOM_STATE_KEY] = room_id
        # Not yet in Firestore while the turn runs (saved after the stream): the
        # quote tool adds it to the history it reads.
        # Written every turn: None clears the last turn's signal.
        context_delta[CARD_EVENT_STATE_KEY] = event if event in CARD_EVENT_TEXTS else None
        context_delta[TURN_MESSAGE_STATE_KEY] = turn_message_entry(
            request.messages[-1].id if getattr(request, "messages", None) else None, room_id,
            turn_photos(request, session_id),
        )
        if quote_task is not None:
            # None when unreadable: written anyway, so last turn's status does not linger.
            context_delta[HOUSE_QUOTE_STATE_KEY] = await quote_task
        context_delta[HOUSE_STATE_KEY] = await house_task if house_task else None  # None clears the last turn's

        # Apply the Sandwich Defense boundary delimiters to the clean input
        delimited_input = f"###\n{sanitized_input}\n###"

        # Multimodal Injection & Triage Trigger
        content_parts = [types.Part(text=delimited_input)]

        media_urls = getattr(request, "media_urls", []) or []
        video_uris = getattr(request, "video_file_uris", []) or []
        media_types = getattr(request, "media_types", []) or []

        # Every file is held in memory:
        # each is read once (keyed by Storage path: two signed URLs of a file
        # differ), and all together they stay under the turn's byte limit.
        media_by_file: dict[str, tuple[int, str]] = {}
        for i, url in enumerate(media_urls):
            media_by_file.setdefault(session_media_path(url, session_id) or url, (i, url))
        media_budget = MediaBudget(MAX_TURN_MEDIA_BYTES)

        # Optimized Media Fetching: Parallelize using asyncio.gather
        async def fetch_media(i, url, mime=None):
            try:
                hinted_mime = mime or (media_types[i] if i < len(media_types) else None)
                default_kind = "document" if hinted_mime == "application/pdf" else "image"
                # Read by Storage path, only among this session's files (a URL
                # of another project or bucket is refused).
                (image_bytes, stored_mime), label_part = await asyncio.gather(
                    download_session_media(url, session_id, budget=media_budget),
                    _media_label_part(url, default_kind, session_id, room_labels),
                )
                final_mime = _normalized_mime(hinted_mime or stored_mime)
                # The bytes decide, not the client's hint: a PDF sent as "image/png"
                # or "application/PDF" is still a PDF to the model (SYD-SEC-08).
                if _looks_like_pdf(image_bytes):
                    final_mime = "application/pdf"
                if not (final_mime == "application/pdf" or final_mime.startswith("image/")):
                    # A stored type missing or generic ("application/octet-stream"):
                    # an image is still recognised by its own bytes.
                    final_mime = detect_image_type(image_bytes[:16]) or final_mime
                if not (final_mime == "application/pdf" or final_mime.startswith("image/")):
                    logger.warning(f"[ADK] Media {i} dropped: unsupported type {final_mime[:60]!r}")
                    return None
                if default_kind != "document" and final_mime == "application/pdf":
                    label_part = await _media_label_part(url, "document", session_id, room_labels)
                logger.info(f"[ADK] Fetched media {i}: {len(image_bytes)} bytes ({final_mime})")
                if final_mime == "application/pdf":
                    # SYD-SEC-08: scanned right before the model reads it, also when
                    # it reached Storage without the upload route (dashboard). The
                    # model reads exactly what was scanned: a large PDF, its parts.
                    try:
                        scanned = await ensure_pdf_is_safe(image_bytes)
                    except (DocumentRejectedError, DocumentNotScannableError, DocumentScanUnavailableError) as refused:
                        logger.warning(f"[ADK] Document {i} not given to the model: {refused.error_code}")
                        return [label_part, types.Part(text=_document_not_read_note(refused.message))]
                    if len(scanned) > 1:
                        return [
                            label_part,
                            types.Part(text=f"\n[Documento diviso in {len(scanned)} parti, in ordine di pagina]\n"),
                            *(types.Part(inline_data=types.Blob(mime_type=final_mime, data=part)) for part in scanned),
                        ]
                if final_mime.startswith("image/"):
                    try:
                        image_bytes, final_mime = await prepare_vision_image(image_bytes, final_mime)
                    except ImageTooLargeError as refused:
                        logger.warning(f"[ADK] Photo {i} not given to the model: {refused.error_code}")
                        return [label_part, types.Part(text=_PHOTO_TOO_LARGE_NOTE)]
                # The label goes before the media: "[Foto f_123 · Bagno]" / "[Documento ...]".
                media_part = types.Part(inline_data=types.Blob(mime_type=final_mime, data=image_bytes))
                return [label_part, media_part]
            except MediaBudgetExceededError as e:
                logger.warning(f"[ADK] Media {i} not given to the model: {e}")
                kind = "document" if hinted_mime == "application/pdf" else "image"
                return [
                    await _media_label_part(url, kind, session_id, room_labels),
                    types.Part(text=_FILE_OVER_LIMIT_NOTE),
                ]
            except Exception as e:  # noqa: BLE001
                # Never log the URL: it is a signed URL (a bearer credential).
                logger.error(f"Failed to fetch media {i}: {type(e).__name__}: {e}")
                return None

        # Media in parallel (TaskGroup, Python 3.12+: auto-cancels on exception):
        # - videos are passed by gs:// reference after a Storage check; an unusable
        #   one is dropped with a notice instead of failing the turn (video_attachments.py)
        # - images are downloaded and sent inline
        if media_urls:
            logger.info(f"[ADK] Parallel fetching {len(media_by_file)} media items...")
        async with asyncio.TaskGroup() as tg:
            videos_task = tg.create_task(prepare_video_parts(
                video_uris,
                session_id=session_id,
                bucket_name=settings.FIREBASE_STORAGE_BUCKET or "",
                vertex=bool(settings.GOOGLE_GENAI_USE_VERTEXAI),
                clips=getattr(request, "video_clips", None) or (),
            ))
            task_objs = [tg.create_task(fetch_media(i, url)) for i, url in media_by_file.values()]
        videos = videos_task.result()

        # Each video gets its label too, right before it.
        video_labels = await asyncio.gather(*(
            _media_label_part((p.file_data.file_uri if p.file_data else None) or "", "video", session_id, room_labels)
            for p in videos.parts
        ))
        for label_part, video_part in zip(video_labels, videos.parts, strict=True):
            content_parts.extend((label_part, video_part))
        if videos.skipped:
            content_parts.append(
                skipped_model_note(len(videos.skipped), reupload_helps=not videos.only_unsupported)
            )
            notice = skipped_notice_text(current=len(videos.skipped), unsupported=videos.only_unsupported)
            async for chunk in stream_notice(VIDEO_SKIPPED_NOTICE, notice):
                yield chunk

        for t in task_objs:
            p_list = t.result()
            if p_list is not None:
                if isinstance(p_list, list):
                    content_parts.extend(p_list)
                else:
                    content_parts.append(p_list)

        try:
            # Ensure session exists — ADK raises SessionNotFoundError otherwise
            session_service = get_session_service()
            session = await _get_session(session_service, user_id, session_id)
            # The freshness check ran alongside the profile lookup and media fetch.
            firestore_marker = await firestore_marker_task if firestore_marker_task is not None else None

            # Another instance served newer turns (Firestore has a reply this
            # session does not) or a chat was merged/cleared: rebuild it from
            # Firestore instead of answering from an outdated history. Its state
            # (e.g. refused videos) carries over only when historyRevision matches.
            carried_state: dict[str, Any] | None = None
            held_marker = _synced_marker.get(sync_key)
            if session is not None and _is_stale(held_marker, firestore_marker):
                logger.info("[ADK] Stale session resynced")
                carried_state = _carried_state_for_resync(session.state, held_marker, firestore_marker)
                await session_service.delete_session(app_name=_APP_NAME, user_id=user_id, session_id=session_id)
                _synced_marker.pop(sync_key, None)
                session = None

            if session is None:
                # InMemorySessionService loses everything on restart and is not
                # shared between instances: continue from the Firestore history.
                session = await _open_restored_session(
                    session_service, user_id, session_id, carried_state,
                    _restore_context(session_id, rooms, room_id),
                )
                logger.info("Created new ADK session")

            if turn is not None:
                turn.mark("adk_session_ready")
            # Read alongside media and session; None (no draft, a guest) clears last turn's value.
            context_delta[CARD_PENDING_STATE_KEY] = await card_task if card_task is not None else None
            turn_text = _TurnText(stream=settings.OUTPUT_GUARDRAIL_STREAMING)
            pending_saves: list[asyncio.Task[bool]] = []
            accumulated_tool_calls = []
            # tool_name → call_ids in call order, to correlate a function_response
            # that comes without an id (ADK may not preserve it); a queue so two
            # parallel calls of the same tool keep their own ids.
            pending_tool_calls: dict[str, list[str]] = {}
            try:
                # Pass user message directly via new_message parameter (ADK 1.x API)
                if not content_parts:
                    # ADK requires at least one part for a new_message to be valid
                    content_parts = [types.Part(text="[No content]")]

                actual_message = types.Content(role="user", parts=content_parts)
                logger.info(f"[ADK] Starting run_async. Parts: {len(content_parts)}")

                async def _run_with_session_recovery(
                    message: types.Content, state_delta: dict[str, Any] | None = None
                ):
                    """
                    Yields ADK events, with a one-time session recovery fallback.
                    If SessionNotFoundError surfaces mid-stream (e.g. race condition after
                    server restart), we recreate the session, re-inject history from
                    Firestore and retry run_async exactly once.
                    Every run carries this turn's session context (`context_delta`).
                    """
                    nonlocal session
                    for attempt in range(2):
                        try:
                            # aclosing: when the client goes away the runner is closed
                            # at once, with abort_signal already set, so ADK seals the
                            # turn (open tool calls answered INVOCATION_ABORTED).
                            async with aclosing(self.runner.run_async(
                                session_id=session_id,
                                user_id=user_id,
                                new_message=message,
                                state_delta={**context_delta, **(state_delta or {})},
                                run_config=_RUN_CONFIG,
                                abort_signal=abort_signal,
                            )) as events:
                                async for event in events:
                                    yield event
                            return  # success — no retry needed
                        except Exception as run_err:
                            if abort_signal is not None and abort_signal.is_set():
                                raise  # # The client went away: closing, not failing. No recovery, no chunk, no breaker failure.
                            is_session_err = (
                                type(run_err).__name__ == "SessionNotFoundError"
                                or "Session not found" in str(run_err)
                                or "session" in str(run_err).lower() and "not found" in str(run_err).lower()
                            )
                            if is_session_err and attempt == 0:
                                logger.warning(
                                    f"[ADK] SessionNotFoundError mid-stream on attempt {attempt+1} "
                                    "— recreating session and retrying.",
                                    extra={"restored": True},
                                )
                                try:
                                    session = await _open_restored_session(
                                        session_service, user_id, session_id,
                                        # The turn's room (its chip, or the first room select_room
                                        # gave a turn without one); room_id moves with every select_room.
                                        context=_restore_context(session_id, rooms, getattr(request, "room_id", None)),
                                    )
                                except Exception as recovery_err:  # noqa: BLE001
                                    logger.error(f"[ADK] Session recovery failed: {recovery_err}")
                                    raise run_err from None  # surface original error, not the recovery failure
                                # retry loop continues (attempt=1)
                            else:
                                raise  # second attempt or non-session error

                async def _forget_refusal(previous: list[str]) -> None:
                    """Undo the record of refused videos (state-only event: no content,
                    authored by "user", so neither the prompt nor agent routing see it)."""
                    try:
                        current = await session_service.get_session(
                            app_name=_APP_NAME, user_id=user_id, session_id=session_id
                        )
                        if current is not None:
                            await session_service.append_event(current, Event(
                                invocation_id=f"video_guard_undo_{int(time.time() * 1000)}",
                                author="user",
                                actions=EventActions(state_delta={UNREADABLE_VIDEOS_STATE_KEY: previous}),
                            ))
                    except Exception:
                        logger.warning("[ADK] Could not clear the refused-video record", exc_info=True)

                async def _run_turn():
                    """Events of the turn. When the model refuses the request before
                    producing anything (corrupt video, unsupported codec, a video of
                    an earlier message deleted since) and the request carries videos,
                    the turn is retried once without them: the user loses the videos,
                    not the reply, and the breaker does not count the user's bad file
                    as a Vertex failure.

                    The refused URIs go into the session state, so VideoGuardPlugin
                    keeps them out of every later request (ADK has already stored this
                    message, video included, in the session). They stay recorded only
                    if the turn then works without them; if the retry fails too, the
                    videos were not the cause and the record is undone."""
                    started = False
                    try:
                        async with aclosing(_run_with_session_recovery(actual_message)) as events:
                            async for event in events:
                                started = True
                                yield event
                    except genai_errors.ClientError as exc:
                        state = getattr(session, "state", None) or {}
                        recorded = list(state.get(UNREADABLE_VIDEOS_STATE_KEY) or [])
                        history = video_uris_in(
                            e.content for e in (getattr(session, "events", None) or []) if e.content
                        )
                        earlier = [u for u in history if u not in recorded and u not in videos.uris]
                        refusable = [*videos.uris, *earlier]
                        if started or not refusable or not is_media_rejection(exc):
                            raise
                        logger.warning(
                            "[ADK] Model refused the request with videos; retrying the turn without them",
                            extra={"status": exc.code, "videos": len(refusable)},
                        )
                        yield _VideosRefused(notice=skipped_notice_text(
                            current=len(videos.skipped) + len(videos.uris), earlier=len(earlier)
                        ))
                        retry_started = False
                        try:
                            async with aclosing(_run_with_session_recovery(
                                types.Content(role="user", parts=[skipped_model_note(len(refusable))]),
                                state_delta={UNREADABLE_VIDEOS_STATE_KEY: [*recorded, *refusable]},
                            )) as retry_events:
                                async for event in retry_events:
                                    retry_started = True
                                    yield event
                        except Exception:
                            if not retry_started:
                                await _forget_refusal(recorded)
                            raise

                # ── Circuit Breaker: Vertex AI ─────────────────────────────────
                # If Vertex AI has been failing repeatedly, open the circuit and
                # return a user-friendly degraded response without hammering the
                # downstream service.
                # NOTE: Session creation/history injection above is intentionally
                # outside the breaker scope — those are Firestore operations, not
                # Vertex AI calls. Only run_async failures count toward the breaker.
                if not await vertex_ai_breaker.before_call():
                    if turn is not None:
                        turn.set_outcome("circuit_open")
                    async for chunk in stream_error(
                        "Il servizio AI è temporaneamente non disponibile. "
                        "Riprova tra qualche minuto."
                    ):
                        yield chunk
                    return

                # An error or a question already reached the client.
                answered_otherwise = False
                model_error: str | None = None
                try:
                    # 180s hard timeout (3 minutes) — image generation and agent logic can be slow.
                    # This ensures a clean error message reaches the client if it truly hangs.
                    # aclosing: a client that goes away closes the turn's events at once.
                    async with asyncio.timeout(180), aclosing(_run_turn()) as turn_events:
                        logger.info(
                            "[ADK] Calling run_async. "
                            f"parts={len(actual_message.parts or [])}, restored={session is not None}"
                        )

                        async for event in turn_events:
                            if isinstance(event, _VideosRefused):
                                async for chunk in stream_notice(VIDEO_SKIPPED_NOTICE, event.notice):
                                    yield chunk
                                continue
                            logger.debug(f"[ADK] Event: {getattr(event, 'event_type', 'content')}")
                            if isinstance(code := getattr(event, "error_code", None), str):
                                model_error = code
                            # ── Handle Interrupts (HITL) ──
                            if getattr(event, "event_type", None) == "interrupt":
                                answered_otherwise = True
                                payload = {
                                    "type": "interrupt",
                                    "payload": getattr(event, "payload", {})
                                }
                                async for chunk in stream_data(payload):
                                    yield chunk
                                continue

                            # ── Handle Content (Text & Tools) ──
                            if event.content and event.content.parts:
                                # Partial events (token streaming) only carry text to
                                # forward; tool calls/results are handled once, on the
                                # final aggregated event (ADK executes only those).
                                is_partial = getattr(event, "partial", None) is True
                                texts: list[str] = [
                                    p.text for p in event.content.parts
                                    if p.text and getattr(p, "thought", None) is not True
                                ]
                                has_text = bool(texts)
                                has_fc = not is_partial and any(
                                    hasattr(p, 'function_call') and p.function_call for p in event.content.parts
                                )
                                has_fr = not is_partial and any(
                                    hasattr(p, 'function_response') and p.function_response for p in event.content.parts
                                )

                                # ── Tool Calls ──
                                # Internal ADK routing tools (transfer_to_agent) must NOT be
                                # streamed to the AI SDK client — they have no matching result
                                # call_id, which corrupts the SDK's internal tool-call state
                                # and causes the UI to hang waiting for a result that never comes.
                                INTERNAL_ADK_TOOLS = {"transfer_to_agent"}

                                if has_fc:
                                    for part in event.content.parts:
                                        if hasattr(part, 'function_call') and part.function_call:
                                            fc = part.function_call

                                            # Skip internal ADK tools entirely
                                            if fc.name in INTERNAL_ADK_TOOLS:
                                                logger.debug(f"[ADK] Suppressing internal tool call: {fc.name}")
                                                continue

                                            call_id = getattr(fc, 'call_id', None) or getattr(fc, 'id', None) or str(uuid.uuid4())

                                            # fc.name is Optional in the genai types; a function call
                                            # without a name is degenerate, but fall back so the key/
                                            # stream args stay str-typed.
                                            fname = fc.name or "unknown_tool"

                                            # Track call_id so tool results can be correlated
                                            pending_tool_calls.setdefault(fname, []).append(call_id)

                                            status_msg = _tool_status_message(fname)

                                            async for chunk in stream_status(status_msg):
                                                yield chunk
                                            async for chunk in stream_tool_call(call_id, fname, fc.args or {}):
                                                yield chunk

                                            accumulated_tool_calls.append({
                                                "id": call_id,
                                                "name": fc.name,
                                                "args": fc.args or {},
                                                "function": {
                                                    "name": fc.name,
                                                    "arguments": fc.args or {}
                                                }
                                            })

                                # ── Tool Results ──
                                if has_fr:
                                    for part in event.content.parts:
                                        if hasattr(part, 'function_response') and part.function_response:
                                            fr = part.function_response

                                            # Skip internal ADK tool results (no client-side call to match)
                                            if getattr(fr, 'name', None) in INTERNAL_ADK_TOOLS:
                                                logger.debug(f"[ADK] Suppressing internal tool result: {fr.name}")
                                                continue

                                            # Resolve call_id: try ADK attribute first, then our tracked mapping
                                            queued = pending_tool_calls.get(getattr(fr, 'name', None) or '')
                                            call_id = (
                                                getattr(fr, 'call_id', None)
                                                or getattr(fr, 'id', None)
                                                or (queued.pop(0) if queued else None)
                                                or 'unknown'
                                            )
                                            # Ensure response is JSON-serializable (ADK may return protobuf MapComposite)
                                            raw_response = fr.response
                                            if raw_response is not None and hasattr(raw_response, '__iter__') and not isinstance(raw_response, (dict, list, str)):
                                                raw_response = dict(raw_response)

                                            logger.info(
                                                f"[ADK] Tool result: name={getattr(fr, 'name', '?')}, "
                                                f"call_id={call_id}, response_type={type(raw_response).__name__}"
                                            )
                                            async for chunk in stream_tool_result(call_id, raw_response):
                                                yield chunk

                                            # The agent moved the conversation to another room:
                                            # the rest of the turn is tagged with it and the
                                            # client's room chip follows.
                                            if (
                                                getattr(fr, "name", None) == "select_room"
                                                and isinstance(raw_response, dict)
                                                and raw_response.get("status") == "success"
                                                and isinstance(raw_response.get("room_id"), str)
                                            ):
                                                room_id = raw_response["room_id"]
                                                room_selected = True
                                                async for chunk in stream_active_room(room_id):
                                                    yield chunk

                                            # ── Persist Tool Result to Firestore ──
                                            # Saved concurrently: the next model call (which
                                            # reads this result) must not wait on Firestore.
                                            # save_message logs and swallows its own errors.
                                            content_str = (
                                                json.dumps(raw_response, default=str)
                                                if isinstance(raw_response, dict) else str(raw_response)
                                            )
                                            pending_saves.append(run_in_background(
                                                get_conversation_repository().save_message(
                                                    session_id=session_id,
                                                    role="tool",
                                                    content=content_str,
                                                    tool_call_id=call_id,
                                                    timestamp=datetime.now(UTC),
                                                    room_id=room_id,
                                                    user_id=user_id,
                                                    is_guest=is_guest,
                                                )
                                            ))

                                    # ── UiWidget Events (ADK 1.27+) ──
                                # Tools call tool_context.render_ui_widget(UiWidget(...))
                                # which populates event.actions.render_ui_widgets.
                                # We stream each widget as a structured data event so
                                # the frontend can render native UI components.
                                render_widgets = getattr(
                                    getattr(event, "actions", None),
                                    "render_ui_widgets",
                                    None,
                                ) or []
                                for widget in render_widgets:
                                    widget_data = {
                                        "id": getattr(widget, "id", ""),
                                        "provider": getattr(widget, "provider", "syd"),
                                        "payload": getattr(widget, "payload", {}),
                                    }
                                    logger.info(
                                        f"[ADK] UiWidget received: id={widget_data['id']}, "
                                        f"provider={widget_data['provider']}"
                                    )
                                    async for chunk in stream_ui_widget(widget_data):
                                        yield chunk

                                # ── Artifact Delta Events (ADK 1.27+) ──
                                # Tools call tool_context.save_artifact(filename, part)
                                # which populates event.actions.artifact_delta.
                                # We notify the frontend so it can refresh media panels.
                                artifact_delta = getattr(
                                    getattr(event, "actions", None),
                                    "artifact_delta",
                                    None,
                                ) or {}
                                for filename, version in artifact_delta.items():
                                    logger.info(
                                        f"[ADK] Artifact saved: '{filename}' v{version}"
                                    )
                                    async for chunk in stream_artifact_event(
                                        {"filename": filename, "version": version}
                                    ):
                                        yield chunk

                                (logger.debug if is_partial else logger.info)(
                                    "ADK Event received",
                                    extra={
                                        "author": getattr(event, "author", "unknown"),
                                        "has_text": has_text,
                                        "has_fc": has_fc,
                                        "has_fr": has_fr,
                                        "ui_widgets": len(render_widgets),
                                        "artifact_delta": len(artifact_delta),
                                    }
                                )

                                # ── Text Responses ──
                                if has_text:
                                    if is_partial:
                                        out = [c for t in texts for c in turn_text.feed_partial(t)]
                                    else:
                                        out = await turn_text.feed_final("".join(texts))
                                    if out and turn is not None:
                                        turn.mark("first_text")
                                    for chunk in out:
                                        yield chunk
                            else:
                                logger.debug("ADK event has no content or parts")

                    # Generator completed without exception — record success
                    await vertex_ai_breaker.on_success()

                except TimeoutError:
                    answered_otherwise = True
                    if turn is not None:
                        turn.set_outcome("timeout")
                    await vertex_ai_breaker.on_failure(
                        TimeoutError("run_async timed out after 180s")
                    )
                    logger.error("[ADK] run_async timed out after 180s")
                    async for chunk in stream_error("Syd ha impiegato troppo tempo a rispondere. Riprova tra poco."):
                        yield chunk

                # A message sent without a room is saved after the stream (/chat/stream reads
                # body.room_id) with the room select_room left on it, the one the quote read.
                if room_selected and not sent_room_id:
                    request.room_id = await _turn_message_room(user_id, session_id)

                # --- LOCAL PERSISTENCE BRIDGE (Save Assistant) ---
                # Tool results first, so they sort before the assistant message.
                if pending_saves:
                    waited = time.perf_counter()
                    await asyncio.gather(*pending_saves)
                    if turn is not None:
                        turn.add_persist((time.perf_counter() - waited) * 1000)
                full_response = turn_text.text
                wrote = bool(full_response.strip())
                if not (wrote or answered_otherwise):
                    tools_ran = bool(accumulated_tool_calls)
                    logger.warning(
                        "chat_turn_without_reply",
                        extra={"event": "chat_turn_without_reply", "model_error": model_error, "tools_ran": tools_ran},
                    )
                    # With a tool already run, "Riprova" would run it again: logged only.
                    if not tools_ran:
                        if turn is not None:
                            turn.set_outcome("no_reply")
                        signal = getattr(request, "event", None) in CARD_EVENT_TEXTS
                        async for chunk in stream_error(NO_REPLY_AFTER_SIGNAL_MESSAGE if signal else NO_REPLY_MESSAGE):
                            yield chunk
                if wrote or accumulated_tool_calls:
                    persist_started = time.perf_counter()
                    try:
                        repo = get_conversation_repository()
                        assistant_timestamp = datetime.now(UTC)
                        saved = await repo.save_message(
                            session_id=session_id,
                            role="assistant",
                            content=full_response,
                            tool_calls=accumulated_tool_calls if accumulated_tool_calls else None,
                            timestamp=assistant_timestamp,
                            room_id=None if lists_photos_of_several_rooms(full_response) else room_id,
                            message_id=assistant_msg_id,
                            user_id=user_id,
                            is_guest=is_guest,
                        )
                        # Firestore and the in-memory session now share this reply.
                        # On a failed save the marker stays on the last reply Firestore
                        # has, so the next turn does not throw this session away.
                        if saved:
                            held = _synced_marker.get(sync_key, SyncMarker(None, 0))
                            _synced_marker[sync_key] = replace(held, reply_id=assistant_msg_id)
                            # The room brief catches up with this turn in the background:
                            # the stream ends now, the summarizer reads the saved messages.
                            brief_room = room_id or (getattr(session, "state", None) or {}).get(ACTIVE_ROOM_STATE_KEY)
                            schedule_room_brief_refresh(BriefTurn(
                                project_id=session_id, session_id=session_id, room_id=brief_room, is_guest=is_guest,
                                user_message_saved=user_message_saved,
                            ))
                            # "Il bagno è 8 mq" is the bathroom's talk whatever chip it was sent
                            # with (`message_rooms`): that brief catches up too.
                            named = room_named_by(user_message_text, rooms or [])
                            if named is not None and named != brief_room:
                                schedule_room_brief_refresh(BriefTurn(
                                    project_id=session_id, session_id=session_id, room_id=named, is_guest=is_guest,
                                    user_message_saved=user_message_saved,
                                ))
                        logger.info("[Repo] Saved assistant message")
                    except Exception as e:  # noqa: BLE001
                        logger.error(f"Failed to persist assistant message: {e}")
                    if turn is not None:
                        turn.add_persist((time.perf_counter() - persist_started) * 1000)
            except LlmCallsLimitExceededError:
                # Per-turn guard hit (max_llm_calls): Vertex AI is healthy, so never trip the global circuit breaker.
                if turn is not None:
                    turn.set_outcome("llm_calls_limit")
                logger.warning("ADK max_llm_calls limit reached on turn")
                async for chunk in stream_error(
                    "La richiesta ha richiesto troppi passaggi: riprova formulando un passo alla volta."
                ):
                    yield chunk
            except Exception as _inner_exc:
                if abort_signal is not None and abort_signal.is_set():
                    raise  # # The client went away: closing, not failing. No recovery, no chunk, no breaker failure.
                if turn is not None:
                    turn.set_outcome("error")
                await vertex_ai_breaker.on_failure(_inner_exc)
                logger.exception("Inner ADK run_async error captured")
                async for chunk in stream_error("Errore durante la generazione della risposta AI."):
                    yield chunk
        except Exception:
            if abort_signal is not None and abort_signal.is_set():
                raise  # # The client went away: closing, not failing. No recovery, no chunk, no breaker failure.
            if turn is not None:
                turn.set_outcome("error")
            logger.exception("Outer ADKOrchestrator execution error.")
            async for chunk in stream_error("Impossibile connettersi all'assistente Sydney."):
                yield chunk



    async def health_check(self) -> bool:
        """Verifies if the Vertex AI ADK backend is accessible by listing sessions."""
        try:
            session_service = get_session_service()
            # Attempt a lightweight Firestore read to verify connectivity
            await session_service.list_sessions(user_id="__healthcheck__", app_name=_APP_NAME)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[ADKOrchestrator] Health check failed: {e}")
            return False
