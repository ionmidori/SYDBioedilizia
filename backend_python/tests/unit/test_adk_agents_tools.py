"""Every agent that reads the rooms protocol has the tools the protocol calls.

29 Nov 2026, 22:12: the orchestrator followed rule 4 ("chiama get_room_context")
without the tool: ADK answered "Tool not found" and the turn lost a model call.
The orchestrator decides who works on a room, so it reads the room itself."""
import re

import pytest
from src.adk import agents
from src.prompts.components.modes import ROOMS_PROTOCOL

# "get_room_context(room_id=...)": a call the protocol asks for.
_CALLED = set(re.findall(r"\b([a-z]+(?:_[a-z]+)+)\(", ROOMS_PROTOCOL))
_AGENTS = [agents.syd_orchestrator, agents.triage_agent, agents.design_agent, agents.quote_agent]


def test_the_protocol_calls_room_tools():
    assert {"select_room", "assign_media_to_room", "rename_room", "get_room_context"} <= _CALLED


@pytest.mark.parametrize("agent", _AGENTS, ids=lambda a: a.name)
def test_every_agent_has_the_room_tools_the_protocol_calls(agent):
    assert ROOMS_PROTOCOL in agent.static_instruction
    tools = {tool.name for tool in agent.tools}
    assert _CALLED <= tools, sorted(_CALLED - tools)
