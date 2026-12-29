"""
When the photos of a room are measured: only for a quote.

The measurement costs a model call per photo and only the quote reads it, so a photo
sent to see a rendering, or for an analysis, waits. A room tool asks for the measure
only when the turn is `quote`'s or the client has chosen a quote; when `quote` starts,
every room of the project not asked yet is asked (the draft analyses each of them).
`request_room_vision` decides whether the photos can still add something, so asking a
room already measured costs no model call.

Whether a room was asked is one state key per room: tools called in parallel each write
their own state delta, and a list would keep only the last one. A missing key (the
session rebuilt after a restart) means "ask".
"""
from __future__ import annotations

from google.adk.agents.callback_context import CallbackContext
from google.adk.tools import ToolContext

from src.adk.session_context import (
    ACTIVE_ROOM_STATE_KEY,
    ROOMS_STATE_KEY,
    SESSION_CONTEXT_STATE_KEY,
    TURN_MESSAGE_STATE_KEY,
)
from src.adk.turn_reading import READ_ERRORS, client_talk, client_words
from src.core.logger import get_logger
from src.schemas.room import DEFAULT_ROOM_ID
from src.services.path_choice import PathChoice, path_choice
from src.services.room_photo_vision import request_room_vision
from src.services.window_measures import windows_need_the_photo

logger = get_logger(__name__)

QUOTE_AGENT = "quote"
_ASKED_KEY = "syd_room_vision_asked:"  # + room id


def measure_or_wait(tool_context: ToolContext, project_id: str, room_id: str) -> None:
    """A room tool has photos to measure: now for a quote, otherwise when `quote` starts."""
    try:
        talk = client_talk(tool_context.session.events)
        now = tool_context.agent_name == QUOTE_AGENT or path_choice(talk) is PathChoice.QUOTE
    except READ_ERRORS as e:
        logger.warning(f"[RoomVisionGate] Choice not read, no measurement now: {type(e).__name__}")
        talk, now = [], False
    if now:
        request_room_vision(project_id, room_id, [words for _, words in talk])
    tool_context.state[_ASKED_KEY + room_id] = now
    _log("now" if now else "not_yet")


async def measure_rooms_for_quote(callback_context: CallbackContext) -> None:
    """`before_agent_callback` of `quote`: ask the measure of every room not asked yet,
    and again of a room this turn adds to. Returns None: content would skip the agent."""
    state = callback_context.state
    facts = state.get(SESSION_CONTEXT_STATE_KEY)
    if not facts or facts.get("is_guest"):
        return None  # not a chat turn, or a guest: only registered users have rooms
    try:
        texts = [words for _, words in client_talk(callback_context.session.events)]
        added_to = _rooms_this_turn_adds_to(callback_context)
    except READ_ERRORS as e:
        logger.warning(f"[RoomVisionGate] Turn not read, no measurement now: {type(e).__name__}")
        return None
    asked = False
    for room in state.get(ROOMS_STATE_KEY) or []:
        room_id = room["room_id"]
        if room_id == DEFAULT_ROOM_ID or (state.get(_ASKED_KEY + room_id) and room_id not in added_to):
            continue
        request_room_vision(callback_context.session.id, room_id, texts)
        state[_ASKED_KEY + room_id] = asked = True
    if asked:
        _log("quote_started")
    return None


def _rooms_this_turn_adds_to(context: CallbackContext) -> set[str]:
    """Rooms this turn may have added something to without a room tool: photos sent with
    a room's chip (filed at upload) and windows named now (the active room), which the
    measures the client gave had left unread."""
    rooms: set[str] = set()
    message = context.state.get(TURN_MESSAGE_STATE_KEY) or {}
    if message.get("photos") and message.get("room_id"):
        rooms.add(message["room_id"])
    active = context.state.get(ACTIVE_ROOM_STATE_KEY)
    words = client_words(context.session.events, context.invocation_id, context.user_content)
    if active and windows_need_the_photo([words], []):
        rooms.add(active)
    return rooms


def _log(outcome: str) -> None:
    logger.info(f"[RoomVisionGate] {outcome}", extra={"event": "room_vision_gate", "outcome": outcome})
