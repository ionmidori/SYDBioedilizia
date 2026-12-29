"""
When the photos of a room are measured: only for a quote.

The measurement costs a model call per photo and only the quote reads it, so a photo
sent to see a rendering, or for an analysis, waits. A room tool asks for the measure
only when the turn is `quote`'s or the client has chosen a quote; every time `quote`
starts, every room of the project is asked (the draft analyses each of them).
`request_rooms_vision` reads only the rooms whose photos can still add something: when
each was measured is in the room index, read with the turn.

Nothing is written to the session state: from `quote`'s callback that would add an event
before the model call, and a video the model refuses would no longer be retried.
"""
from __future__ import annotations

from datetime import datetime

from google.adk.agents.callback_context import CallbackContext
from google.adk.tools import ToolContext

from src.adk.session_context import ROOMS_STATE_KEY, SESSION_CONTEXT_STATE_KEY
from src.adk.turn_reading import READ_ERRORS, client_talk
from src.core.logger import get_logger
from src.schemas.room import DEFAULT_ROOM_ID
from src.services.path_choice import PathChoice, path_choice
from src.services.room_photo_vision import request_room_vision, request_rooms_vision

logger = get_logger(__name__)

QUOTE_AGENT = "quote"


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
    _log("now" if now else "not_yet")


async def measure_rooms_for_quote(callback_context: CallbackContext) -> None:
    """`before_agent_callback` of `quote`: ask the measure of every room of the project.
    Returns None: content would skip the agent."""
    state = callback_context.state
    facts = state.get(SESSION_CONTEXT_STATE_KEY)
    if not facts or facts.get("is_guest"):
        return None  # not a chat turn, or a guest: only registered users have rooms
    try:
        texts = [words for _, words in client_talk(callback_context.session.events)]
    except READ_ERRORS as e:
        logger.warning(f"[RoomVisionGate] Turn not read, no measurement now: {type(e).__name__}")
        return None
    rooms = {
        r["room_id"]: datetime.fromisoformat(at) if (at := r.get("measured_at")) else None
        for r in state.get(ROOMS_STATE_KEY) or [] if r["room_id"] != DEFAULT_ROOM_ID
    }
    if rooms:
        request_rooms_vision(callback_context.session.id, rooms, texts)
        _log("quote_started")
    return None


def _log(outcome: str) -> None:
    logger.info(f"[RoomVisionGate] {outcome}", extra={"event": "room_vision_gate", "outcome": outcome})
