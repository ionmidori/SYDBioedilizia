import asyncio
import logging
import re
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from textwrap import shorten
from typing import Any

import httpx
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.cloud.storage.exceptions import DataCorruption
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import BaseModel, Field, ValidationError
from src.core.chat_timing import is_max_tokens, record_genai_usage
from src.core.config import settings
from src.core.exceptions import ChatFrozen
from src.core.models import ModelRole, build_thinking_config, get_genai_client, get_max_output_tokens, get_model_id
from src.core.money import to_decimal
from src.db.firebase_client import get_async_firestore_client
from src.repositories.conversation_repository import ConversationRepository
from src.repositories.room_repository import get_room_repository
from src.repositories.spec_store import CHAT_SPEC_KEY, chat_on_card, get_spec_store
from src.schemas.assembly_library import AssemblyLibrary
from src.schemas.intervention_spec import ClientRequest, PrezzarioLine, RoomInterventionSpec, StoredAdminCheck
from src.schemas.quote import ManualWorkItem, QuoteAiWarning, QuoteItem, QuoteRequest
from src.schemas.room import DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, ROOM_TYPES, PhotoEstimate, RoomSchema
from src.schemas.site_details import SiteDetails
from src.services.assembly_library import load_library
from src.services.card_event import CARD_EVENT_TEXTS
from src.services.client_requests import (
    asked_out,
    constraints,
    merge_requests,
    with_constraints,
    without_requests,
)
from src.services.condition_sources import with_sourced_conditions
from src.services.insight_engine import InsightAnalysis, InsightEngineError, SKUItemSuggestion, get_insight_engine
from src.services.intervention_expansion import (
    MAX_QTY,
    MIN_QTY,
    TAKEN_OUT_AGAIN_KIND,
    ExpandedLine,
    Expansion,
    ExpansionWarning,
    as_window_package,
    calculated_notes,
    conflicting_measures,
    measure_sources,
    prices_windows,
    repeated_packages,
    resolve_measures,
    spec_from_analysis,
)
from src.services.package_choices import choice_texts, package_choice_checks, settled_analysis, settled_choices
from src.services.photo_doubts import photo_questions, question_note, waiting_card_note
from src.services.photo_measurement import (
    MeasurementFailedError,
    MeasurementPendingError,
    MeasurementTimedOutError,
    known_measurement,
    measure_photo_once,
    photo_hash,
)
from src.services.photo_question_store import read_photo_questions, settle_photo_questions
from src.services.prezzario_fallback import price_unmapped
from src.services.pricing_service import PricingService
from src.services.quote_build import (
    BuiltDraft,
    UnitBuild,
    build_draft_keeping,
    expand_checked,
    expand_stored_spec,
    price_book_units,
    section_skus,
    without_removed,
)
from src.services.quote_carry_over import CarriedSections, CurrentQuote, priced_labels
from src.services.quote_change_check import QuoteChange, asks_quote_change
from src.services.quote_diff import adds_works, only_asked_goes, only_drops
from src.services.quote_dossier import gather_dossier_inputs
from src.services.quote_drafts import DraftSaveOutcome, read_current_quote, read_quote_status, save_ai_draft
from src.services.quote_followup import ProposalStaged, proposed_room_ids, stage_proposal
from src.services.quote_proposal import ProposalDraft
from src.services.quote_room_scope import MessageScope, RoomScopeKind, RoomScopeUnavailable, classify_room_scope
from src.services.quote_state import ai_draft_action
from src.services.quote_step import NEEDS_DETAILS, SEND_BUTTON
from src.services.quoted_works import (
    QuotedWorks,
    add_quoted_works,
    quoted_works,
    reduced_works,
    team_line_note,
    works_block,
)
from src.services.reply_reading import (
    asks_removal,
    is_acknowledgement,
    names_taken_out,
    takes_it_out,
    takes_removal_back,
    takes_this_room_out,
)
from src.services.room_aggregation import load_rules
from src.services.room_archive import is_archived, last_activity
from src.services.room_measures import measures_covered
from src.services.room_mentions import message_rooms
from src.services.room_photo_vision import photo_estimate_block, schedule_room_vision
from src.services.room_sku_domain import excluded_domains
from src.services.site_details import remember_site, with_site_checks
from src.services.spec_confirmation import (
    WINDOWS_CHECK,
    apply_confirmations,
    capped_checks,
    choice_check_items,
    choice_checks,
    confirmations_only,
    expansion_inputs,
    has_unconfirmed_measures,
    proposal_notes,
    same_confirmations,
    unassigned_note,
    window_check_items,
    windows_note,
)
from src.services.window_measures import (
    about_windows,
    groups_note,
    other_questions,
    photo_rows,
    reserve_notice,
    unasked_notes,
    unit_windows,
    windows_need_the_photo,
)
from src.tools import quote_rounds
from src.tools.message_photos import rooms_by_media_path, rooms_of_media
from src.tools.quota import (
    QuotaExceededError,
    QuotaNotAvailableError,
    QuotaReservation,
    QuotaUnavailableError,
    check_quota,
    quota_denial,
    reserve_quota,
)
from src.tools.quote_rounds import LastRound, client_messages_since, gate_line, last_quote_call_index, last_round
from src.tools.room_tools import brief_lines, room_of, select_room
from src.utils.data_sanitizer import sanitize_block, sanitize_line
from src.utils.datetime_utils import utc_now
from src.utils.download import MediaUnavailableError, download_session_media, session_media_path
from src.vision.measure_room import RoomMeasurements, format_measurements_for_insight

logger = logging.getLogger(__name__)

# Messages read to build the quote: enough for a long, multi-room conversation.
# Each one is cut to 500 chars in the summary (build_chat_summary), so the text
# stays far below the model's context.
_QUOTE_HISTORY_MESSAGES = 150
# Photos/videos sent inline to the InsightEngine: the most recent ones (per room
# when the project has rooms). A long chat can hold dozens, and every one is
# downloaded and sent in a single request.
_QUOTE_MEDIA_MAX = 8
# After a slow photo, how long the quote reads the room's others to find one already measured.
_KNOWN_LOOKUP_SECONDS = 3.0
# How long the quote waits for the comparison of a photo with its render.
_DELTA_TIMEOUT_SECONDS = 20.0


class SuggestQuoteItemsInput(BaseModel):
    model_config = {"extra": "forbid"}
    session_id: str = Field(..., description="The ID of the current chat session")
    project_id: str | None = Field(None, description="Optional: ID of the project associated with the session")
    user_id: str | None = Field(None, description="Optional: UID of the user")

def build_chat_summary(history: list[dict[str, Any]], limit_chars: int = 500) -> str:
    """
    Extracts a readable summary from chat history, truncating long messages.
    One line per message: a message cannot hold a line that looks like another role's.
    Pattern: QUANTITY_SURVEYOR.md
    """
    lines = []
    for msg in history:
        role = msg.get("role", "user")
        content = sanitize_line(str(msg.get("content", "")))
        if len(content) > limit_chars:
            content = content[:limit_chars] + "..."
        lines.append(f"{role.upper()}: {content}")
    return "\n".join(lines)

def validate_sku_suggestions(suggestions: list[Any]) -> list[str]:
    """
    Verifies that suggested SKUs exist in the Price Book.
    Pattern: QUANTITY_SURVEYOR.md
    """
    price_book = PricingService.load_price_book()
    valid_skus = {i["sku"] for i in price_book}

    unknown_skus = []
    for s in suggestions:
        if s.sku not in valid_skus:
            unknown_skus.append(s.sku)
            logger.warning(f"[QS] SKU sconosciuto dall'AI: {s.sku}")

    return unknown_skus


def _validate_qty_bounds(suggestions: list[Any]) -> tuple[list[Any], list[str]]:
    """
    Filters out suggestions with quantities outside safe bounds (MIN_QTY .. MAX_QTY, the
    bounds of every quote line, from the expansion module).
    Returns (valid_suggestions, list_of_warning_messages).
    Prevents pricing injection via AI-hallucinated extreme quantities.
    """
    valid = []
    warnings = []
    for s in suggestions:
        qty = getattr(s, "qty", None)
        try:
            within = qty is not None and MIN_QTY <= to_decimal(qty) <= MAX_QTY
        except ValueError:  # not a finite number: JSON `Infinity` passes the model's ge=0.01
            within = False
        if not within:
            msg = f"SKU {s.sku}: qty={qty} rejected (must be {MIN_QTY} ≤ qty ≤ {MAX_QTY})"
            logger.warning(f"[QuoteTool] Qty out of bounds — {msg}")
            warnings.append(msg)
        else:
            valid.append(s)
    return valid, warnings

def _extract_media_urls(history: list[dict[str, Any]]) -> list[str]:
    """
    Extracts all media URLs from chat history attachments.

    Handles both storage formats:
    - Structured: {"images": [...], "videos": [...]}  ← current format
    - Legacy list: [{"url": "...", "type": "image"}, ...]
    """
    urls: list[str] = []
    for msg in history:
        raw = msg.get("attachments")
        if not raw:
            continue
        if isinstance(raw, dict):
            # Current format: {"images": [...], "videos": [...]}
            for url in raw.get("images") or []:
                if url:
                    urls.append(url)
            for url in raw.get("videos") or []:
                if url:
                    urls.append(url)
        elif isinstance(raw, list):
            # Legacy format: [{"url": "...", "type": "..."}]
            for att in raw:
                if isinstance(att, dict) and att.get("url"):
                    urls.append(att["url"])
    return urls


def _extract_vision_context(history: list[dict[str, Any]]) -> str:
    """
    Extracts the structured vision analysis of the original room photo from chat history.

    The Designer agent (MODE_A_DESIGNER Phase 1) writes a structured Italian analysis
    with fields "Tipo stanza", "Stile attuale", "Elementi di rilievo", etc.
    We surface this as a dedicated context block so InsightEngine can use it to
    determine the current state of the room (materials, condition, existing systems).
    """
    vision_block_lines: list[str] = []
    for msg in history:
        if msg.get("role") != "assistant":
            continue
        content = str(msg.get("content", ""))
        # Detect the structured analysis written by MODE_A_DESIGNER Phase 1
        if "Ho analizzato la tua foto" in content or "Tipo stanza" in content:
            # Take the first 1200 chars to avoid token bloat while preserving key fields
            vision_block_lines.append(sanitize_block(content[:1200]))
            break  # Only the first vision analysis matters (original photo)
    if vision_block_lines:
        return (
            "\n\n## Analisi Visiva Stanza Originale (Agentic Vision)\n"
            "L'assistente ha analizzato la foto originale del cliente con questo risultato:\n\n"
            + "\n".join(vision_block_lines)
            + "\n\nUsa questi dati per determinare lo STATO ATTUALE della stanza "
            "e identificare le demolizioni e preparazioni necessarie."
        )
    return ""


@dataclass(frozen=True)
class _Measurement:
    """A photo measurement: the block the InsightEngine reads, and the net measures
    the resolver reads (None: nothing measured)."""
    block: str
    measurements: RoomMeasurements | None


NO_MEASUREMENT = _Measurement("", None)


def _net_estimate(stored: PhotoEstimate | None) -> PhotoEstimate | None:
    """The room's stored estimate, unless it was made before P0.3 (+5% scrap): never used then."""
    return stored if stored is not None and stored.net else None


def _stored_measurement(stored: PhotoEstimate) -> _Measurement:
    return _Measurement(photo_estimate_block(stored), stored.measurements)


def _is_render_path(path: str) -> bool:
    return path.startswith("renders/")


async def _run_measurement_vision(
    media_urls: list[str], session_id: str, *, stored: PhotoEstimate | None = None, same_room: bool = False
) -> _Measurement:
    """
    Reads the first accessible photo and runs the RoomMeasurementAgent on it.
    `stored`: the room's estimate from its photos (room_photo_vision), used
    instead of a new measurement when it was made from this same photo (and is net:
    an estimate made before P0.3 carries +5% scrap and is measured again).

    Returns the measurements block for the InsightEngine context and the net
    measures for the resolver, or NO_MEASUREMENT on failure (non-fatal — the
    InsightEngine falls back to defaults). A new measurement is waited for at
    most `QUOTE_MEASURE_WAIT_SECONDS`: past that it ends in the background, for
    the next draft, and the quote takes what is already known of the next photos:
    only when they show the `same_room` (a chat without rooms may mix them).

    Photos are read by Storage path (download_session_media): only this session's
    files, and still readable after the signed URL in the history has expired.
    """
    stored = _net_estimate(stored)
    for index, url in enumerate(media_urls, start=1):
        photo = await _read_photo(url, session_id)
        if photo is None:
            continue
        content, mime_type = photo
        if (known := _known_measurement(content, stored)) is not None:
            return known
        try:
            measurements = await measure_photo_once(
                content, mime_type, wait_seconds=settings.QUOTE_MEASURE_WAIT_SECONDS
            )
        except MeasurementFailedError:
            continue  # logged by photo_measurement; try the next photo
        except (MeasurementPendingError, MeasurementTimedOutError) as exc:
            # The next photo would be as slow: no other call, only what is already known.
            logger.info(
                "[MeasureRoom] Slow photo: the quote goes on without measuring it.",
                extra={"reason": type(exc).__name__},
            )
            return await _first_known_measurement(media_urls[index:], session_id, stored) if same_room else NO_MEASUREMENT
        return _new_measurement(measurements)

    return NO_MEASUREMENT  # No accessible image found — InsightEngine uses defaults


async def _read_photo(url: str, session_id: str) -> tuple[bytes, str] | None:
    """A client photo of this session (bytes, mime type); None for a render, a video,
    another session's media or a file that cannot be read."""
    path = session_media_path(url, session_id)
    if path is None:
        logger.warning("[MeasureRoom] Skipping media outside the session's files.")
        return None
    if _is_render_path(path):  # the target, not the source photo
        return None
    try:
        content, mime_type = await download_session_media(path, session_id)
    except (MediaUnavailableError, GoogleAPIError, GoogleAuthError, DataCorruption, OSError) as exc:
        # Never log the URL: the history holds signed URLs (bearer credentials).
        logger.warning(
            "[MeasureRoom] Photo not readable.",
            extra={
                "error_type": type(exc).__name__,
                "error": str(exc)[:200] if isinstance(exc, MediaUnavailableError) else "",
            },
        )
        return None
    return (content, mime_type) if mime_type.startswith("image/") else None


def _new_measurement(measurements: RoomMeasurements) -> _Measurement:
    return _Measurement(format_measurements_for_insight(measurements), measurements)


