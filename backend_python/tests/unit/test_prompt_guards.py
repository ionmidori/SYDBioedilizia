"""Checks on the prompts of every agent, without calling a model.

The prompts said `request_login_adk` while the tool declared to the model is
`request_login`: no test read all the prompts together."""
import ast
import json
import re
from collections import Counter
from pathlib import Path

from src.adk import agents
from src.adk.session_context import company_facts_block
from src.prompts.components.chats import CHATS_PROTOCOL
from src.prompts.components.company import COMPANY_INFO_PROTOCOL
from src.prompts.components.handoff import handoff_protocol
from src.prompts.components.identity import OUTPUT_RULES, QUESTION_LIMIT_PROTOCOL
from src.prompts.components.modes import ROOMS_PROTOCOL, WORK_SCOPE_CHECK
from src.prompts.components.security import SECURITY_GUARDRAILS, SECURITY_GUARDRAILS_TAIL
from src.services.company_info_service import CompanyInfoService
from src.services.insight_engine import InsightEngine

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
    """`<tool>_adk` is the Python variable: the model only knows the declared name. Only the names
    of today's tools are read: a tool removed from every agent is not looked for."""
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
    # A shared line pasted back into a prompt reads like the shared one: it must be written once.
    written = Counter(line for _, text in _source_texts() for line in _long_lines(text))
    assert not {line: written[line] for line in shared if written[line] > 1}


_TURN_DATA = {
    "placeholder": re.compile(r"\{[^{}\n]*\}"),
    "date": re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b20\d\d\b"),
    "uuid": re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE),
    "email": re.compile(r"\b[\w.+-]+@[\w-]+\.\w+"),
    "phone": re.compile(r"\+39[\s\d]{6,}"),
}


def test_static_instruction_has_no_turn_data():
    """The static instruction is the same for every session (Gemini's cache reads it as a prefix):
    what changes goes in the session block, the company's data in the SCHEDA SYD."""
    facts = {line.strip() for line in company_facts_block(CompanyInfoService.snapshot()).splitlines()}
    facts = {line for line in facts if len(line) >= 20}  # shorter ones are plain words ("Nuovi impianti")
    assert facts
    for agent in _AGENTS:
        prompt = agent.static_instruction
        assert isinstance(prompt, str), agent.name
        found = {kind: pattern.findall(prompt) for kind, pattern in _TURN_DATA.items() if pattern.search(prompt)}
        assert not found, (agent.name, found)
        assert not [fact for fact in facts if fact in prompt], agent.name


# Characters, measured on 26 Dec 2026. Who shortens a text lowers its ceiling in the same PR; a
# ceiling goes up only for a rule the PR needs and declares. The sum of the prompts never goes up.
_PROMPT_CEILINGS = {"syd_orchestrator": 26_952, "triage": 23_352, "design": 29_375, "quote": 43_715}
_ALL_PROMPTS_CEILING = 123_394
_TOOLS_CEILINGS = {"syd_orchestrator": 4_866, "triage": 5_933, "design": 8_372, "quote": 7_195}
# 27 Dec 2026 (L4): what the new package conditions mean, the model chooses them.
# 28 Dec 2026: a condition the client asks goes in `covered_by`, or the change never reaches the team.
_INSIGHT_RULES_CEILING = 12_480  # without the price book and the packages, which grow with the data


def _declared_length(tool) -> int:
    declaration = tool._get_declaration().model_dump(mode="json", exclude_none=True)
    return len(json.dumps(declaration, ensure_ascii=False))


def test_prompt_length_stays_under_its_ceiling():
    prompts = {agent.name: len(str(agent.static_instruction)) for agent in _AGENTS}
    lengths = {f"prompt of {name}": (size, _PROMPT_CEILINGS[name]) for name, size in prompts.items()}
    lengths["all the prompts"] = (sum(prompts.values()), _ALL_PROMPTS_CEILING)
    for agent in _AGENTS:
        size = sum(_declared_length(tool) for tool in agent.tools)
        lengths[f"tools of {agent.name}"] = (size, _TOOLS_CEILINGS[agent.name])
    lengths["InsightEngine rules"] = (len(InsightEngine()._build_system_prompt("", "")), _INSIGHT_RULES_CEILING)
    over = {what: f"{size} > {ceiling}" for what, (size, ceiling) in lengths.items() if size > ceiling}
    assert not over, f"too long: {over}. Shorten the text, or raise the ceiling and say why in the PR."
