"""
Room brief ("scheda stanza") kept up to date in the background (Phase 138 PR-5).

After a chat turn the orchestrator calls `schedule_room_brief_refresh`: it
returns at once and, when the turn's room has new facts, a background task asks
the summarizer model (`ModelRole.SUMMARIZER`) for the updated brief and writes
it to `projects/{project_id}/rooms/{room_id}`. The reply never waits for it and
never sees its errors.

Debounce, cheapest check first:
1. logged-in users only, `ROOM_BRIEF_ENABLED`;
2. the room's messages newer than the last summarized one (process-local
   watermark, like the in-memory ADK sessions) must include a user message with
   substance (not just "ok" / "sì" / "grazie") or an attachment. The watermark
   keeps that message's time, so only what was written since is read; the room's
   recent messages are read again without one (after a restart) or when more was
   written since than the chat window holds;
3. the model says whether anything changed, and the brief is written only when
   it differs from the stored one.
One refresh per room at a time: a turn that ends while its room is being
summarized marks it dirty and the running task summarizes again.

"Generale" (DEFAULT_ROOM_ID) is the brief of the whole home and of the rooms
the client mentioned but never created; it is refreshed for turns without an
active room, only in a project that already has its "Generale" room (no new
room chip appears in the client because of this task).
"""
import asyncio
import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from google.api_core.exceptions import FailedPrecondition, GoogleAPIError
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

from src.adk.background import run_in_background
from src.core.chat_timing import record_genai_usage
from src.core.config import settings
from src.core.models import (
    ModelRole,
    build_thinking_config,
    get_genai_client,
    get_max_output_tokens,
    get_model_id,
)
from src.prompts.components.room_brief import (
    GENERAL_SCOPE,
    ROOM_BRIEF_INSTRUCTION,
    ROOM_BRIEF_PROMPT,
    ROOM_SCOPE,
)
from src.repositories.conversation_repository import get_conversation_repository
from src.repositories.room_repository import get_room_repository
from src.schemas.room import DEFAULT_ROOM_ID, RoomBrief, RoomSchema
from src.services.reply_reading import is_acknowledgement
from src.services.room_mentions import message_rooms
from src.utils.data_sanitizer import sanitize_line, sanitize_values

logger = logging.getLogger(__name__)

_MESSAGE_MAX_CHARS = 1500
# Project-wide talk has no room tag to query by: it is picked from a wider window of the chat.
_GENERAL_WINDOW_FACTOR = 3
# Rooms remembered by one instance (oldest forgotten first: they are only summarized again).
_WATERMARK_MAX = 4096

_Key = tuple[str, str]  # (session_id, room_id)


@dataclass(frozen=True)
class _Mark:
    """The newest message already summarized, and when it was written (None: unknown)."""

    message_id: str
    at: datetime | None


# The mark of each room, least recently used first.
_watermark: OrderedDict[_Key, _Mark] = OrderedDict()
# Rooms being summarized, and those that got new turns meanwhile.
_running: dict[_Key, asyncio.Task[None]] = {}
_dirty: set[_Key] = set()
# The save of the newest turn's user message, per room, until a refresh waited for it.
_saves: dict[_Key, asyncio.Future[None]] = {}


class _BriefDraft(BaseModel):
    """`RoomBrief` as the model fills it. Gemini response_schema: no
    extra="forbid" and no exclusive bounds (see insight_engine.py); the limits
    are applied afterwards (`_fit_brief`)."""

    # Field order and names mirror RoomBrief; `_fit_brief` brings the values within its limits.
    floor_mq: float | None = Field(default=None, description="Superficie del pavimento in metri quadrati")
    walls_mq: float | None = Field(default=None, description="Superficie delle pareti in metri quadrati")
    height_m: float | None = Field(default=None, description="Altezza del soffitto in metri")
    length_m: float | None = Field(default=None, description="Lunghezza della stanza in metri")
    width_m: float | None = Field(default=None, description="Larghezza della stanza in metri")
    surfaces: str | None = Field(default=None, description="Pavimenti, pareti, soffitti: materiali e stato")
    systems: str | None = Field(default=None, description="Impianti elettrico, idraulico, riscaldamento")
    fixtures: str | None = Field(default=None, description="Porte, finestre, sanitari, elementi fissi")
    criticalities: list[str] = Field(default_factory=list, description="Criticità segnalate")
    decisions: list[str] = Field(default_factory=list, description="Decisioni prese dal cliente")
    open_questions: list[str] = Field(default_factory=list, description="Domande ancora aperte")