def _known_measurement(content: bytes, stored: PhotoEstimate | None) -> _Measurement | None:
    """What is already known of a photo, with no model call. By the image CONTENT, never
    by its path/URL: the same photo re-uploaded is the same photo. The room's stored
    estimate comes first: it also says what the other photos add."""
    if stored is not None and stored.reference_hash == photo_hash(content):
        logger.info("[MeasureRoom] Reusing the room's stored estimate.")
        return _stored_measurement(stored)
    measurements = known_measurement(content)
    return _new_measurement(measurements) if measurements is not None else None


async def _first_known_measurement(
    media_urls: list[str], session_id: str, stored: PhotoEstimate | None
) -> _Measurement:
    """The first of these photos already measured. Only a few are read, for a short
    time: the quote has already waited for a slow one."""
    try:
        async with asyncio.timeout(_KNOWN_LOOKUP_SECONDS):
            for url in media_urls[:_QUOTE_MEDIA_MAX]:
                photo = await _read_photo(url, session_id)
                if photo is not None and (known := _known_measurement(photo[0], stored)) is not None:
                    return known
    except TimeoutError:
        logger.info("[MeasureRoom] No known measurement found in time.")
    return NO_MEASUREMENT


_STRUCTURAL_VISION_PROMPT = (
    "Sei un geometra esperto in ristrutturazioni edili italiane. "
    "Ti vengono mostrate DUE immagini:\n"
    "1. FOTO ORIGINALE: lo stato attuale della stanza del cliente.\n"
    "2. RENDER OBIETTIVO: la stanza dopo la ristrutturazione immaginata.\n\n"
    "COMPITO: Confronta le due immagini e identifica SOLTANTO i lavori edili strutturali "
    "necessari per trasformare lo stato attuale nello stato del render.\n\n"
    "INCLUDI SOLO:\n"
    "- Demolizioni (pareti, tramezzi, controsoffitti, pavimenti esistenti)\n"
    "- Opere murarie (nuovi tramezzi, rivestimenti, rasature, intonaci)\n"
    "- Pavimenti e rivestimenti (posa pavimento, piastrelle, battiscopa)\n"
    "- Impianti visibili (tracce idrauliche, elettriche, termoidrauliche)\n"
    "- Infissi e serramenti (finestre, porte, vetrate)\n"
    "- Tinteggiature e pitture\n\n"
    "ESCLUDI TASSATIVAMENTE:\n"
    "- Mobili, arredi, cucine componibili\n"
    "- Lampade, lampadari, applique\n"
    "- Complementi d'arredo, tende, quadri\n"
    "- Elettrodomestici\n\n"
    "Rispondi in italiano con un elenco puntato conciso dei lavori strutturali rilevati. "
    "Se le due immagini sono simili o non ci sono differenze strutturali evidenti, scrivi: "
    "'Nessuna differenza strutturale rilevata tra foto originale e render.'"
)


async def _run_render_structural_vision(
    media_urls: list[str],
    history: list[dict[str, Any]],
    session_id: str,
) -> str:
    """
    Visually compares the original room photo with the generated render using Gemini
    to extract ONLY the structural construction work needed (no furniture).

    Returns a structural delta context block for InsightEngine injection,
    or an empty string if either image is unavailable or the call fails (non-fatal).

    Both images are read by Storage path, and only among this session's files.
    """
    paths = [p for p in (session_media_path(url, session_id) for url in media_urls) if p]

    # Find the render among the attachments, or in the history text hints
    render_path = next((p for p in paths if _is_render_path(p)), None)
    if not render_path:
        for msg in reversed(history):
            content = str(msg.get("content", ""))
            if "/renders/" not in content:
                continue
            for token in content.split():
                if "/renders/" in token and token.startswith("http"):
                    candidate = session_media_path(token.strip("[]().,"), session_id)
                    if candidate and _is_render_path(candidate):
                        render_path = candidate
                        break
            if render_path:
                break

    if not render_path:
        logger.info("[StructuralVision] No render found — skipping structural delta.")
        return ""

    # Original photo: a user upload, not a render
    photo_path = next((p for p in paths if not _is_render_path(p)), None)
    if not photo_path:
        logger.info("[StructuralVision] No original photo found — skipping structural delta.")
        return ""

    return await _structural_delta(photo_path, render_path, session_id)


async def _structural_delta(photo_ref: str, render_ref: str, session_id: str) -> str:
    """The structural works between a photo and a render of the same room ("" if none, or
    when the comparison fails or takes too long: the quote goes on without it)."""
    try:
        async with asyncio.timeout(_DELTA_TIMEOUT_SECONDS):
            return await _compare_with_render(photo_ref, render_ref, session_id)
    except (
        MediaUnavailableError, GoogleAPIError, GoogleAuthError, DataCorruption,
        genai_errors.APIError, httpx.HTTPError,
        OSError, ValueError,  # also TimeoutError, and a reply the SDK cannot read
    ) as exc:
        logger.warning("[StructuralVision] Structural delta failed.", extra={"error_type": type(exc).__name__})
        return ""


async def _compare_with_render(photo_ref: str, render_ref: str, session_id: str) -> str:
    (photo_bytes, photo_mime), (render_bytes, render_mime) = await asyncio.gather(
        download_session_media(photo_ref, session_id),
        download_session_media(render_ref, session_id),
    )

    if not photo_mime.startswith("image/") or not render_mime.startswith("image/"):
        logger.warning("[StructuralVision] Non-image content-type, skipping.")
        return ""

    client = get_genai_client()
    model = get_model_id(ModelRole.VISION)
    started = time.perf_counter()
    response = await client.aio.models.generate_content(
        model=model,
        contents=genai_types.Content(role="user",
            parts=[
                genai_types.Part(text=_STRUCTURAL_VISION_PROMPT),
                genai_types.Part(
                    inline_data=genai_types.Blob(
                        mime_type=photo_mime, data=photo_bytes
                    )
                ),
                genai_types.Part(
                    inline_data=genai_types.Blob(
                        mime_type=render_mime, data=render_bytes
                    )
                ),
            ]
        ),
        config=genai_types.GenerateContentConfig(
            temperature=0.1,
            max_output_tokens=get_max_output_tokens(ModelRole.VISION),
            thinking_config=build_thinking_config(ModelRole.VISION),
        ),
    )
    record_genai_usage("structural_delta", model, (time.perf_counter() - started) * 1000, response)
    if is_max_tokens(response):
        logger.warning("[StructuralVision] Structural delta truncated at max_output_tokens, discarding.")
        return ""

    text = ""
    content = response.candidates[0].content if response.candidates else None
    parts = content.parts if content else None
    if parts:
        for part in parts:
            if part.text:
                text += part.text

    if not text.strip():
        return ""

    logger.info("[StructuralVision] Structural delta extracted from render vs photo comparison.")
    return (
        "\n\n## Delta Strutturale: Foto Originale vs Render (Agentic Vision)\n"
        "Analisi comparativa Gemini — lavori edili necessari per realizzare il render:\n\n"
        + sanitize_block(text).strip()
        + "\n\nUSO: Usa SOLO questi lavori strutturali per il preventivo. "
        "NON quotare arredi, mobili o complementi visibili nel render."
    )


# ── One quote, a section per room (Phase 138) ─────────────────────────────────

# Rooms analysed at the same time: each one is a measurement, a render delta and
# an InsightEngine call, all on the same model quota.
_ROOM_ANALYSIS_CONCURRENCY = 3
# A room's own messages (tagged with it) read for its analysis.
_ROOM_HISTORY_MESSAGES = 80
# Untagged / "Generale" messages given to every room as background.
_GENERAL_CONTEXT_MESSAGES = 40
# Files that make a room worth quoting (renders count: they are the target).
_ROOM_MEDIA_TYPES = frozenset({"image", "video", "render"})
COMPLETENESS_THRESHOLD = 0.70
# Questions asked per room in one turn.
_MAX_QUESTIONS = 2
# Works quoted by hand named to the client (then "e altre").
_CLIENT_MANUAL_WORK_SHOWN = 5
# The confirmation card (chat, signed-in clients) asks for the measures: no amount, ever.
_CARD_MEASURES_NOTE = "Conferma le misure nella scheda qui sotto: preparo il preventivo appena sono complete."
# Heading of the measures the lines used while a new value waits on the card: the
# agent repeats them word for word (MODE_B_SURVEYOR STEP 1, "MISURE E STATO").
MEASURES_TO_REPORT = "MISURE DA RIPORTARE AL CLIENTE, parola per parola, prima di tutto il resto:"
# The card is the summary and only its button sends (card-recap flow, U1): no send question.
_CARD_DRAFT_NOTE = (
    "Nella scheda qui sotto completa le voci segnate «Da completare»: la richiesta si aggiorna da sola. "
    f"Poi premi «{SEND_BUTTON}» per inviarla."
)
def _card_note(results: "Sequence[_UnitResult]") -> str:
    """How the reply points to the card: what to complete first, or straight to the button."""
    return _CARD_DRAFT_NOTE if any(r.card_to_confirm for r in results) else _CARD_SEND_NOTE


_CARD_SEND_NOTE = (
    f"Trovi il riepilogo nella scheda qui sotto: controllalo e, se è tutto giusto, premi «{SEND_BUTTON}». "
    "La richiesta parte solo allora."
)
# Without the assembly library the model has no package to choose: its single
# lines are quoted as they are (the expansion keeps the price-book checks).
_NO_LIBRARY = AssemblyLibrary(
    version="", description="Nessuna libreria dei pacchetti", assemblies=[], dependency_rules=[]
)


@dataclass(frozen=True)
class _QuoteUnit:
    """What one InsightEngine call analyses: the whole chat, one room, or the
    rest of the home ("Generale": `general`, with `room` None)."""
    room: RoomSchema | None
    context: str
    media: list[str]
    general: bool = False
    # The room's net photo measurements (P0.3): the resolver reads them as data.
    photo: RoomMeasurements | None = None
    # What the current quote holds for the room (None: nothing to keep).
    quoted: QuotedWorks | None = None
    # The client's messages the analysis reads.
    said: Sequence[str] = ()

    @property
    def section_id(self) -> str | None:
        """Quote section of the unit's lines (None: a quote without sections)."""
        if self.general:
            return DEFAULT_ROOM_ID
        return self.room.room_id if self.room else None

    @property
    def spec_key(self) -> str:
        """Where the unit's intervention spec is stored (`SpecStore`): its section, or the whole chat."""
        return self.section_id or CHAT_SPEC_KEY


@dataclass(frozen=True)
class _Analysed:
    """What the code computes a unit's lines from: the model's validated analysis,
    the resolved measures and the spec of the model's values (None: no library)."""
    validated: InsightAnalysis
    measures: Mapping[str, Decimal]
    library: AssemblyLibrary | None
    fresh: RoomInterventionSpec | None
    # Checks for the team on measures the code calculated (gross walls, assumed height).
    calculation_notes: tuple[str, ...] = ()
    # The unit's room type: items of another room are quoted by hand (P0.3, F-05).
    room_type: str | None = None
    # Works outside the price book priced from the regional prezzario (looked up once).
    prezzario: tuple[PrezzarioLine, ...] = ()
    # The quoted works kept with the new ones (`quoted_works`): the team's checks, its own
    # lines, and whether the client takes one out.
    work_notes: tuple[str, ...] = ()
    team_lines: tuple[QuoteItem, ...] = ()
    drops_works: bool = False
    keeps_works: bool = False
    home_drops: frozenset[str] = frozenset()  # its lines in "Generale" the client takes out
    quoted_skus: frozenset[str] | None = None  # what the quote has in its section (None: not known)
    asked_out: frozenset[str] = frozenset()  # the codes the client takes out with a condition
    asked_notes: tuple[str, ...] = ()  # the team's checks on the ones still quoted


@dataclass(frozen=True)
class _UnitResult:
    unit: _QuoteUnit
    analysis: InsightAnalysis  # as the model returned it
    expansion: Expansion  # the lines computed by code from it
    unknown_skus: list[str]
    analysed: _Analysed
    spec: RoomInterventionSpec | None = None  # what the lines were expanded from (None: no library)
    on_card: bool = False  # its spec is stored: the confirmation card shows this unit
    before: RoomInterventionSpec | None = None  # the spec stored before this call: its proposals were reported

    @property
    def lines(self) -> list[ExpandedLine]:
        """The unit's quote lines."""
        return self.expansion.lines

    @property
    def quotable(self) -> bool:
        """Something for the quote: price-book lines or works the technician quotes by hand."""
        return bool(self.expansion.lines or self.expansion.manual_work or self.analysed.team_lines)

    @property
    def emptied(self) -> bool:
        """The client took out every work of the room (a line the team edited may stay)."""
        return self.analysed.drops_works and not (
            self.expansion.lines or self.expansion.manual_work or self.expansion.missing_measures
        )

    @property
    def proposed_lines(self) -> bool:
        """The model chose packages or single lines, whether or not any survived. Not a line
        taken out for the client's limit: that one failed nothing."""
        return bool(self.analysis.packages) or any(s.sku not in self.taken_out for s in self.analysis.suggestions)

    @property
    def taken_out(self) -> set[str]:
        """The codes left out because the client rules them out (`expand_checked`)."""
        return {sku for w in self.expansion.warnings if w.kind == "constraint_applied" for sku in w.skus}

    @property
    def needs_info(self) -> bool:
        """Completeness gate: not enough data for this unit (questions instead of a quote)."""
        # A formula without its measure left a line out: the quote would be short of it.
        if self.expansion.missing_measures:
            return True
        if not self.analysis.missing_info:
            return False
        # A prezzario line is a client's request (quoted by hand before 4 Dec 2026): it
        # changes no gate, like the manual work it replaces.
        book_lines = [line for line in self.lines if line.origin != "prezzario"]
        # "Generale" stops the quote only for lines of its own: home-wide ones
        # (protection, disposal, scaffolding) need no measure of the rest of the home.
        if self.unit.general and all(line.sku in load_rules().project_wide_skus for line in book_lines):
            return False
        return not book_lines or self.analysis.completeness_score < COMPLETENESS_THRESHOLD

    @property
    def asks_card(self) -> bool:
        """The missing measures are asked on the card, not in words."""
        return self.on_card and bool(self.expansion.missing_measures)

    @property
    def card_to_confirm(self) -> bool:
        """The draft rests on measures the client may confirm on the card."""
        return self.on_card and self.spec is not None and has_unconfirmed_measures(self.spec)

    @property
    def questions(self) -> list[str]:
        """What to ask in words: the measures first (they unblock lines), then the
        model's questions. On the card only the questions it cannot answer stay."""
        measures = self.expansion.conflict_questions if self.on_card else self.expansion.questions
        questions: list[str] = []
        for question in (*measures, *self.analysis.missing_info):
            if question not in questions:
                questions.append(question)
        return questions[:_MAX_QUESTIONS]


