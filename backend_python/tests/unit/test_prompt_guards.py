"""Checks on the prompts of every agent, without calling a model.

The prompts said `request_login_adk` while the tool declared to the model is
`request_login`: no test read all the prompts together."""
import ast
import re
from pathlib import Path

from src.adk import agents
from src.prompts.components.chats import CHATS_PROTOCOL
from src.prompts.components.company import COMPANY_INFO_PROTOCOL
from src.prompts.components.handoff import handoff_protocol
from src.prompts.components.identity import OUTPUT_RULES, QUESTION_LIMIT_PROTOCOL
from src.prompts.components.modes import ROOMS_PROTOCOL, WORK_SCOPE_CHECK
from src.prompts.components.security import SECURITY_GUARDRAILS, SECURITY_GUARDRAILS_TAIL

_AGENTS = (agents.syd_orchestrator, agents.triage_agent, agents.design_agent, agents.quote_agent)
_TOOLS = {agent.name: {tool.name for tool in agent.tools} for agent in _AGENTS}
_ALL_TOOLS = set().union(*_TOOLS.values())
_SRC = Path(agents.__file__).parents[1]


def _source_texts() -> list[tuple[str, str]]:
    """Every string written in `src/`, with its file: the prompts, the session block, the
    step lines, the docstrings and the answers of the tools."""
    return [
        (path.relative_to(_SRC).as_posix(), node.value)
        for path in sorted(_SRC.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_every_tool_named_in_a_prompt_is_declared():
    """`<tool>_adk` is the Python variable: the model only knows the declared name."""
    variable_name = re.compile(rf"\b(?:{'|'.join(sorted(_ALL_TOOLS))})_adk\b")
    texts = [(agent.name, str(agent.static_instruction)) for agent in _AGENTS] + _source_texts()
    wrong = sorted({(where, name) for where, text in texts for name in variable_name.findall(text)})
    assert not wrong, f"names the model cannot call: {wrong}"


# Tools a prompt names although its agent does not have them: to forbid them, or to say what
# another agent does. Triage: "NO PYTHON/CODE", the video protocol and the shared blocks.
_NAMED_WITHOUT_HAVING = {
    "syd_orchestrator": {"generate_render", "request_login", "retrieve_knowledge", "suggest_quote_items"},
    "triage": {"generate_render", "request_login", "suggest_quote_items"},
    "design": {"suggest_quote_items"},
    "quote": {"generate_render"},
}


def test_a_tool_the_agent_lacks_is_only_named_to_forbid_or_explain():
    """A call to a tool the agent lacks costs a model call ("Tool not found", 29 Nov 2026). A new
    name here needs a reason; one no longer named leaves the list."""
    named = {
        agent.name: {tool for tool in _ALL_TOOLS if re.search(rf"\b{tool}\b", str(agent.static_instruction))}
        for agent in _AGENTS
    }
    assert {name: tools - _TOOLS[name] for name, tools in named.items()} == _NAMED_WITHOUT_HAVING


# The blocks several agents import on purpose: one text, changed in one place.
_SHARED_BLOCKS = (
    SECURITY_GUARDRAILS,
    SECURITY_GUARDRAILS_TAIL,
    OUTPUT_RULES,
    QUESTION_LIMIT_PROTOCOL,
    ROOMS_PROTOCOL,
    WORK_SCOPE_CHECK,
    CHATS_PROTOCOL,
    COMPANY_INFO_PROTOCOL,
    handoff_protocol("", ""),
)
_LONG_LINE = 80


def _long_lines(text: str) -> set[str]:
    return {line.strip() for line in text.splitlines() if len(line.strip()) >= _LONG_LINE}


def test_no_long_line_is_repeated_between_agents():
    """A rule copied into two prompts gets changed in one only: put it in a shared constant."""
    shared = set().union(*map(_long_lines, _SHARED_BLOCKS))
    owners: dict[str, list[str]] = {}
    for agent in _AGENTS:
        for line in _long_lines(str(agent.static_instruction)) - shared:
            owners.setdefault(line, []).append(agent.name)
    repeated = {line: names for line, names in owners.items() if len(names) > 1}
    assert not repeated