class _BriefUpdate(BaseModel):
    changed: bool = Field(description="true se i messaggi aggiungono o correggono fatti della scheda")
    brief: _BriefDraft
    summary: str | None = Field(default=None, description="Sintesi in una riga per l'indice delle stanze")


@dataclass(frozen=True)
class BriefTurn:
    """What the orchestrator knows at the end of a turn."""

    project_id: str
    session_id: str
    room_id: str | None  # active room at the end of the turn (None: no room chosen)
    is_guest: bool
    # The save of the turn's user message: /chat/stream writes it once the reply has
    # streamed, after the turn ends. The refresh reads the chat after it.
    user_message_saved: asyncio.Future[None] | None = None


def schedule_room_brief_refresh(turn: BriefTurn) -> asyncio.Task[None] | None:
    """Refresh the brief of the turn's room in the background; None when no
    refresh was started (guest, disabled, or a refresh of that room is running)."""
    if turn.is_guest or not settings.ROOM_BRIEF_ENABLED:
        return None
    key = (turn.session_id, turn.room_id or DEFAULT_ROOM_ID)
    if turn.user_message_saved is not None:
        # The newest turn's: a turn ending during a refresh is read by the next round.
        _saves[key] = turn.user_message_saved
    if key in _running:
        _dirty.add(key)
        return None
    task = run_in_background(_refresh_until_clean(turn, key), name="room_brief_refresh")
    _running[key] = task
    return task


def invalidate_room_brief_state(session_id: str, room_id: str | None = None) -> None:
    """Cancel pending background brief refreshes and purge watermarks for one room or a whole session."""
    keys = (
        [(session_id, room_id)]
        if room_id is not None
        else list(dict.fromkeys(k for k in (*_running, *_dirty, *_saves, *_watermark) if k[0] == session_id))
    )
    cancelled = 0
    for key in keys:
        task = _running.pop(key, None)
        if task is not None and not task.done():
            task.cancel()
            cancelled += 1
        _dirty.discard(key)
        _saves.pop(key, None)
        _watermark.pop(key, None)
    if keys:
        logger.info(
            "[RoomBrief] State invalidated",
            extra={"event": "room_brief_invalidated", "room_id": room_id, "cancelled_tasks": cancelled},
        )


async def _refresh_until_clean(turn: BriefTurn, key: _Key) -> None:
    try:
        while True:
            _dirty.discard(key)
            saved = _saves.pop(key, None)
            if saved is not None:
                # Waited, never raised (a failed save is logged where it fails), and bounded:
                # read too early, the message would sit behind the watermark (the reply) for good.
                await asyncio.wait({saved}, timeout=settings.ROOM_BRIEF_TIMEOUT_SECONDS)
            await _refresh(turn.project_id, *key)
            if key not in _dirty:
                return
    finally:
        # Same loop step as the dirty check (no await in between): a turn that
        # ends now either starts a new task or is summarized by this one.
        # Identity check prevents a cancelled task unwinding late from clobbering a new one.
        if _running.get(key) is asyncio.current_task():
            _running.pop(key, None)
            _saves.pop(key, None)


def _remember(key: _Key, mark: _Mark) -> None:
    _watermark[key] = mark
    _watermark.move_to_end(key)
    while len(_watermark) > _WATERMARK_MAX:
        _watermark.popitem(last=False)


def _fit_text(value: str | None, limit: int) -> str | None:
    return sanitize_line(value or "")[:limit] or None


def _fit_items(items: list[str]) -> list[str]:
    return [t for t in (_fit_text(i, 300) for i in items) if t][:20]


def _fit_measure(value: float | None, upper: float) -> float | None:
    return value if value is not None and 0 <= value <= upper else None


def _fit_dimension(value: float | None) -> float | None:
    """A room dimension in metres: above 0 and at most 100 (`RoomBrief`)."""
    return value if value is not None and 0 < value <= 100 else None