def _file_ref(file_doc: dict[str, Any]) -> str:
    """How a `files` document is read: its Storage path (signed URLs expire)."""
    return str((file_doc.get("metadata") or {}).get("storage_path") or file_doc.get("url") or "")


async def _single_unit(history: list[dict[str, Any]], session_id: str) -> _QuoteUnit:
    """The whole chat as one unit (a project without rooms)."""
    # 2. Extract media URLs (handles dict and legacy list format)
    media_urls = _extract_media_urls(history)

    # 3. Agentic Vision: measure room surfaces from original photo
    # Non-fatal: if no photo or analysis fails, InsightEngine uses Italian averages.
    measured = await _run_measurement_vision(media_urls, session_id)
    measurement_context = measured.block
    if measurement_context:
        logger.info("[QuoteTool] Room measurements injected from agentic vision.")
    else:
        logger.info("[QuoteTool] No measurement data — InsightEngine will use defaults.")

    # 4. Agentic Vision: structural delta from render vs original photo comparison
    # Gemini 2.5 Flash visually compares both images and extracts ONLY structural
    # construction work needed (furniture/arredi are explicitly excluded).
    structural_delta = await _run_render_structural_vision(media_urls, history, session_id)
    if structural_delta:
        logger.info("[QuoteTool] Structural delta from render comparison injected.")
    else:
        logger.info("[QuoteTool] No render comparison available — using text context only.")

    # 5. Extract qualitative vision analysis from chat history (Phase 1 Designer output)
    vision_context = _extract_vision_context(history)

    # 6. Build enriched chat summary: structural delta + measurements + vision + conversation
    context = (
        structural_delta
        + measurement_context
        + vision_context
        + "\n\n## Conversazione Progetto\n"
        + build_chat_summary(history)
    )
    return _QuoteUnit(
        room=None, context=context, media=media_urls[-_QUOTE_MEDIA_MAX:], photo=measured.measurements,
        said=_client_messages(history),
    )


def _brief_block(room: RoomSchema) -> str:
    """The room's brief (scheda stanza) as context, empty when nothing is known."""
    lines = brief_lines(room, photo_estimate=False, dimensions=False)
    return "\n\n## Scheda stanza\n" + "\n".join(lines) if lines else ""


def _domain_note(room_type: str) -> str:
    """The items a room of this type may not contain (P0.3), as a line of its scope."""
    excluded = excluded_domains(room_type)
    if not excluded:
        return ""
    domains = " e ".join(f"da {name} ({prefix}*)" for prefix, name in excluded)
    works = " o ".join(f"da {name}" for _, name in excluded)
    return (
        f"\nLe voci e i pacchetti {domains} non valgono per questa stanza: un lavoro {works} "
        "chiesto qui va in `unmapped_work_requests`."
    )


def _room_scope(room: RoomSchema, others: list[str]) -> str:
    rules = load_rules()
    other_rooms = f" ({', '.join(sanitize_line(label) for label in others)})" if others else ""
    return (
        f"## Stanza da quotare: {sanitize_line(room.label)} ({room.room_type})\n"
        "Quota SOLO i lavori di questa stanza: quelli dei suoi messaggi, delle sue foto e, nel contesto "
        "generale, quelli che la riguardano chiaramente. NON quotare i lavori delle altre stanze"
        f"{other_rooms}: hanno un'analisi propria. Un lavoro chiesto per questa stanza insieme ad altre "
        "(es. «per entrambe le stanze», «tutta la casa») quotalo qui per la parte di questa stanza, con le "
        "sue misure: se la misura detta è di tutta la casa o di più stanze insieme, non attribuirla per intero "
        "a questa stanza, usa quella di questa stanza o chiedila.\n"
        "Oneri comuni a tutta la casa (quadro elettrico, caldaia, protezioni, ponteggio): proponili se "
        "servono anche a questa stanza, il sistema li conta una sola volta per tutta la casa.\n"
        f"Smaltimento macerie {rules.container_sku}: per i pacchetti scelti lo calcola il backend. Tra le voci "
        "singole proponilo solo se nessun pacchetto scelto lo comprende e ci sono demolizioni: come quantità "
        f"indica la frazione di un container da {rules.container_capacity_mc:f} m³ riempita dalle macerie di "
        "QUESTA stanza (es. 0.4)."
        + _domain_note(room.room_type)
    )


def _in_chat_order(
    tagged: list[dict[str, Any]], named: Sequence[Mapping[str, Any]], order: Mapping[str, int]
) -> list[dict[str, Any]]:
    """The room's tagged messages and the ones from other chips that name it, in chat
    order (`order`: message id -> position in the project chat). Tagged messages
    older than the chat window keep their place at the start."""
    merged = [*tagged, *(dict(m) for m in named)]
    merged.sort(key=lambda m: order.get(m.get("id") or "", -1))
    return merged[-_ROOM_HISTORY_MESSAGES:]


async def _room_unit(
    room: RoomSchema,
    others: list[str],
    general: list[dict[str, Any]],
    project_files: dict[str, dict[str, Any]],
    session_id: str,
    project_id: str,
    named: Sequence[Mapping[str, Any]] = (),
    order: Mapping[str, int] | None = None,
    rooms: Sequence[RoomSchema] = (),
    quoted: QuotedWorks | None = None,
) -> _QuoteUnit:
    """One room: its messages (and the ones from other chips that name only this
    room, `named`), its photos, measures and render delta of its own media. A
    message of its chip that names another room is that room's (`rooms`), when that
    room can see it (it is in the chat window, `order`)."""
    if room.photo_estimate is not None and not room.photo_estimate.net:
        # Stored before P0.3 (+5% scrap): the quote never writes an estimate back, the
        # room's own measurement does, so the next quote finds a net one.
        schedule_room_vision(project_id, room.room_id)
    tagged, room_files = await asyncio.gather(
        ConversationRepository().get_context(session_id, limit=_ROOM_HISTORY_MESSAGES, room_id=room.room_id),
        get_room_repository().files_for_room(project_id, room.room_id),  # newest first
    )
    owner = message_rooms(tagged, rooms)
    seen = order or {}
    tagged = [m for m in tagged if owner[id(m)] == room.room_id or (m.get("id") or "") not in seen]
    room_messages = _in_chat_order(tagged, named, order or {})
    own = {id(m) for m in named}
    general = [m for m in general if id(m) not in own]
    spec = room.intervention_spec if room.cleared_at is None else None
    wants_windows = windows_need_the_photo(
        _client_messages([*room_messages, *general]), spec.windows if spec is not None else []
    )
    old = _net_estimate(room.photo_estimate)
    if wants_windows and old is not None and old.measurements.windows is None:
        schedule_room_vision(project_id, room.room_id)  # it never looked for windows: this draft uses it as it is
    photos = [f for f in room_files if f.get("type") == "image"]
    media = [f for f in room_files if f.get("type") in ("image", "video")][:_QUOTE_MEDIA_MAX]

    # Measures: the room's reference photo first (cached by content hash), then its other photos.
    reference = project_files.get(room.reference_photo_id or "")
    candidates = ([reference] if reference else []) + [p for p in photos if p["id"] != room.reference_photo_id]

    # Delta: the room's newest render against the photo it was made from (else the newest photo).
    async def render_delta() -> str:
        render = next((f for f in room_files if f.get("type") == "render"), None)
        if render is None:
            return ""
        source_id = (render.get("metadata") or {}).get("source_file_id")
        source = project_files.get(source_id or "") or (photos[0] if photos else None)
        return await _structural_delta(_file_ref(source), _file_ref(render), session_id) if source else ""

    async def measure() -> _Measurement:
        # The client's measures come first: a photo estimate is not worth a model call, unless
        # the windows need it and the photos were never measured.
        stored = _net_estimate(room.photo_estimate)
        if measures_covered(room) and (stored is not None or not wants_windows):
            logger.info("[QuoteTool] Room measures already given: no photo measurement.", extra={"room_id": room.room_id})
            # What the photos already gave stays in the analysis (no model call for it).
            return _stored_measurement(stored) if stored is not None else NO_MEASUREMENT
        return await _run_measurement_vision(
            [_file_ref(f) for f in candidates], session_id, stored=room.photo_estimate, same_room=True
        )

    measured, structural_delta = await asyncio.gather(measure(), render_delta())
    measurement_context = measured.block

    general_text = build_chat_summary(general[-_GENERAL_CONTEXT_MESSAGES:])
    context = (
        _room_scope(room, others)
        + structural_delta
        + measurement_context
        + _brief_block(room)
        + (works_block(quoted, load_library()) if quoted is not None else "")
        + _extract_vision_context(room_messages)
        + f"\n\n## Conversazione della stanza {sanitize_line(room.label)}\n"
        + (build_chat_summary(room_messages) or "(nessun messaggio dedicato a questa stanza)")
        + ("\n\n## Contesto generale del progetto (solo per capire il progetto)\n" + general_text if general_text else "")
    )
    logger.info(
        "[QuoteTool] Room context ready.",
        extra={"room_id": room.room_id, "messages": len(room_messages), "media": len(media),
               "measured": bool(measurement_context), "render_delta": bool(structural_delta)},
    )
    return _QuoteUnit(
        room=room, context=context, media=[_file_ref(f) for f in reversed(media)], photo=measured.measurements,
        quoted=quoted, said=_client_messages([*room_messages, *general]),
    )


async def _rooms_to_quote(
    project_id: str, history: list[dict[str, Any]]
) -> tuple[list[RoomSchema], list[RoomSchema], dict[str, dict[str, Any]]]:
    """(rooms to analyse, all rooms, project files by id). No room to analyse
    means the whole chat is one unit: no named room with messages or media, or a
    chat without any message tagged with a room (a project from before rooms,
    whose talk would otherwise be only background to the one room with a photo)."""
    repo = get_room_repository()
    try:
        rooms, files = await asyncio.gather(repo.list_rooms(project_id), repo.list_files(project_id))
    except (GoogleAPIError, ValidationError) as exc:
        logger.warning("[QuoteTool] Rooms not readable: one quote for the whole chat.", extra={"error": type(exc).__name__})
        return [], [], {}
    tagged = {m["room_id"] for m in history if m.get("room_id") not in (None, DEFAULT_ROOM_ID)}
    if not tagged:
        return [], rooms, {}
    # The rooms with talk of their own: a room named only from other chips ("in cucina il
    # top in quarzo" typed in Generale) has some, one whose messages all name another has none.
    owner = message_rooms(history, rooms)
    used = set(owner.values()) | {
        room_of(f) for f in files if f.get("type") in _ROOM_MEDIA_TYPES
    }
    media = [f for f in files if f.get("type") in _ROOM_MEDIA_TYPES]
    # A room the client cleared comes back only with talk or a photo of it after the clear (D7).
    to_quote = [
        r for r in rooms
        if r.room_id != DEFAULT_ROOM_ID and r.room_id in used
        and not is_archived(r, last_activity(r.room_id, history, lambda m: owner[id(m)], media))
    ]
    return to_quote, rooms, {f["id"]: f for f in files}


def _spec_warning(section_key: str, exc: Exception) -> None:
    # No project id: it may be the chat session id, an access token for guests
    # (CodeQL py/clear-text-logging).
    logger.warning(
        "[QuoteTool] Intervention spec not saved.",
        extra={"section_key": section_key, "error_type": type(exc).__name__},
    )


async def _stored_specs(project_id: str, *, include_archived: bool = False) -> dict[str, RoomInterventionSpec] | None:
    """The specs stored for the project, with the client's confirmations. None when
    they cannot be read: no spec is saved then, so no confirmation is overwritten.
    `include_archived`: the ones of the rooms the client cleared too."""
    try:
        if include_archived:
            return await get_spec_store().load_all(project_id, include_archived=True)
        return await get_spec_store().load_all(project_id)
    except GoogleAPIError as exc:
        logger.warning(
            "[QuoteTool] Intervention specs not readable: none saved this turn.",
            extra={"error_type": type(exc).__name__},
        )
        return None


def _with_chat_confirmations(
    specs: Mapping[str, RoomInterventionSpec], to_quote: list[RoomSchema]
) -> tuple[Mapping[str, RoomInterventionSpec], list[QuoteAiWarning]]:
    """A chat without rooms that now has rooms: what the client confirmed for the
    whole chat goes to no section, not even to the one room quoted (the first room
    created is not always the room of those confirmations: a bathroom's 8 mq would
    price the kitchen and look confirmed). A check for the team; the card asks again."""
    inherited = confirmations_only(specs.get(CHAT_SPEC_KEY))
    if inherited is None or not to_quote:
        return specs, []
    texts = choice_texts(inherited.package_choices, load_library() or _NO_LIBRARY)
    return specs, [QuoteAiWarning(kind="admin_check", message=unassigned_note(inherited, texts))]


def _build_spec(
    unit: _QuoteUnit,
    analysis: InsightAnalysis,
    measures: Mapping[str, Decimal],
    library: AssemblyLibrary | None,
    expansion: Expansion,
    calculation_notes: Sequence[str] = (),
    prezzario: Sequence[PrezzarioLine] = (),
    work_notes: Sequence[str] = (),
) -> RoomInterventionSpec | None:
    """The spec of the model's analysis, with what the card asks for (missing
    measures, conflicting values) and the team's notes on calculated walls. None: no library, or it cannot be built.
    Best-effort: the quote never depends on it."""
    if library is None:
        return None
    try:
        brief = unit.room.brief if unit.room else None
        fresh = spec_from_analysis(
            analysis, measures, library_version=library.version, now=utc_now(), brief=brief, photo=unit.photo,
            prezzario=prezzario,
        )
    except ValidationError as exc:
        _spec_warning(unit.spec_key, exc)
        return None
    # The model's own conflicts, confirmed measures included: the merge turns those into team checks.
    conflicts = {name: [float(value) for value in values] for name, values in conflicting_measures(analysis).items()}
    # A package chosen twice is stored once: only this analysis can tell the team.
    repeated = [StoredAdminCheck(message=message) for message in repeated_packages(analysis, library).values()]
    # Gross walls and an assumed height: the card's recalculation keeps them until the walls are confirmed.
    calculated = [StoredAdminCheck(message=note, measure="mq_pareti") for note in calculation_notes]
    return fresh.model_copy(update={
        "missing_measures": list(expansion.missing_measures), "conflicts": conflicts,
        "windows": list(expansion.windows),
        "admin_checks": capped_checks([
            *calculated, *repeated, *(StoredAdminCheck(message=note) for note in work_notes),
            # The card recomputes from the rows the spec keeps: what was left out stays said.
            *(StoredAdminCheck(message=note) for note in groups_note(analysis.windows) if expansion.windows),
            *(StoredAdminCheck(message=note, measure=WINDOWS_CHECK)
              for note in unasked_notes(expansion.windows, photo_rows(unit.photo))),
        ]),
    })


