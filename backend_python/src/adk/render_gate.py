"""
The gate between the router and the `design` agent: the turn goes there only when the
client asked to see the result (`src/services/path_choice.py`).

24 Dec 2026: two photos and "Voglio ridipingere", then "Partiamo da camera da letto", and
the router passed the turn to `design`, which asked what to keep. The router's rules say
to ask first (rendering, quote or analysis); this before_tool_callback makes sure of it.

It stops the router once per turn: the words may ask for a rendering in a way the reader
does not know, so a router that insists goes through, and nothing loops. Out of a chat
turn, or when the session cannot be read, it stops nothing.
"""
from __future__ import annotations

from typing import Any

from google.adk.tools import BaseTool, ToolContext

from src.adk.session_context import SESSION_CONTEXT_STATE_KEY
from src.adk.turn_reading import READ_ERRORS, TRANSFER_TOOL, client_talk, handed_back, refused_calls
from src.core.logger import get_logger
from src.services.path_choice import PathChoice, path_choice
from src.services.quote_step import STEP_REFUSED_PREFIX

logger = get_logger(__name__)

DESIGN_AGENT = "design"

# In every refusal: the reader may have missed a request, which must never be lost.
_IF_ASKED = (
    "Se in questo messaggio chiede di vedere o immaginare il risultato, o state già preparando un rendering, "
    f"richiama transfer_to_agent verso `{DESIGN_AGENT}`. Altrimenti"
)
_ASK_FIRST = (
    f"{STEP_REFUSED_PREFIX}: il cliente non ha ancora detto se vuole un rendering, un preventivo o solo un'analisi. "
    f"{_IF_ASKED} rispondi tu: se ha scelto una stanza chiama select_room, poi fai la domanda 1/2/3 e fermati."
)
_GO_TO = (
    f"{STEP_REFUSED_PREFIX}: il cliente ha scelto {{choice}}, non un rendering. {_IF_ASKED} passa il turno a "
    "`{agent}` con transfer_to_agent, senza scrivere testo."
)
_REFUSALS: dict[PathChoice | None, str] = {
    None: _ASK_FIRST,
    PathChoice.QUOTE: _GO_TO.format(choice="il preventivo", agent="quote"),
    PathChoice.ANALYSIS: _GO_TO.format(choice="la sola analisi", agent="triage"),
}


async def render_path_gate(tool: BaseTool, args: dict[str, Any], tool_context: ToolContext) -> dict[str, str] | None:
    """None to let the router's tool run; otherwise the answer it gets instead."""
    if tool.name != TRANSFER_TOOL or args.get("agent_name") != DESIGN_AGENT:
        return None
    session, turn = tool_context.session, tool_context.invocation_id
    if not session.state.get(SESSION_CONTEXT_STATE_KEY):
        return None  # not a chat turn of the orchestrator (no session facts)
    try:
        if TRANSFER_TOOL in refused_calls(session.events, turn):
            return None
        choice = path_choice(client_talk(session.events))
        # The agent of that choice gave the turn back: sending it there again would loop.
        if choice is not None and handed_back(session.events, turn, tool_context.agent_name):
            return None
    except READ_ERRORS as e:
        logger.warning(f"[RenderGate] Choice not read, turn let through: {type(e).__name__}")
        return None
    if choice is PathChoice.RENDER:
        return None
    logger.info(
        "[RenderGate] Turn kept away from design",
        extra={"event": "render_path_gate", "path_choice": choice.value if choice else None},
    )
    return {"result": _REFUSALS[choice]}