def _fit_brief(draft: _BriefDraft) -> RoomBrief:
    """The model's brief within RoomBrief's limits: an overlong text is cut and
    an impossible measure dropped, so one excess never freezes the brief."""
    return RoomBrief(
        floor_mq=_fit_measure(draft.floor_mq, 10_000),
        walls_mq=_fit_measure(draft.walls_mq, 10_000),
        height_m=_fit_measure(draft.height_m, 20),
        length_m=_fit_dimension(draft.length_m),
        width_m=_fit_dimension(draft.width_m),
        surfaces=_fit_text(draft.surfaces, 1000),
        systems=_fit_text(draft.systems, 1000),
        fixtures=_fit_text(draft.fixtures, 1000),
        criticalities=_fit_items(draft.criticalities),
        decisions=_fit_items(draft.decisions),
        open_questions=_fit_items(draft.open_questions),
    )


def _is_substantial(message: dict[str, Any]) -> bool:
    if message.get("role") != "user":
        return False
    if message.get("attachments"):
        return True
    text = " ".join(str(message.get("content") or "").split())
    return bool(text) and not is_acknowledgement(text)


@dataclass(frozen=True)
class _Talk:
    """A room's messages, and the ids of every message read, in chat order: the
    watermark may be a message read but not the room's (now named elsewhere).
    `window`: the ids of the recent chat window (the rest are older tagged messages)."""

    messages: list[dict[str, Any]]
    order: list[str]
    window: frozenset[str]


def _new_messages(talk: _Talk, watermark: str | None) -> list[dict[str, Any]]:
    """Messages after the watermark: all of them without one (a restart); the window's
    when it is no longer among the messages read (the chat moved past it: it is older)."""
    if watermark is None:
        return list(talk.messages)
    if watermark not in talk.order:
        return [m for m in talk.messages if str(m.get("id")) in talk.window]
    position = {message_id: i for i, message_id in enumerate(talk.order)}
    after = position[watermark]
    return [m for m in talk.messages if position.get(str(m.get("id")), -1) > after]


def _format_messages(messages: list[dict[str, Any]]) -> str:
    lines = []
    for m in messages:
        who = {"user": "Cliente", "assistant": "SYD"}.get(m.get("role", ""), "Strumento")
        text = sanitize_line(str(m.get("content") or ""))[:_MESSAGE_MAX_CHARS]
        attached = " [con allegati]" if m.get("attachments") else ""
        lines.append(f"{who}{attached}: {text}")
    return "\n".join(lines)


async def _no_messages() -> list[dict[str, Any]]:
    return []


def _ids(messages: list[dict[str, Any]]) -> list[str]:
    return [str(m["id"]) for m in messages if m.get("id")]


async def _messages_after(session_id: str, mark: _Mark | None) -> list[dict[str, Any]] | None:
    """The chat from the mark's message on. None: read the recent window instead
    (no mark or no time for it, or more messages since than the window holds)."""
    if mark is None or mark.at is None:
        return None
    return await get_conversation_repository().messages_since(
        session_id, mark.at, limit=settings.ROOM_BRIEF_HISTORY_MESSAGES * _GENERAL_WINDOW_FACTOR
    )


async def _room_history(
    project_id: str, session_id: str, room_id: str, since: list[dict[str, Any]] | None
) -> _Talk:
    """The talk of one room, oldest first.

    Project-wide talk is the messages tagged "generale" or with no room at all (an
    absent field cannot be queried), read from the recent window: a turn without a
    room refreshes right away, so its messages are among the newest ones. A user
    message that names exactly one room ("il bagno è 11 mq") is that room's talk,
    whatever chip it was sent with, as for the quote (`message_rooms`).

    `since` (`_messages_after`) holds everything written after the mark: it is then
    the window, and the room's older messages need no query of their own."""
    repo = get_conversation_repository()
    limit = settings.ROOM_BRIEF_HISTORY_MESSAGES
    general = room_id == DEFAULT_ROOM_ID
    if since is None:
        window, rooms, tagged = await asyncio.gather(
            repo.get_context(session_id, limit=limit * _GENERAL_WINDOW_FACTOR),
            get_room_repository().list_rooms(project_id),
            _no_messages() if general else repo.get_context(session_id, limit=limit, room_id=room_id),
        )
    else:
        window, rooms, tagged = since, await get_room_repository().list_rooms(project_id), []
    owner = message_rooms(window, rooms)
    if general:
        talk = [m for m in window if owner[id(m)] in (None, DEFAULT_ROOM_ID)]
        return _Talk(talk[-limit:], _ids(window), frozenset(_ids(window)))
    in_window = {m.get("id") for m in window}
    # Tagged messages older than the window come first, all the room's: the room they
    # name reads only the window, so there they would reach no room. Then the window.
    older = [m for m in tagged if m.get("id") not in in_window]
    recent = [m for m in window if owner[id(m)] == room_id]
    return _Talk([*older, *recent][-limit:], _ids([*older, *window]), frozenset(_ids(window)))