def _merged_spec(
    fresh: RoomInterventionSpec, confirmed: RoomInterventionSpec | None, analysis: InsightAnalysis,
    library: AssemblyLibrary | None,
) -> RoomInterventionSpec:
    """The model's spec with the client's confirmations and the team's checks on the
    confirmed choices the analysis contradicts (the card recomputes without it)."""
    merged = apply_confirmations(fresh, confirmed)[0]
    library = library or _NO_LIBRARY
    checks = capped_checks([
        *choice_check_items(analysis, confirmed), *window_check_items(analysis, confirmed),
        *package_choice_checks(analysis, confirmed, library), *merged.admin_checks,
    ])
    return settled_choices(merged, library).model_copy(update={"admin_checks": checks})


async def _save_spec(
    project_id: str,
    section_key: str,
    fresh: RoomInterventionSpec,
    read: RoomInterventionSpec | None,
    analysis: InsightAnalysis,
    library: AssemblyLibrary | None,
    *,
    leaving: bool = False,
) -> RoomInterventionSpec | None:
    """Store the unit's spec with the confirmations stored at the time of the write
    (one made during the analysis included); `read`, the ones read before the
    analysis, when none is stored yet (those inherited from the chat), and the
    team's checks on the confirmed choices the `analysis` contradicts (the card
    recomputes without it). The client's requests come only from the spec stored now:
    a room cleared meanwhile starts without them, one the client takes out
    (`leaving`) keeps none. The spec written, or None. Best-effort: a deleted
    room, a Firestore error only log a warning. ChatFrozen when the client opened
    another chat meanwhile: the card stays as they left it."""

    def change(current: RoomInterventionSpec | None) -> RoomInterventionSpec:
        before = current if current is not None or read is None else without_requests(read)
        merged = _merged_spec(fresh, before, analysis, library)
        return without_requests(merged) if leaving else merged

    try:
        return await get_spec_store().update(project_id, section_key, change)
    except GoogleAPIError as exc:
        _spec_warning(section_key, exc)
        return None


class _NoActiveSpec(Exception):
    """The unit has no spec to add to (its room was cleared): nothing is written."""


async def _save_constraints(project_id: str, section_key: str, requests: Sequence[ClientRequest]) -> None:
    """Add the client's new limits to the unit's stored spec, when the rest of the
    analysis is not saved on it. Best-effort like `_save_spec`; a room the client
    cleared is never brought back by a limit."""
    if not constraints(requests):
        return

    def change(current: RoomInterventionSpec | None) -> RoomInterventionSpec:
        if current is None:
            raise _NoActiveSpec
        return with_constraints(current, requests)

    try:
        await get_spec_store().update(project_id, section_key, change)
    except _NoActiveSpec:
        logger.info("[QuoteTool] No active spec for the client's limits.", extra={"section_key": section_key})
    except GoogleAPIError as exc:
        _spec_warning(section_key, exc)


def _loses_the_works(fresh: RoomInterventionSpec, stored: RoomInterventionSpec | None) -> bool:
    """The new spec has no work and the stored one has: saved, the card would lose them."""

    def works(spec: RoomInterventionSpec) -> bool:
        return bool(spec.packages or spec.extra_items or spec.unmapped_work_requests)

    return stored is not None and works(stored) and not works(fresh)


async def _saved_for_the_card(
    results: list[_UnitResult], project_id: str, stored_specs: Mapping[str, RoomInterventionSpec] | None,
    priced: Collection[str | None],
) -> list[_UnitResult]:
    """The units of a proposal analysis (`_analyse` persist_specs False) with their
    spec stored after all, as `_analyse` stores it: the lines follow a confirmation
    the client made on the card meanwhile, and the card shows the unit."""
    if stored_specs is None:
        return results

    async def saved(result: _UnitResult) -> _UnitResult:
        analysed = result.analysed
        if analysed.fresh is None:
            return result
        if result.unit.section_id in priced and _loses_the_works(analysed.fresh, result.before):
            return result
        written = await _save_spec(
            project_id, result.unit.spec_key, analysed.fresh, result.before, analysed.validated, analysed.library
        )
        if written is None:
            return result
        stored = written if not same_confirmations(written, result.before) else result.before
        lines = _expansion(
            analysed.validated, analysed.measures, analysed.library, stored, analysed.room_type, analysed.prezzario,
            analysed.quoted_skus, photo=result.unit.photo,
        )
        expansion, spec = _checked(analysed, lines, stored, written)
        on_card = result.unit.spec_key != CHAT_SPEC_KEY or chat_on_card(stored_specs)
        return replace(result, expansion=expansion, spec=spec, on_card=on_card)

    return list(await asyncio.gather(*(saved(r) for r in results)))


async def _empty_the_card(off_card: list[_UnitResult], project_id: str, taken_out: Collection[str]) -> None:
    """The rooms left without works leave the card too, or its next recalculation would
    quote their stored works again. Only one the client takes out whole (`taken_out`, by
    id) loses its limits: "tenete il pavimento che c'è" empties the room and still holds."""
    await asyncio.gather(*(
        _save_spec(
            project_id, r.unit.spec_key, r.analysed.fresh, r.before, r.analysed.validated, r.analysed.library,
            leaving=r.unit.section_id in taken_out,
        )
        for r in off_card if r.analysed.fresh is not None
    ))


def _expansion(
    analysis: InsightAnalysis,
    measures: Mapping[str, Decimal],
    library: AssemblyLibrary | None,
    stored: RoomInterventionSpec | None,
    room_type: str | None = None,
    prezzario: Sequence[PrezzarioLine] = (),
    quoted_skus: Collection[str] | None = None,
    *,
    photo: RoomMeasurements | None,
) -> Expansion:
    """The unit's lines, computed by code, with what the client confirmed on the card
    (`stored`); an item of another room (`room_type`) is quoted by hand; a work outside
    the price book found in the prezzario (`prezzario`) is priced from it. Checked against
    the client's requests, the stored ones included: the analysis may not repeat a limit, and
    its spec is not always saved. `quoted_skus`: see `expand_checked`. `photo`: the unit's
    measurement, whose windows complete what nobody said."""
    for_expansion, used = expansion_inputs(analysis, measures, stored)
    rows = stored.windows if stored is not None else []
    seen = photo_rows(photo)
    # Nothing said, stored or seen: `expand` takes the reserve.
    windows = unit_windows(for_expansion.windows, rows, seen) if for_expansion.windows or rows or seen else []
    requests = merge_requests(stored.client_requests if stored is not None else [], analysis.client_requests)
    for_expansion, requests = settled_analysis(for_expansion, requests, stored, library or _NO_LIBRARY)
    expansion = expand_checked(
        for_expansion, library or _NO_LIBRARY, price_book_units(), used, requests,
        quoted_skus=quoted_skus, room_type=room_type, prezzario=prezzario, windows=windows,
    )
    unasked = [ExpansionWarning("admin_check", note) for note in unasked_notes(expansion.windows, seen)]
    return replace(expansion, warnings=[*expansion.warnings, *unasked])


_OFF_BOOK_CHARS = 120  # a manual work is one short line for the technician


def _off_book_work(suggestion: SKUItemSuggestion) -> str:
    """A suggestion whose SKU the price book lacks, as a work quoted by hand."""
    work = suggestion.ai_reasoning.strip() or f"{suggestion.phase} fuori listino"
    return f"{shorten(work, _OFF_BOOK_CHARS, placeholder='…')} (da valutare)"


async def _analyse(
    unit: _QuoteUnit,
    session_id: str,
    project_id: str,
    stored_specs: Mapping[str, RoomInterventionSpec] | None,
    *,
    persist_specs: bool = True,
    priced: bool = False,
    quoted_skus: frozenset[str] | None = None,
) -> _UnitResult:
    """InsightEngine on one unit, then SKU and quantity validation, then the
    expansion of the spec into lines by code, with what the client confirmed on
    the card (`stored_specs`, None: not readable), and the spec stored (not with
    `persist_specs` False: a proposal for the team leaves the card as it is; nor,
    for a room the quote prices (`priced`), one without works over the works stored:
    `_empty_the_card` does it when the client takes the room out). When it is not
    stored, only the client's new limits are added to the stored one. `quoted_skus`: what
    the quote has in the unit's section (`section_skus`)."""
    # 7. Analyze with Insight Engine (uses Gemini response_schema structured output)
    room_type = unit.room.room_type if unit.room else None
    analysis = await get_insight_engine().analyze_project_for_quote(
        [{"role": "user", "content": unit.context}], unit.media, session_id=session_id, room_type=room_type,
    )
    # Validation Pattern: SKU existence check. No ensure_fresh() here: the price book
    # was renewed before the prompt was built (insight engine), and renewing it
    # again after the long model call could validate against a newer version.
    unknown_skus = validate_sku_suggestions(analysis.suggestions) if analysis.suggestions else []
    known = [s for s in analysis.suggestions if s.sku not in unknown_skus]
    # Validation Pattern: quantity bounds check (pricing injection prevention)
    valid, qty_warnings = _validate_qty_bounds(known)
    if qty_warnings:
        logger.warning(f"[QuoteTool] Filtered {len(qty_warnings)} suggestion(s) with out-of-bounds qty")
    # The spec as the code reads it: only the single lines that passed validation; a
    # work the price book lacks is quoted by hand by the technician, never dropped.
    off_book = [_off_book_work(s) for s in analysis.suggestions if s.sku in unknown_skus]
    if off_book:
        logger.warning("[QuoteTool] Suggestions outside the price book: quoted by hand.", extra={"unknown_skus": unknown_skus})
    validated = analysis.model_copy(update={
        "suggestions": valid, "unmapped_work_requests": [*analysis.unmapped_work_requests, *off_book],
    })
    library = load_library()
    before = stored_specs.get(unit.spec_key) if stored_specs is not None else None
    # Before anything reads them: a choice nobody said or showed goes back to its default.
    source_notes: list[str] = []
    if library is not None:
        validated, source_notes = with_sourced_conditions(
            validated, library, said=unit.said, stored=before, has_photo=bool(unit.media),
        )
    # The works the price book lacks, priced from the regional prezzario for the team's
    # draft: looked up once here and stored on the spec (re-expansions never search again).
    searched = validated.unmapped_work_requests
    if library is not None:
        validated = as_window_package(validated, library)
        # The window package already has the windows: a regional price would be summed twice.
        if prices_windows(validated, library, quoted_skus or ()):
            searched = [request for request in searched if not about_windows(request)]
    prezzario = tuple(await price_unmapped(searched, analysis.unmapped_work_estimates))
    asked = frozenset(asked_out(validated, library, unit.said)) if library is not None else frozenset()
    # The works the quote already has for the room join the new ones (never replaced in silence).
    merged = None
    if unit.quoted is not None:
        sources = measure_sources(validated, unit.room.brief if unit.room else None, unit.photo)
        brief, confirmed = unit.room.brief if unit.room else None, stored_specs.get(unit.spec_key) if stored_specs else None

        def lines_of(part: InsightAnalysis) -> list[ExpandedLine]:
            return _expansion(
                part, resolve_measures(part, brief, unit.photo), library, confirmed, room_type, photo=unit.photo,
            ).lines

        merged = add_quoted_works(validated, unit.quoted, library, sources, lines_of, prezzario, asked)
    if merged is not None:
        validated, prezzario = merged.analysis, merged.prezzario
    work_notes = (*source_notes, *(merged.notes if merged is not None else ()))
    asked_notes = merged.asked_notes if merged is not None else ()
    # "Generale" has no brief of its own measures: its floor is not the rest of the home's.
    measures = resolve_measures(validated, unit.room.brief if unit.room else None, unit.photo)
    stored = before
    expansion = _expansion(
        validated, measures, library, stored, room_type, prezzario, quoted_skus, photo=unit.photo,
    )
    brief = unit.room.brief if unit.room else None
    calculation = calculated_notes(validated, brief, stored, photo=unit.photo)
    # Built from the model's values: one that differs from a confirmed value is a proposal.
    fresh = _build_spec(
        unit, validated, measures, library, expansion, calculation, prezzario, (*work_notes, *asked_notes),
    )
    spec: RoomInterventionSpec | None = None
    keeps_stored = fresh is not None and priced and _loses_the_works(fresh, stored)
    if fresh is not None and stored is not None and (keeps_stored or not persist_specs):
        await _save_constraints(project_id, unit.spec_key, fresh.client_requests)
    elif fresh is not None and stored_specs is not None and persist_specs:
        spec = await _save_spec(project_id, unit.spec_key, fresh, stored, validated, library)
        if spec is not None and not same_confirmations(spec, stored):
            # The client confirmed on the card during the analysis: the lines follow it.
            stored = spec
            expansion = _expansion(
                validated, measures, library, stored, room_type, prezzario, quoted_skus, photo=unit.photo,
            )
    # The card shows the whole chat only while no room has a spec (`_sections`).
    on_card = spec is not None and (unit.spec_key != CHAT_SPEC_KEY or chat_on_card(stored_specs or {}))
    analysed = _Analysed(
        validated=validated, measures=measures, library=library, fresh=fresh,
        calculation_notes=tuple(calculation), room_type=room_type, prezzario=prezzario,
        work_notes=work_notes, team_lines=merged.team_lines if merged is not None else (),
        drops_works=merged is not None and merged.dropped,
        keeps_works=merged is not None and merged.kept,
        home_drops=merged.home_drops if merged is not None else frozenset(),
        quoted_skus=quoted_skus,
        asked_out=asked, asked_notes=asked_notes,
    )
    expansion, spec = _checked(analysed, expansion, stored, spec)
    analysis = analysis.model_copy(update={"missing_info": other_questions(analysis.missing_info, expansion.windows)})
    return _UnitResult(
        unit=unit, analysis=analysis, expansion=expansion, unknown_skus=unknown_skus, analysed=analysed,
        spec=spec, on_card=on_card, before=before,
    )


