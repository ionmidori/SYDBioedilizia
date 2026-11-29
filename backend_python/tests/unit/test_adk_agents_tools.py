"""Every agent that reads the rooms protocol has the tools the protocol calls;
every sub-agent knows when to give the turn back to the orchestrator.

29 Nov 2026, 22:12: the orchestrator followed rule 4 ("chiama get_room_context")
without the tool: ADK answered "Tool not found" and the turn lost a model call.
The orchestrator decides who works on a room, so it reads the room itself."""
import re

import pytest
from src.adk import agents
from src.prompts.components.handoff import ORCHESTRATOR_NAME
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


@pytest.mark.parametrize("agent", _AGENTS[1:], ids=lambda a: a.name)
def test_every_sub_agent_gives_the_turn_back_to_the_orchestrator(agent):
    """The orchestrator decides who works on a request; a sub-agent outside its task
    or without the tool hands the turn back instead of improvising (29 Nov 2026)."""
    assert ORCHESTRATOR_NAME == agents.syd_orchestrator.name
    assert agent.parent_agent is agents.syd_orchestrator and not agent.disallow_transfer_to_parent
    assert agent.disallow_transfer_to_peers  # only the orchestrator decides who works on a request
    prompt = str(agent.static_instruction)
    assert "## PASSAGGIO DEL TURNO" in prompt
    assert f'transfer_to_agent(agent_name="{ORCHESTRATOR_NAME}")' in prompt