async def _ask_model(room: RoomSchema, messages: list[dict[str, Any]]) -> _BriefUpdate:
    label = sanitize_line(room.label)
    scope = GENERAL_SCOPE if room.room_id == DEFAULT_ROOM_ID else ROOM_SCOPE.format(room_label=label)
    prompt = ROOM_BRIEF_PROMPT.format(
        room_label=label,
        room_type=room.room_type,
        scope=scope,
        current_brief=json.dumps(
            sanitize_values(room.brief.model_dump(exclude_none=True), sanitize_line), ensure_ascii=False
        ),
        messages=_format_messages(messages),
    )
    model = get_model_id(ModelRole.SUMMARIZER)
    started = time.perf_counter()
    response = await get_genai_client().aio.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=ROOM_BRIEF_INSTRUCTION,
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=_BriefUpdate,
            max_output_tokens=get_max_output_tokens(ModelRole.SUMMARIZER),
            thinking_config=build_thinking_config(ModelRole.SUMMARIZER),
        ),
    )
    record_genai_usage("room_brief", model, (time.perf_counter() - started) * 1000, response)
    return _BriefUpdate.model_validate_json(response.text or "")


async def _refresh(project_id: str, session_id: str, room_id: str) -> None:
    """One refresh of one room. Never raises: the outcome is logged."""
    started = time.perf_counter()
    key = (session_id, room_id)
    outcome = "ok"
    seen: dict[str, str] = {}  # what the refresh read, for the log (nothing when it failed before)
    try:
        async with asyncio.timeout(settings.ROOM_BRIEF_TIMEOUT_SECONDS):
            outcome = await _refresh_room(project_id, session_id, room_id, key, seen)
    except TimeoutError:
        outcome = "timeout"
    except FailedPrecondition:
        # The room changed since it was read (rename, another refresh): the next turn retries.
        outcome = "conflict"
    except (GoogleAPIError, genai_errors.APIError, httpx.HTTPError, ValidationError) as exc:
        outcome = f"error:{type(exc).__name__}"
    (logger.info if outcome in ("ok", "unchanged", "no_new_facts", "no_room") else logger.warning)(
        "[RoomBrief] Refresh",
        extra={
            "event": "room_brief_refresh",
            "outcome": outcome,
            "session_id": session_id,
            "room_id": room_id,
            "duration_ms": round((time.perf_counter() - started) * 1000),
            **seen,
        },
    )


async def _refresh_room(
    project_id: str, session_id: str, room_id: str, key: _Key, seen: dict[str, str]
) -> str:
    mark = _watermark.get(key)
    since = await _messages_after(session_id, mark)
    seen["read"] = "window" if since is None else "since"
    if mark is not None and mark.at is not None and since is None:
        # Too far back, and it only gets further: read the window from now on, without
        # asking again. The mark itself stays where the last summary left it.
        _remember(key, _Mark(mark.message_id, None))
    # Nothing worth summarizing was written since the mark: no room needs reading.
    if mark is not None and since is not None and not any(
        _is_substantial(m) for m in since if m.get("id") != mark.message_id
    ):
        return "no_new_facts"
    rooms = get_room_repository()
    found, talk = await asyncio.gather(
        rooms.get_room_versioned(project_id, room_id), _room_history(project_id, session_id, room_id, since)
    )
    if found is None:
        return "no_room"
    room, version = found
    new = _new_messages(talk, mark.message_id if mark else None)
    if not any(_is_substantial(m) for m in new):
        return "no_new_facts"
    # The watermark moves to the newest message actually summarized.
    newest_id, newest_at = new[-1].get("id"), new[-1].get("timestamp")
    update = await _ask_model(room, new)
    brief = _fit_brief(update.brief)
    summary = sanitize_line(update.summary or "")[:200] or room.summary
    if update.changed and (brief != room.brief or summary != room.summary):
        await rooms.update_brief(project_id, room_id, brief=brief, summary=summary, expected_update_time=version)
        outcome = "ok"
    else:
        outcome = "unchanged"
    if isinstance(newest_id, str):
        _remember(key, _Mark(newest_id, newest_at if isinstance(newest_at, datetime) else None))
    return outcome