def _checked(
    analysed: _Analysed, expansion: Expansion, stored: RoomInterventionSpec | None, written: RoomInterventionSpec | None
) -> tuple[Expansion, RoomInterventionSpec | None]:
    """The lines with the team's checks on what the model and the client's
    confirmations (`stored`) disagree on, and the unit's spec: the one written, else
    the merge of the model's with the confirmations."""
    notes = [
        *analysed.calculation_notes, *analysed.work_notes, *analysed.asked_notes,
        *choice_checks(analysed.validated, stored),
        *(check.message for check in window_check_items(analysed.validated, stored)),
        *(check.message for check in package_choice_checks(analysed.validated, stored, analysed.library or _NO_LIBRARY)),
    ]
    spec = written
    if analysed.fresh is not None:
        measure_notes = apply_confirmations(analysed.fresh, stored)[1]
        spec = _merged_spec(analysed.fresh, stored, analysed.validated, analysed.library) if spec is None else spec
        notes = [*measure_notes, *notes]
    if notes:
        checks = [ExpansionWarning("admin_check", note) for note in notes]
        expansion = replace(expansion, warnings=[*expansion.warnings, *checks])
    return expansion, spec


def _with_late_confirmations(
    results: list[_UnitResult], latest: Mapping[str, RoomInterventionSpec] | None
) -> list[_UnitResult]:
    """The units the client confirmed on the card after their spec was saved (another
    room was still analysed): their lines follow the confirmation, so the draft
    saved next never replaces the card's with the old values. `latest`: the specs stored now."""
    if latest is None:
        return results
    updated: list[_UnitResult] = []
    for result in results:
        now = latest.get(result.unit.spec_key)
        if result.on_card and result.spec is not None and now is not None and not same_confirmations(now, result.spec):
            analysed = result.analysed
            lines = _expansion(
                analysed.validated, analysed.measures, analysed.library, now, analysed.room_type, analysed.prezzario,
                analysed.quoted_skus, photo=result.unit.photo,
            )
            expansion, _ = _checked(analysed, lines, now, now)
            result = replace(result, expansion=expansion, spec=now)
        updated.append(result)
    return updated


def _blocks(*parts: str) -> str:
    """The non-empty parts, a blank line apart."""
    return "\n\n".join(part for part in parts if part)


def _single_unit_reply(result: _UnitResult) -> str | None:
    """Why the whole-chat analysis cannot become a quote (None: it can)."""
    analysis = result.analysis
    if not result.proposed_lines:
        if analysis.missing_info:
            questions = " ".join(result.questions)
            return (
                f"Ho capito il progetto: {analysis.summary}\n\n"
                f"Prima di prepararti un preventivo accurato, ho bisogno di qualche informazione. "
                f"{questions}"
            )
        return (
            f"Ho difficoltà a identificare le lavorazioni specifiche da quotare. "
            f"Puoi dirmi quale ambiente vuoi ristrutturare "
            f"e quali lavori hai in mente? ({analysis.summary})"
        )
    # ── Completeness Gate (Opzione C) ─────────────────────────────────────────
    # A measure missing for a formula, or the InsightEngine signalling that data
    # is insufficient (score < 0.7): the questions instead of an incomplete quote.
    if result.needs_info:
        logger.info(
            "[QuoteTool] Completeness gate triggered.",
            extra={"score": analysis.completeness_score, "missing": analysis.missing_info,
                   "missing_measures": result.expansion.missing_measures},
        )
        return (
            f"Ho identificato le lavorazioni principali ({analysis.summary}), "
            f"ma {NEEDS_DETAILS} per un preventivo preciso.\n\n"
            + _blocks(" ".join(result.questions), _CARD_MEASURES_NOTE if result.asks_card else "")
        )
    if not result.quotable:
        return (
            "La generazione del preventivo non è riuscita: non riesco a ricavare voci affidabili dal listino. "
            "Descrivi il progetto in modo più dettagliato."
        )
    return None


def _room_label(result: _UnitResult) -> str:
    return result.unit.room.label if result.unit.room else DEFAULT_ROOM_LABEL


def _rooms_reply(results: list[_UnitResult]) -> str | None:
    """Why the rooms cannot become one quote (None: they can). A room short of
    data stops the whole quote: a home quote without that room would be wrong."""
    gated = [r for r in results if r.needs_info]
    if gated:
        logger.info("[QuoteTool] Completeness gate triggered.", extra={"rooms": [_room_label(r) for r in gated]})
        questions = "\n".join(gate_line(_room_label(r), " ".join(r.questions)) for r in gated if r.questions)
        return (
            f"Prima di prepararti un preventivo accurato per tutta la casa {NEEDS_DETAILS}.\n\n" + _blocks(questions, _CARD_MEASURES_NOTE if any(r.asks_card for r in gated) else "")
        )
    discarded = [r for r in results if r.proposed_lines and not r.quotable]
    if discarded and any(r.quotable for r in results):
        logger.warning("[QuoteTool] Every line of a room was discarded.", extra={"rooms": [_room_label(r) for r in discarded]})
        rooms = ", ".join(_room_label(r) for r in discarded)
        return (
            f"Per {rooms} non riesco a preparare le voci dal listino in modo affidabile, quindi non registro "
            "un preventivo incompleto della casa. Descrivimi meglio i lavori previsti in quella stanza "
            "(materiali e cosa sostituire)."
        )
    if any(r.quotable for r in results):
        return None
    return (
        "Ho difficoltà a identificare le lavorazioni specifiche da quotare. "
        "Puoi dirmi, stanza per stanza, quali lavori hai in mente?"
    )


# True both for a room never talked about again and for one asked once whose
# answer still gave no work: the client is asked the works, never blocked.
_IDLE_ROOM_NOTE = (
    "non ho lavori da quotare per questa stanza, quindi non l'ho inclusa nel preventivo. "
    "Dimmi cosa vuoi fare (per esempio pavimento o pittura) se vuoi aggiungerla."
)


def _without_idle_rooms(
    results: list[_UnitResult], round_: LastRound | None
) -> tuple[list[_UnitResult], list[str]]:
    """(the results to quote, labels of the rooms left out). A room that proposes no
    work is left out when the client has not talked about it since the last quote
    call, or that call already asked about it (asked once: the answer gave no work
    either): an old room without works must not stop the home quote turn after turn
    (18/11, "Soggiorno"). A room named now and never asked keeps the gate: SYD asks
    its works. Nothing is left out when no other room has lines: the gate asks."""
    if round_ is None:
        return results, []

    def idle(r: _UnitResult) -> bool:
        room = r.unit.room
        return (
            room is not None and not r.proposed_lines and not r.expansion.manual_work and not r.analysed.drops_works
            and (room.room_id not in round_.talked or room.label in round_.asked)
        )

    kept = [r for r in results if not idle(r)]
    if len(kept) == len(results) or not any(r.lines for r in kept):
        return results, []
    left_out = [_room_label(r) for r in results if idle(r)]
    logger.info("[QuoteTool] Rooms without works left out.", extra={"rooms": left_out})
    return kept, left_out


def _still_left_out(labels: list[str], section_labels: set[str]) -> list[str]:
    """The rooms left out whose section did not come back from the current quote."""
    return [label for label in labels if label not in section_labels]


def _left_out_note(labels: list[str]) -> str:
    """One line per room left out; a gate line, so the next call reads it as asked."""
    return "".join(f"\n\n{gate_line(label, _IDLE_ROOM_NOTE)}" for label in labels)


def _section_label(result: _UnitResult) -> str | None:
    """The room name the admin reads next to a manual work or a warning (None: a quote without rooms)."""
    return _room_label(result) if result.unit.section_id else None


def _proposals_note(results: list[_UnitResult]) -> str:
    """What the lines used in place of what the client now says, per section: only what
    is new in this call (the card keeps showing the rest)."""
    notes: list[str] = []
    for result in results:
        if result.on_card and result.spec is not None:
            label = _section_label(result)
            new = proposal_notes(result.spec, result.before)
            new += windows_note(result.analysed.validated, result.spec, result.before)
            notes += [f"**{label}** — {note}" if label else note for note in new]
    return "\n".join(notes)


def _measures_block(results: list[_UnitResult]) -> str:
    """The values the lines used while a new one waits on the card, first in every
    reply under their own heading: in the middle of the reply flash-lite skipped
    them and told "recepito 8 mq" (eval room_correction)."""
    proposals = _proposals_note(results)
    return f"{MEASURES_TO_REPORT}\n{proposals}\n\n" if proposals else ""


def _manual_work_note(manual_work: list[ManualWorkItem]) -> str:
    """The works the technician quotes by hand, told to the client. A line the live
    price book lacks is left out: it is the team's catalogue, not the client's request."""
    works: list[str] = []
    for item in manual_work:
        if item.origin != "price_book" and item.work not in works:
            works.append(item.work)
    if not works:
        return ""
    more = " e altre" if len(works) > _CLIENT_MANUAL_WORK_SHOWN else ""
    shown = ", ".join(works[:_CLIENT_MANUAL_WORK_SHOWN])
    return f"\n\nAlcune lavorazioni sono da definire nel preventivo: {shown}{more}."


def _staged_reply(quote_number: str | None) -> str:
    """The change is ready and waits for the client's button (quote_followup.stage_proposal,
    decision of 2 Dec 2026): nothing reached the admin, and no price is shown here."""
    reference = f" (riferimento **{quote_number}**)" if quote_number else ""
    return (
        f"Ho preparato la modifica del preventivo{reference} con le lavorazioni che mi hai descritto. "
        f"Per inviarla a SYD Bioedilizia premi «{SEND_BUTTON}» sulla scheda qui sotto."
    )


def _kept_out_reply() -> str:
    """The request gives again only works the team had taken out (`without_removed`): it is ready
    for the team, but the quote has nothing new."""
    return (
        "Le lavorazioni del preventivo sono rimaste le stesse. Alcune voci erano state tolte o spostate da "
        "SYD Bioedilizia, quindi non le ho reinserite. "
        f"Se premi «{SEND_BUTTON}», SYD Bioedilizia riceverà quello che mi hai chiesto e valuterà se rimetterle."
    )


# The admin has the quote and the change misses a detail: the change is prepared once,
# after the client's answer, and the client sends it with the card's button.
_PROPOSAL_AFTER_ANSWER = (
    f"\n\nQuando mi rispondi preparo la modifica: poi la invii tu con «{SEND_BUTTON}» sulla scheda."
)

# The analysis failed: nothing was written or relayed, the client may ask again.
ANALYSIS_FAILED_REPLY = (
    "Si è verificato un errore durante l'analisi della tua richiesta, quindi non ho registrato nulla "
    "e non è stato inviato niente. Riprova tra qualche minuto chiedendomelo di nuovo."
)
# The client opened another chat while the reply was running (src/db/projects/freeze.py).
CHAT_FROZEN_REPLY = (
    "Nel frattempo hai aperto un'altra chat, quindi non ho aggiornato il preventivo. "
    "Riapri questa chat dall'elenco delle chat e chiedimelo di nuovo."
)
UNEXPECTED_ERROR_REPLY = "Si è verificato un errore imprevisto durante la tua richiesta. Riprova tra qualche minuto."

# The daily quota of quote analyses (SYD-SEC-03): one use per request that runs
# the quote model, whatever the number of rooms analysed. Never given back: the
# model calls start with the analysis (photo measurement, one call per room), so
# a failed request has usually spent already, and a refund on failure would let
# failures be farmed for free analyses (same rule as the render, SYD-SEC-07).
QUOTE_QUOTA_TOOL = "save_quote"


async def _analysis_refused(user_id: str | None) -> str | None:
    """The client's refusal text when no analysis is left today (or the quota
    store cannot answer), read without counting: checked before anything else
    the tool does (the quick model checks, the rooms it may create), so a client
    at the limit gets the refusal and nothing else. `_reserve_analysis` still
    counts the use, atomically, right before the analysis."""
    if user_id is None:
        return QuotaNotAvailableError(QUOTE_QUOTA_TOOL).message
    decision = await check_quota(user_id, QUOTE_QUOTA_TOOL, is_anonymous=False)
    if decision.allowed:
        return None
    logger.warning(f"[QuoteTool] Analysis refused before starting: quota {decision.reason}")
    return quota_denial(QUOTE_QUOTA_TOOL, decision).message


async def _reserve_analysis(user_id: str | None) -> QuotaReservation | str:
    """Count this request's analysis before the quote model runs, in the
    transaction that checks the daily limit; the client's refusal text when
    the limit is reached or the quota store cannot answer (fail-closed). No
    user id: not part of any tier (guests never reach the quote)."""
    if user_id is None:
        return QuotaNotAvailableError(QUOTE_QUOTA_TOOL).message
    try:
        return await reserve_quota(user_id, QUOTE_QUOTA_TOOL, is_anonymous=False)
    except (QuotaExceededError, QuotaNotAvailableError, QuotaUnavailableError) as denial:
        logger.warning(f"[QuoteTool] Analysis refused: quota {denial.error_code}")
        return denial.message


def _client_messages(messages: Sequence[Mapping[str, Any]]) -> list[str]:
    return [str(m.get("content") or "") for m in messages if m.get("role") == "user"]


def _client_words(history: list[dict[str, Any]]) -> str:
    """The client's latest message (this turn's, see `with_turn_message`)."""
    return next((str(m.get("content") or "") for m in reversed(history) if m.get("role") == "user"), "")


def _mentioned(labels: Sequence[str], words: str) -> list[str]:
    """The sections the client's words name."""
    return [label for label in labels if re.search(rf"(?<!\w){re.escape(label)}(?!\w)", words, re.IGNORECASE)]


def _rooms_named(rooms: Sequence[RoomSchema], words: str) -> set[str]:
    """The rooms (by id) whose label the client's words name, the longest label first: "bagno
    ospiti" does not name "Bagno" too."""
    named: set[str] = set()
    for room in sorted(rooms, key=lambda r: len(r.label), reverse=True):
        words, found = re.subn(rf"(?<!\w){re.escape(room.label)}(?!\w)", " ", words, flags=re.IGNORECASE)
        if found:
            named.add(room.room_id)
    return named


# The replies of a quote call that wrote or prepared what the client had asked.
_DONE_REPLIES = ("Ho preparato la modifica", "Ho preparato una nuova versione", "Ho registrato la tua", "Ho tolto ",
                 "resterebbe senza lavorazioni", "quindi non le ho reinserite")


def _rooms_taken_out(history: list[dict[str, Any]], rooms: Sequence[RoomSchema]) -> set[str]:
    """The rooms (by id) the client asked to take out of the quote, in any message: the
    request may come before the answer that lets the quote be prepared, and a prepared change
    is made again from the team's quote. A later message that names the room takes it back, and
    so does new talk in the room's chip once a quote call did it."""
    named_rooms = [room for room in rooms if room.room_id != DEFAULT_ROOM_ID]
    by_label = {room.label: room.room_id for room in named_rooms}
    owner = message_rooms(history, rooms)
    asked: set[str] = set()
    done: set[str] = set()
    latest: set[str] = set()
    for m in history:
        words = str(m.get("content") or "")
        if m.get("role") == "tool" and any(reply in words for reply in _DONE_REPLIES):
            done |= asked
        if m.get("role") != "user":
            continue
        named = _rooms_named(named_rooms, words)
        asked -= named | ({owner[id(m)]} & done)
        if not named and takes_removal_back(words):
            asked -= latest
        done &= asked
        out = {by_label[label] for label in names_taken_out(words, list(by_label))}
        if takes_this_room_out(words) and m.get("room_id") in by_label.values():
            out.add(str(m["room_id"]))
        asked |= out
        latest = out or latest
    return asked


def _last_reply(history: list[dict[str, Any]]) -> str:
    """SYD's reply before the client's latest message ("" when there is none)."""
    last_user = max((i for i, m in enumerate(history) if m.get("role") == "user"), default=len(history))
    return next(
        (str(m.get("content") or "") for m in reversed(history[:last_user]) if m.get("role") == "assistant"), ""
    )


def _earlier_client_words(history: list[dict[str, Any]]) -> list[str]:
    """The client's messages before the latest one, oldest first."""
    return [str(m.get("content") or "") for m in history if m.get("role") == "user"][:-1]


def _priced_labels(current: CurrentQuote) -> list[str]:
    """The sections the quote prices (a line or a hand-quoted work): the only ones
    "già nel preventivo" may name."""
    return priced_labels(
        [*(item.room_id for item in current.items), *(work.room_id for work in current.manual_work)],
        ((room.room_id, room.room_label) for room in current.rooms),
    )


def _turn_room(history: list[dict[str, Any]], rooms: Sequence[RoomSchema]) -> str:
    """The room of the chip the client's latest message was typed in ("" for none)."""
    room_id = next((m.get("room_id") for m in reversed(history) if m.get("role") == "user"), None)
    return next((room.label for room in rooms if room.room_id == room_id), "")


def _which_room_reply(labels: Sequence[str]) -> str:
    """A removal naming none of the sections: nothing written, nothing relayed."""
    return f"Quale vuoi togliere dal preventivo tra {_joined(labels)}?"


def _emptied_reply(labels: Sequence[str], quote_number: str | None) -> str:
    """A removal that would leave the quote without works: nothing written, nothing relayed."""
    reference = f" (preventivo **{quote_number}**)" if quote_number else ""
    return (
        f"Togliendo {_joined(labels)} il preventivo{reference} resterebbe senza lavorazioni, quindi non l'ho "
        "modificato. Dimmi cosa vuoi fare invece (per esempio cambiare o aggiungere dei lavori)."
    )


def _all_taken_out_reply(quote_number: str | None) -> str:
    """Only works the team had taken out (`without_removed`): nothing written, nothing relayed."""
    reference = f" (preventivo **{quote_number}**)" if quote_number else ""
    return (
        f"Quello che mi chiedi è stato tolto da SYD Bioedilizia e il preventivo{reference} resterebbe senza "
        "lavorazioni, quindi non l'ho modificato. Contatta SYD Bioedilizia per parlarne, oppure dimmi quali "
        "altri lavori vuoi aggiungere."
    )


def _joined(labels: Sequence[str]) -> str:
    """"**Bagno**", "**Bagno** e **Cucina**", "**Bagno**, **Cucina** e **Studio**"."""
    bold = [f"**{label}**" for label in labels]
    return " e ".join([", ".join(bold[:-1]), bold[-1]]) if len(bold) > 1 else bold[0]


def _no_change_reply(labels: Sequence[str], quote_number: str | None) -> str:
    """The request changes nothing in the quote: nothing written, nothing relayed,
    and the client is asked what to change."""
    reference = f" (preventivo **{quote_number}**)" if quote_number else ""
    if labels:
        what = f"{_joined(labels)} {'è' if len(labels) == 1 else 'sono'} già nel preventivo{reference}"
    else:
        what = f"Quello che mi hai descritto è già nel preventivo{reference}"
    return (
        f"{what}: non c'è nulla da modificare. Dimmi cosa vuoi cambiare (una misura, un materiale, "
        "un lavoro da aggiungere o da togliere) e preparo la modifica."
    )


_SNIPPET_CHARS = 160
# The two room questions are asked once: their words are looked for in SYD's last reply
# (the agent relays the tool's question word for word, modes.py rule 0).
OTHER_ROOMS_QUESTION = "quali altre stanze coinvolge"
WHICH_ROOM_QUESTION = "In quale stanza"
# Messages without a room the room-scope check reads (the newest).
_ROOM_SCOPE_MESSAGES = 12

# The room-scope check failed: nothing written or relayed, no room guessed.
ROOM_SCOPE_FAILED_REPLY = (
    "Non sono riuscito a capire a quali stanze si riferiscono i lavori che mi hai descritto, quindi non ho "
    "registrato nulla e non è stato inviato niente. Riprova tra qualche minuto chiedendomelo di nuovo."
)


def _which_room_for_reply(texts: Sequence[str]) -> str:
    """Works whose room cannot be told: nothing analysed, written or relayed."""
    quoted = ", ".join(f"«{' '.join(t.split())[:_SNIPPET_CHARS]}»" for t in texts)
    what = "va questo lavoro" if len(texts) == 1 else "vanno questi lavori"
    return f"{WHICH_ROOM_QUESTION} {what}: {quoted}? Dimmi la stanza (o le stanze) e preparo il preventivo."


def _other_rooms_reply(labels: Sequence[str]) -> str:
    """A work on the whole home: the rooms of the chat may not be all of them (asked once)."""
    return (
        f"Hai chiesto un lavoro su tutta la casa: oltre a {_joined(labels)}, {OTHER_ROOMS_QUESTION}? "
        "Dimmi i nomi e le aggiungo al preventivo."
    )


def _room_not_created_reply(place: str, reason: str) -> str:
    """A place the client named could not become a room: nothing analysed, the cause said."""
    return (
        f"Non riesco ad aggiungere la stanza **{place}**: {reason.rstrip('.')}. Dimmi in quale stanza già "
        "presente va il lavoro, o toglila dalla richiesta, e preparo il preventivo."
    )


def _place_type(place: str) -> str:
    """The room type a new place's name says ("Corridoio" → corridoio), else "altro"."""
    words = place.casefold()
    return next((t for t in ROOM_TYPES if t != "altro" and t in words), "altro")


@dataclass
class _Routed:
    """Where the messages without a room go: each room's extra talk, the rooms of the
    project (with the ones created) and the rooms to analyse that were not."""
    named: dict[str, list[dict[str, Any]]]
    rooms: list[RoomSchema]
    rooms_to_add: list[RoomSchema]


async def _route_unassigned(
    history: list[dict[str, Any]],
    owner: Mapping[int, str | None],
    all_rooms: list[RoomSchema],
    to_quote: Sequence[RoomSchema],
    project_files: Mapping[str, dict[str, Any]],
    session_id: str,
    project_id: str,
) -> _Routed | str:
    """The client's messages sent without a room and naming no single room, read by the
    room-scope check: given to the rooms they are about (a place a new message names
    becomes a room), to every room for the whole home (asked once which other rooms) or
    the whole site, or a question when their room cannot be told (asked once). A message
    the check cannot place is about the rooms its photos are filed in, if any. Only the
    messages after the last quote call are asked about or create rooms. A room the client
    cleared is never brought back. Returns the client reply instead when it asks."""
    candidates = [
        m for m in history
        if m.get("role") == "user" and owner.get(id(m)) in (None, DEFAULT_ROOM_ID)
        and str(m.get("content") or "").strip() and m.get("content") not in CARD_EVENT_TEXTS.values()
    ][-_ROOM_SCOPE_MESSAGES:]
    quoting = {r.room_id for r in to_quote}
    rooms = [r for r in all_rooms if r.room_id != DEFAULT_ROOM_ID and (r.cleared_at is None or r.room_id in quoting)]
    if not candidates or not rooms:
        return _Routed({}, all_rooms, [])
    last_call = last_quote_call_index(history)
    position = {id(m): i for i, m in enumerate(history)}
    fresh = [last_call is None or position[id(m)] > last_call for m in candidates]
    labels = {r.room_id: r.label for r in all_rooms}
    told = [
        (position[id(m)], f"[{labels.get(owner.get(id(m)) or '', 'nessuna stanza')}] {m.get('content')}")
        for m in history if m.get("role") == "user"
    ]
    last_reply = _last_reply(history)
    room_by_path = rooms_by_media_path(project_files.values())
    # `photos`: the ones of this turn's message, whose attachments are not saved yet.
    photo_rooms = [
        rooms_of_media(m.get("photos") or _extract_media_urls([m]), room_by_path, rooms, session_id) for m in candidates
    ]
    try:
        scopes: list[MessageScope] = await classify_room_scope(
            [str(m.get("content")) for m in candidates], [r.label for r in rooms],
            last_reply=last_reply, recent=[line for _, line in told],
            photo_rooms=[[r.label for r in shown] for shown in photo_rooms],
            later=[[line for at, line in told if at > position[id(m)]] for m in candidates],
        )
    except RoomScopeUnavailable:
        return ROOM_SCOPE_FAILED_REPLY
    pairs = list(zip(candidates, scopes, fresh, strict=True))
    # What the check cannot place is about the rooms of its photos (by id: two may share a name).
    by_photo = [(m, shown) for m, s, shown in zip(candidates, scopes, photo_rooms, strict=True)
                if s.kind is RoomScopeKind.UNCLEAR and shown]
    settled = {id(m) for m, _ in by_photo}
    unclear = [str(m.get("content")) for m, s, f in pairs
               if f and s.kind is RoomScopeKind.UNCLEAR and id(m) not in settled]
    if unclear and WHICH_ROOM_QUESTION not in last_reply:
        return _which_room_for_reply(unclear)
    if any(f and s.kind is RoomScopeKind.ALL for _, s, f in pairs) and OTHER_ROOMS_QUESTION not in last_reply:
        return _other_rooms_reply([r.label for r in rooms])
    named: dict[str, list[dict[str, Any]]] = {}
    by_label = {r.label: r for r in rooms}
    added: list[RoomSchema] = []
    for m, shown in by_photo:
        for room in shown:
            named.setdefault(room.room_id, []).append(m)
        added.extend(shown)
    for m, scope, is_fresh in pairs:
        if scope.kind is not RoomScopeKind.ROOMS:
            continue
        for place in scope.new_places if is_fresh else ():
            result, listed = await select_room(project_id, place, _place_type(place))
            room = next((r for r in listed if r.room_id == result.get("room_id")), None)
            if result.get("status") != "success" or room is None:
                return _room_not_created_reply(place, str(result.get("message") or "errore"))
            all_rooms = listed
            by_label[room.label] = room
            rooms.append(room)
            added.append(room)
            named.setdefault(room.room_id, []).append(m)
        for label in scope.rooms:
            named.setdefault(by_label[label].room_id, []).append(m)
            added.append(by_label[label])
    for m, scope, _ in pairs:
        if scope.kind in (RoomScopeKind.ALL, RoomScopeKind.SITE):
            for room in rooms:
                named.setdefault(room.room_id, []).append(m)
            added.extend(rooms)
    return _Routed(named, all_rooms, list({r.room_id: r for r in added}.values()))


def _which_change_reply(labels: Sequence[str], quote_number: str | None) -> str:
    """The check cannot tell what the client wants changed: nothing written, nothing
    relayed, the client is asked."""
    reference = f" **{quote_number}**" if quote_number else ""
    where = f" in {_joined(labels)}" if labels else ""
    return (
        f"Prima di preparare la modifica del preventivo{reference} dimmi cosa vuoi cambiare{where}: "
        "una misura, un materiale, un lavoro da aggiungere o da togliere."
    )


def _priced_ids(current: CurrentQuote | None) -> set[str | None]:
    """The sections with a line or a hand-quoted work."""
    if current is None:
        return set()
    return {item.room_id for item in current.items} | {work.room_id for work in current.manual_work}


_REMOVAL_TO_CHECK = (
    "Il cliente ha chiesto di togliere qualcosa, ma non è chiaro quale lavoro: quelli già nel preventivo "
    "sono rimasti, verificare in chat"
)


def _quoted_in(
    room: RoomSchema, current: CurrentQuote | None, spec: RoomInterventionSpec | None, taken_out: Collection[str], *,
    relay: bool,
) -> QuotedWorks | None:
    """What the quote holds for the room and its new analysis keeps. Nothing for a room the
    client takes out, nor in the client's draft for one the client cleared: it starts again
    (D7), while a quote with the team stays whole (D8)."""
    if current is None or room.room_id in taken_out or (room.cleared_at is not None and not relay):
        return None
    library, book_units = load_library(), price_book_units()

    def expand_spec(stored: RoomInterventionSpec) -> Expansion:
        return expand_stored_spec(stored, library or _NO_LIBRARY, book_units, room_type=room.room_type)

    quoted = quoted_works(
        current, room.room_id, spec if library is not None else None, expand_spec, book_units.keys(),
        use_prezzario=settings.PREZZARIO_FALLBACK_ENABLED,
    )
    return None if quoted.empty else quoted


def _leaving(results: list[_UnitResult], current: CurrentQuote | None, taken_out: Collection[str]) -> list[_UnitResult]:
    """The rooms the quote prices, without works now, that the client asked to take out, whole
    or by the only works they had."""
    priced = _priced_ids(current)
    return [
        r for r in results
        if r.unit.section_id in priced and (r.unit.section_id in taken_out or r.analysed.drops_works)
        and not (r.proposed_lines or r.quotable or r.needs_info)
    ]


def _already_quoted(results: list[_UnitResult], current: CurrentQuote | None) -> list[str] | None:
    """The labels of the analysed sections when the analysis proposes no work (and
    asks nothing) for sections the current quote already prices; None otherwise
    ("Aggiungi di nuovo la cucina", 29 Nov 22:12: a request that changes nothing)."""
    if current is None or any(r.proposed_lines or r.quotable or r.needs_info for r in results):
        return None
    # Only room sections: a chat without rooms has no section to tell new work from quoted work.
    priced = {item.room_id for item in current.items} | {work.room_id for work in current.manual_work}
    if not results or any(r.unit.section_id is None or r.unit.section_id not in priced for r in results):
        return None
    return [_room_label(r) for r in results]


# The quote calls that ended before reading what the client asked.
_FAILED_CALL_REPLIES = frozenset({ANALYSIS_FAILED_REPLY, UNEXPECTED_ERROR_REPLY, ROOM_SCOPE_FAILED_REPLY, CHAT_FROZEN_REPLY})


def _rooms_in_question(round_: LastRound | None, rooms: Sequence[RoomSchema]) -> set[str]:
    """The rooms (by id) whose works or measures the last call asked. Not the ones it left out
    for lack of works: that note waits for no answer."""
    if round_ is None:
        return set()
    return {
        room.room_id for room in rooms
        if room.label in round_.asked and gate_line(room.label, _IDLE_ROOM_NOTE) not in round_.reply
    }


async def _new_room_asked(
    db: Any,
    project_id: str,
    history: list[dict[str, Any]],
    all_rooms: Sequence[RoomSchema],
    to_quote: Sequence[RoomSchema],
    current: CurrentQuote,
    verdict: QuoteChange,
    *,
    relay: bool,
) -> bool:
    """The client talked, in messages no quote call read yet, about a room the quote does not
    price and no change already prepared holds: works to analyse, whatever the check made of
    the latest message alone (24 Dec 2026: two rooms to repaint, then "Non so le misure" was
    unclear). An acknowledgement ("grazie") asks nothing, nor does a "no_change" latest message:
    only the ones before it count. A vague latest message that names no room answers what the
    last call asked, when it is the first one after it and is not about a room already priced."""
    if not to_quote:
        return False
    priced = {item.room_id for item in current.items} | {work.room_id for work in current.manual_work}
    quoting = {room.room_id for room in to_quote}
    candidates = [
        room for room in all_rooms
        if room.room_id != DEFAULT_ROOM_ID and room.room_id not in priced
        and (room.cleared_at is None or room.room_id in quoting)
    ]
    named_rooms = [room for room in all_rooms if room.room_id != DEFAULT_ROOM_ID]
    owner = message_rooms(history, all_rooms)
    unread = client_messages_since(history, failed=_FAILED_CALL_REPLIES)
    if verdict is QuoteChange.NO_CHANGE:
        unread = unread[:-1]
    # Named too: "cucina e studio" names two rooms, so the message belongs to neither.
    about = [
        {owner[id(m)]} | _rooms_named(named_rooms, str(m.get("content") or ""))
        for m in unread if m.get("attachments") or not is_acknowledgement(str(m.get("content") or ""))
    ]
    talked = set[str | None]().union(*about)
    if verdict is QuoteChange.UNCLEAR and len(unread) == len(about) == 1 and not talked & (priced - {None, DEFAULT_ROOM_ID}):
        talked |= _rooms_in_question(last_round(history, owner), candidates)
    new = {room.room_id for room in candidates} & talked
    if new and relay:
        try:
            new -= await proposed_room_ids(db, project_id, version=current.version or 1)
        except GoogleAPIError as exc:
            logger.warning("[QuoteTool] Prepared change not readable: the check's verdict stands.",
                           extra={"error_type": type(exc).__name__})
            return False
    if new:
        logger.info("[QuoteTool] Works asked in a room not quoted yet: analysed.", extra={"rooms": sorted(new)})
    return bool(new)


def with_turn_message(history: list[dict[str, Any]], turn_message: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The history with the client's message of this turn at the end. /chat/stream
    saves it after the stream, so while the turn runs Firestore does not hold it;
    once saved (same id) it is not added twice. Only the id proves it: a "sì" like
    an earlier one is a new message."""
    if not turn_message or not turn_message.get("content"):
        return history
    turn_id = turn_message.get("id")
    if turn_id and any(m.get("id") == turn_id for m in history):
        return history
    return [*history, turn_message]


async def suggest_quote_items_wrapper(
    session_id: str,
    project_id: str | None = None,
    user_id: str | None = None,
    turn_message: dict[str, Any] | None = None,
) -> str:
    """
    Analyzes the current chat session and suggests a list of quote items based on the Master Price Book.
    Use this when the user asks for a preliminary quote, cost estimation, or 'what needs to be done'.

    A project with rooms gets one quote with a section per room: every room is
    analysed on its own (its messages, photos, measures and render), in parallel,
    and the rooms are merged by `room_aggregation` (project-wide lines in "Generale").
    Works always go to rooms (30 Nov 2026): the messages without a room are given to
    the rooms they are about by `_route_unassigned` (a place they name becomes a
    room, a doubt is asked); "Generale" is not analysed, it keeps the site costs.

    `turn_message`: the client's message of this turn (see `with_turn_message`).
    """
    target_project_id = project_id or session_id
    try:
        refused = await _analysis_refused(user_id)
        if refused is not None:
            return refused
        db = get_async_firestore_client()
        # The team has the quote: the request is analysed like a first quote but
        # relayed as a proposal for the team, never written on the quote or the card.
        current = await read_quote_status(db, target_project_id)
        relay = current is not None and ai_draft_action(current.status, current.delivery_status) == "relay"

        # 1. Load context (wide window: the original photo analysis and every room discussed)
        repo = ConversationRepository()
        history = with_turn_message(
            await repo.get_context(session_id, limit=_QUOTE_HISTORY_MESSAGES), turn_message
        )
        (to_quote, all_rooms, project_files), stored_specs, current_quote, photo_asked = await asyncio.gather(
            _rooms_to_quote(target_project_id, history), _stored_specs(target_project_id),
            read_current_quote(db, target_project_id), read_photo_questions(db, target_project_id),
        )
        words = _client_words(history)
        # A question about the photo: this message may answer it (else today's path).
        waiting_in = quote_rounds.waiting_rooms(photo_asked.open, current.status if current else None, words)
        quote_number = current.quote_number if current is not None else None
        # A quote exists: a message that changes nothing ends here, before an analysis that
        # never gives the same lines twice (30 Nov 2026: two proposals for "aggiungi di
        # nuovo la cucina"). A removal always goes on (its own rules below).
        # In doubt the client is asked what to change: no analysis, no proposal (decision of 30 Nov 2026).
        if current_quote is not None and not asks_removal(words) and not waiting_in:
            chip_room = _turn_room(history, all_rooms)
            # Works already asked for a room the quote lacks are analysed whatever the latest
            # message says, so no model reads it. An "unclear" latest message counts too,
            # and can only add rooms: checked again after the verdict.
            if await _new_room_asked(
                db, target_project_id, history, all_rooms, to_quote, current_quote, QuoteChange.NO_CHANGE, relay=relay
            ):
                verdict = QuoteChange.CHANGE
            else:
                verdict = await asks_quote_change(
                    words, _last_reply(history), current_quote.items, current_quote.rooms, current_quote.manual_work,
                    recent=_earlier_client_words(history), room=chip_room,
                )
                if verdict is QuoteChange.UNCLEAR and await _new_room_asked(
                    db, target_project_id, history, all_rooms, to_quote, current_quote, verdict, relay=relay
                ):
                    verdict = QuoteChange.CHANGE
            priced = _priced_labels(current_quote)
            # "aggiungila" in the Cucina chip names the chip's room, when the quote prices it.
            rooms_named = _mentioned(priced, words) or [label for label in priced if label == chip_room]
            if verdict is QuoteChange.NO_CHANGE:
                return _no_change_reply(rooms_named, quote_number)
            if verdict is QuoteChange.UNCLEAR:
                return _which_change_reply(rooms_named, quote_number)
        taken_out = _rooms_taken_out(history, all_rooms)
        priced_ids = _priced_ids(current_quote)
        unassigned: list[QuoteAiWarning] = []
        if to_quote and stored_specs is not None:
            stored_specs, unassigned = _with_chat_confirmations(stored_specs, to_quote)

        # A room that cannot be analysed (model or Firestore error) stops the
        # home quote: the other rooms are cancelled, no partial quote is saved.
        failure: BaseExceptionGroup | None = None
        # Counted right before the first analysis: the answers above and the room
        # questions below run no quote model, so they spend nothing.
        results: list[_UnitResult] = []
        round_: LastRound | None = None
        # No Generale analysis any more (works go to rooms): its stored lines are carried over.
        rest_of_home_quoted = False
        try:
            if to_quote:
                # "Il bagno è 8 mq" is the bathroom's talk whatever chip it was typed in.
                owner = message_rooms(history, all_rooms)
                # "Tutte" is the answer of the one room asked, unless it names another.
                if len(waiting_in) == 1 and not _rooms_named([r for r in all_rooms if r.room_id not in waiting_in], words):
                    owner.update(quote_rounds.answer_owners(history, min(waiting_in), failed=_FAILED_CALL_REPLIES))
                round_ = last_round(history, owner)
                general = [m for m in history if owner[id(m)] in (None, DEFAULT_ROOM_ID)]
                # What a room reads beyond its chip's messages in Firestore: the ones that name it
                # from another chip, and this turn's message, saved only after the stream.
                named: dict[str | None, list[dict[str, Any]]] = {}
                for m in history:
                    if owner[id(m)] != m.get("room_id") or m is turn_message:
                        named.setdefault(owner[id(m)], []).append(m)
                # Works always go to rooms (30 Nov 2026): a message without a room is given to the
                # rooms it is about, a place it names becomes a room, a doubt is asked.
                routed = await _route_unassigned(
                    history, owner, all_rooms, to_quote, project_files, session_id, target_project_id
                )
                if isinstance(routed, str):
                    return routed
                all_rooms = routed.rooms
                for room_id, messages in routed.named.items():
                    own = named.setdefault(room_id, [])
                    own.extend(m for m in messages if all(m is not o for o in own))
                to_quote = [*to_quote, *(r for r in routed.rooms_to_add if r.room_id not in {t.room_id for t in to_quote})]
                refusal = await _reserve_analysis(user_id)
                if isinstance(refusal, str):
                    return refusal
                order = {m["id"]: i for i, m in enumerate(history) if m.get("id")}
                semaphore = asyncio.Semaphore(_ROOM_ANALYSIS_CONCURRENCY)
                quoted_specs = stored_specs or {}
                if relay and any(r.cleared_at is not None and r.room_id in priced_ids for r in to_quote):
                    # The clear hides the room's spec, not its works in the team's quote.
                    archived = await _stored_specs(target_project_id, include_archived=True) or {}
                    quoted_specs = {**archived, **quoted_specs}

                async def analyse_room(room: RoomSchema) -> _UnitResult:
                    others = [r.label for r in to_quote if r.room_id != room.room_id]
                    async with semaphore:
                        unit = await _room_unit(
                            room, others, general, project_files, session_id, target_project_id,
                            named=named.get(room.room_id, ()), order=order, rooms=all_rooms,
                            quoted=_quoted_in(
                                room, current_quote, quoted_specs.get(room.room_id), taken_out, relay=relay
                            ),
                        )
                        return await _analyse(
                            unit, session_id, target_project_id, stored_specs, persist_specs=not relay,
                            priced=room.room_id in priced_ids,
                            quoted_skus=section_skus(current_quote, room.room_id, has_quote=current is not None),
                        )

                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(analyse_room(room)) for room in to_quote]
                results = [task.result() for task in tasks]
            else:
                refusal = await _reserve_analysis(user_id)
                if isinstance(refusal, str):
                    return refusal
                unit = await _single_unit(history, session_id)
                results = [
                    await _analyse(
                        unit, session_id, target_project_id, stored_specs, persist_specs=not relay,
                        quoted_skus=section_skus(current_quote, None, has_quote=current is not None),
                    )
                ]
        except* (InsightEngineError, GoogleAPIError, ValidationError, ChatFrozen) as errors:
            failure = errors
        if failure is not None and failure.subgroup(ChatFrozen) is not None:
            return CHAT_FROZEN_REPLY
        if failure is not None:
            logger.error(
                "[QuoteTool] Project analysis failed.",
                extra={"errors": [f"{type(e).__name__}: {str(e)[:200]}" for e in failure.exceptions]},
            )
            # Nothing written, nothing relayed: the team hears of a change only with its proposal.
            return ANALYSIS_FAILED_REPLY
        latest, site = await asyncio.gather(
            _stored_specs(target_project_id),
            remember_site(db, target_project_id, [SiteDetails.model_validate(r.analysis, from_attributes=True) for r in results]),
        )
        results = _with_late_confirmations(results, latest)
        if stored_specs is not None and latest is not None:
            stored_specs = latest  # the rooms the draft keeps follow the card too
        leaving = _leaving(results, current_quote, taken_out)
        analysed = results
        results, left_out = _without_idle_rooms(analysed, round_)
        # A room may be left out only because its one line was: the technician still reads why.
        unassigned += [
            QuoteAiWarning(
                kind=w.kind, message=w.message, room_id=r.unit.section_id, room_label=_room_label(r), skus=list(w.skus),
            )
            for r in analysed if all(r is not kept for kept in results)
            for w in r.expansion.warnings if w.kind == "constraint_applied"
        ]
        # Only sections the quote prices, and no work for any: a removal if the client asked one
        # (the draft drops them), else a request that changes nothing.
        emptied = _already_quoted(results, current_quote) or []
        if len(emptied) == 1 and takes_it_out(words):
            leaving = results  # "toglila": there is one it can be about
            taken_out = {r.unit.section_id for r in results if r.unit.section_id}
        removed = [_room_label(r) for r in leaving] if emptied else []
        if emptied and not removed:
            if takes_it_out(words):
                return _which_room_reply(emptied)
            if asks_removal(words):
                return _which_change_reply(emptied, quote_number)  # something the analysis did not find
            logger.info("[QuoteTool] Nothing to change: the sections are already quoted.", extra={"rooms": emptied})
            return _no_change_reply(emptied, quote_number)
        if removed:
            # Only these sections leave the draft: the others are carried as they are.
            results = leaving
        refusal = None if removed else _rooms_reply(results) if to_quote else _single_unit_reply(results[0])
        if refusal is not None:
            reply = _measures_block(results) + refusal + _left_out_note(left_out)
            # The team hears of the change once, with the proposal the answer makes possible.
            if relay and any(r.needs_info for r in results):
                reply += _PROPOSAL_AFTER_ANSWER
            return reply

        # 8. Prices, one quote for the home (project-wide lines once, in "Generale"),
        # totals and price range: the pipeline the confirmation card uses too.
        # We need a user_id. If not provided, we try to get it from context or use session_id
        final_user_id = user_id or "guest_" + session_id

        # A room the client cleared and did not talk about again (D7).
        archived_room_ids = {r.room_id for r in all_rooms if r.cleared_at is not None} - {
            r.room_id for r in to_quote
        }

        def draft(units: list[_UnitResult], current: CurrentQuote | None) -> tuple[BuiltDraft, CarriedSections]:
            """The draft of `units`, keeping the sections of the current quote the
            analysis did not touch (a quote with the team keeps the archived rooms
            too, D8) but the ones the client takes out; the confirmations no section
            took are a check for the team."""
            home_drops = {sku for r in units for sku in r.analysed.home_drops}
            if current is not None and not relay:
                # A room the client cleared starts again: also from what the team had taken out before.
                cleared = {r.room_id: r.cleared_at for r in all_rooms if r.cleared_at is not None}
                current = replace(current, taken_out={
                    (section, sku): when for (section, sku), when in current.taken_out.items()
                    if section not in cleared or when > cleared[section]
                })
            units = [*units, *(r for r in leaving if all(r.unit.section_id != u.unit.section_id for u in units))]
            built, carried = build_draft_keeping(
                target_project_id,
                final_user_id,
                [UnitBuild(
                    section_id=r.unit.section_id, label=_section_label(r), spec=r.spec,
                    # Here, not in the analysis: a room left without lines must not stop the quote.
                    expansion=without_removed(r.expansion, r.spec, current, r.unit.section_id)
                    if r.spec is not None else r.expansion,
                ) for r in units],
                all_rooms,
                to_quote=bool(to_quote),
                current=replace(current, items=[
                    i for i in current.items if i.room_id != DEFAULT_ROOM_ID or i.sku not in home_drops
                ]) if current is not None and home_drops else current,
                archived_room_ids=archived_room_ids,
                keep_archived=relay,
                rest_of_home_quoted=rest_of_home_quoted,
                stored_specs=stored_specs,
                removed_room_ids={r.unit.section_id for r in [*leaving, *(u for u in units if u.emptied)] if r.unit.section_id},
                team_lines=[line for r in units for line in r.analysed.team_lines],
            )
            # Nothing leaves the quote in silence (a room the client cleared starts again in its draft).
            sections = [(r.unit.section_id, _section_label(r)) for r in units
                        if r.unit.section_id and (relay or r.unit.quoted is not None)]
            sections += [(DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL)] if relay and sections else []
            reduced = [
                warning for section_id, label in sections if current is not None
                and (warning := reduced_works(
                    current, built.quote.items, built.manual_work, section_id, label
                )) is not None
            ]
            # Without rooms the analysis cannot name the quoted work it takes out: the team's line
            # it no longer gives stays, and a removal the client asked is theirs to check.
            left_in = [
                QuoteAiWarning(kind="admin_check", message=team_line_note(sku), skus=[sku])
                for sku in dict.fromkeys(i.sku for i in current.items if i.room_id is None and i.manual_override)
                if sku not in {line.sku for r in units for line in r.expansion.lines}
            ] if current is not None and not to_quote and asks_removal(words) else []
            built = replace(built, ai_warnings=[*built.ai_warnings, *reduced, *left_in, *unassigned])
            return with_site_checks(built, site), carried

        built, carried = draft(results, current_quote)
        # A room left out for lack of works that keeps its section from the quote is not "left out".
        left_out = _still_left_out(
            left_out, {room.room_label for room in built.quote.rooms} | {_room_label(r) for r in leaving}
        )
        if removed and not (built.quote.items or built.manual_work):
            return _emptied_reply(removed, quote_number)
        if not (built.quote.items or built.manual_work):
            return _all_taken_out_reply(quote_number)
        # "Togli il top" and the analysis did not say which quoted work it is: they were all kept.
        unread_removal = (
            current_quote is not None and asks_removal(words) and not leaving
            and any(r.analysed.keeps_works for r in results) and not any(r.analysed.drops_works for r in results)
            # An element the client keeps takes its lines out: the removal was read.
            and not adds_works(built.quote.items, current_quote.items, built.manual_work, current_quote.manual_work)
        )
        if unread_removal and current_quote is not None and not adds_works(
            current_quote.items, built.quote.items, current_quote.manual_work, built.manual_work
        ):
            return _which_change_reply([_room_label(r) for r in results if r.analysed.keeps_works], quote_number)
        if unread_removal:
            unassigned.append(QuoteAiWarning(kind="admin_check", message=_REMOVAL_TO_CHECK))
            built, carried = draft(results, current_quote)
        off_card = [*leaving, *(r for r in results if r.emptied and all(r is not o for o in leaving))]
        if off_card and not relay and stored_specs is not None:
            await _empty_the_card(off_card, target_project_id, taken_out)
        if removed:
            summary = headline = f"Da togliere dal preventivo: {', '.join(removed)}"
        elif to_quote:
            quoted = [r for r in results if r.quotable]
            summary = "\n".join(f"{_room_label(r)}: {r.analysis.summary}" for r in quoted)
            headline = "\n".join(f"**{_room_label(r)}** — {r.analysis.summary}" for r in quoted)
        else:
            summary = results[0].analysis.summary
            headline = f"**{summary}**"

        drops_works = bool(leaving) or any(r.analysed.drops_works for r in results)

        suggested = [s for r in results for s in r.analysed.validated.suggestions]
        debris = load_rules().debris_skus

        def asks_more_of_home() -> bool:
            """More of a line of the whole home the team edited (any line, in a chat without rooms):
            theirs stays, so the draft does not show it. Beside a computed line, that one shows it."""
            section = DEFAULT_ROOM_ID if to_quote else None
            lines = [i for i in current_quote.items if i.room_id == section] if current_quote is not None else []
            beside = {i.sku for i in lines if not i.manual_override}
            team = {i.sku: i.qty for i in lines if i.manual_override and i.sku not in beside}
            return any(s.sku not in debris and s.sku in team and s.qty > team[s.sku] for s in suggested)

        def asks_more() -> bool:
            """The request has something for the team besides the lines of the draft."""
            # A quantity a kept package hides is a request too: its check goes to the team.
            # A line taken out for the client's limit is told to the team: they may have changed idea.
            return (
                drops_works or asks_removal(words) or asks_more_of_home()
                or any(r.analysed.work_notes or r.taken_out for r in results)
            )

        def given_again() -> bool:
            """The analysis gives a line the team had taken out: maybe the client asked for it.
            Debris counts only when the analysis suggests it: the packages' is computed by code."""
            analysed_ids = {r.unit.section_id for r in results}
            asked = any(s.sku in debris for s in suggested)
            return any(
                w.kind == TAKEN_OUT_AGAIN_KIND and w.room_id in analysed_ids and (asked or not set(w.skus) <= debris)
                for w in built.ai_warnings
            )

        def only_kept_out() -> bool:
            """Those lines are all the request has: the draft has the works of the quote, no more and no fewer."""
            if current_quote is None or asks_more() or not given_again():
                return False
            before_after = (current_quote.items, built.quote.items, current_quote.manual_work, built.manual_work)
            return not adds_works(*before_after) and not only_drops(*before_after)

        def asked_lines() -> set[tuple[str | None, str]]:
            """The lines, by room, the client's own words take out with a condition of a package."""
            asked = {(r.unit.section_id, sku) for r in results for sku in r.analysed.asked_out}
            # A room's debris is in "Generale", as containers or as trips.
            return asked | {
                (section, code)
                for room_id, sku in asked if sku in debris
                for section in (room_id, DEFAULT_ROOM_ID) for code in debris
            }

        def model_slip() -> bool:
            """The proposal only drops lines of the team's quote and the client asked no
            removal, or it is the same only because the lines the model left out were kept:
            the model's slip, not a request (30 Nov 2026, MUR-004). Lines the client asked to
            leave out with a condition are a request (28 Dic 2026: "posatelo sopra")."""
            if current_quote is None or asks_more() or given_again():
                return False
            before_after = (current_quote.items, built.quote.items, current_quote.manual_work, built.manual_work)
            if only_asked_goes(*before_after, asked_lines()):
                return False
            return only_drops(*before_after) or (
                any(r.analysed.keeps_works for r in results) and not adds_works(*before_after)
            )

        def slip_reply() -> str:
            logger.info("[QuoteTool] Nothing to change: the proposal only drops lines.")
            return _no_change_reply([_room_label(r) for r in results if r.unit.section_id], quote_number)

        async def relay_proposal() -> ProposalStaged | None:
            """The draft, as a revision proposal waiting for the client's button (the quote is
            not written, the admin hears nothing until the client sends it)."""
            return await stage_proposal(db, target_project_id, proposal=ProposalDraft(
                built=built, summary=summary,
                based_on_version=current_quote.version if current_quote is not None else None,
            ))

        def standard_note() -> str:
            on_card = not relay and all(r.on_card for r in results if r.expansion.windows)
            return reserve_notice([row for r in results for row in r.expansion.windows], on_card=on_card)

        if relay:
            if model_slip():
                return slip_reply()
            relayed = await relay_proposal()
            if relayed is not None:
                return (_kept_out_reply() if only_kept_out() else _staged_reply(relayed.quote_number)) + standard_note()
            # The status changed during the analysis: draft as usual (the save
            # re-checks it), with the specs the card shows saved now.
            results = await _saved_for_the_card(results, target_project_id, stored_specs, priced_ids)
            await _empty_the_card(off_card, target_project_id, taken_out)
            results = _with_late_confirmations(results, await _stored_specs(target_project_id))
            # The quote went back to the client: the draft keeps what the client still has (no D8).
            relay = False
            built, carried = draft(results, current_quote)
        quote = built.quote

        # 9. Save the draft to Firestore (projects/{projectId}/private_data/quote)
        # in a transaction: never overwrite a quote the team is working on, open
        # the next revision of a sent one, assign the PRV number on creation.
        # Dossier for the admin (client, site details, photos/renders):
        # gathered outside the transaction, best-effort, never blocks the draft.
        now = utc_now()
        dossier = await gather_dossier_inputs(db, target_project_id, final_user_id, now)
        request = QuoteRequest(
            summary=summary, channel="chat", session_id=session_id,
            manual_work=built.manual_work, ai_warnings=built.ai_warnings,
        )
        saved = await save_ai_draft(db, target_project_id, quote, request, now=now, dossier=dossier, specs=built.specs)
        reference = f" (riferimento **{saved.quote_number}**)" if saved.quote_number else ""

        if saved.outcome is DraftSaveOutcome.WITH_THE_TEAM:
            # The team took the quote during the analysis: the draft reaches it as a proposal,
            # built as one for the team's quote (its archived rooms kept, D8).
            relay = True
            built, carried = draft(results, current_quote)
            if model_slip():
                return slip_reply()
            relayed = await relay_proposal()
            if relayed is None:
                # The quote changed again: nothing was recorded, so nothing is claimed.
                return (
                    f"Il preventivo{reference} è in preparazione da SYD Bioedilizia proprio in questo momento: "
                    "non ho potuto registrare la tua richiesta. Riprova tra qualche minuto."
                )
            return (_kept_out_reply() if only_kept_out() else _staged_reply(relayed.quote_number)) + standard_note()

        # What only the photo shows is asked once, the draft saved (a removal asks nothing).
        photo_units = [] if removed or only_kept_out() else [
            (r.unit.spec_key, r.unit.room.label if r.unit.room else None, r.expansion.windows, photo_rows(r.unit.photo))
            for r in results
        ]
        asked = await settle_photo_questions(db, target_project_id, photo_questions(photo_units, history, words), now=now)
        closing = _card_note(results) + standard_note()
        if asked:  # the card waits for the answer: nothing is "below" yet, the question stays last
            rows = [row for r in results for row in r.expansion.windows]
            closing = waiting_card_note(any(r.card_to_confirm for r in results), rows) + question_note(asked)

        # 10. Return a NEUTRAL Italian summary — the draft (items + prices) is
        # deliberately NOT shown to the client: the admin reviews and adjusts
        # it first in the dashboard, then the client receives the final quote
        # by email after approval. Only the works summary is disclosed.
        still_valid = (
            " Il preventivo che hai già ricevuto resta valido finché SYD Bioedilizia non ti invia quello aggiornato."
            if saved.outcome is DraftSaveOutcome.REVISED and saved.sent_before
            else ""
        )
        if removed:
            done = (
                f"Ho preparato una nuova versione del preventivo{reference} senza {_joined(removed)}"
                if saved.outcome is DraftSaveOutcome.REVISED
                else f"Ho tolto {_joined(removed)} dalla richiesta di preventivo{reference}"
            )
            return (
                f"{done}, non ancora inviata.{still_valid} "
                f"Quando la invii a SYD Bioedilizia con il pulsante «{SEND_BUTTON}», riceverai il preventivo "
                "aggiornato via email."
            )
        if only_kept_out():
            to_complete = f"\n\n{_CARD_DRAFT_NOTE}" if any(r.card_to_confirm for r in results) else ""
            to_complete += standard_note()
            return _measures_block(results) + _kept_out_reply() + still_valid + _left_out_note(left_out) + to_complete
        headline += _manual_work_note(built.manual_work) + _left_out_note(left_out)
        # What this request analysed: the carried sections are the team's business.
        carried_ids = {room.room_id for room in carried.rooms}
        analysed_rooms = [room for room in quote.rooms if room.room_id not in carried_ids]
        analysed_lines = len(quote.items) - len(carried.items)
        room_labels = ", ".join(room.room_label for room in analysed_rooms)
        sections = f" in {len(analysed_rooms)} sezioni ({room_labels})" if len(analysed_rooms) > 1 else ""
        if saved.outcome is DraftSaveOutcome.REVISED:
            return (
                _measures_block(results)
                + f"{headline}\n\n"
                f"Ho preparato una nuova versione del preventivo{reference}, non ancora inviata: ho identificato "
                f"{analysed_lines} lavorazioni{sections}.{still_valid}\n\n"
                "Quando la invii a SYD Bioedilizia, riceverai il preventivo aggiornato via email.\n\n"
                + closing
            )
        response = (
            _measures_block(results)
            + f"{headline}\n\n"
            f"Ho registrato la tua richiesta di preventivo{reference}, non ancora inviata: ho identificato "
            f"{analysed_lines} lavorazioni{sections}.\n\n"
            "Quando la invii a SYD Bioedilizia, riceverai il preventivo dettagliato via email.\n\n"
            + closing
        )

        # The team is notified only by the "Invia richiesta" button of the card (U1).

        return response

    except ChatFrozen:
        logger.info("[QuoteTool] The client opened another chat meanwhile: quote not written.")
        return CHAT_FROZEN_REPLY
    except Exception:
        logger.error("[QuoteTool] Unexpected error during quote generation.", exc_info=True)
        # It may come after a write (draft saved, request relayed): nothing is claimed either way.
        return UNEXPECTED_ERROR_REPLY

suggest_quote_items = suggest_quote_items_wrapper
