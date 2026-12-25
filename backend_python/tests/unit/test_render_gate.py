"""The router hands a turn to `design` only when the client wants to see the result (24 Dec
2026: two photos and "Voglio ridipingere", then "Partiamo da camera da letto", and the design
agent asked what to keep). With ADK's runner and the router's own hooks, scripted models."""
from collections.abc import Sequence

import pytest
from google.adk.agents import LlmAgent
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from src.adk.adk_orchestrator import _history_events
from src.adk.agents import design_agent, syd_orchestrator
from src.adk.session_context import HOUSE_QUOTE_STATE_KEY, session_context_delta
from src.adk.turn_reading import message_text, routing_of
from src.services.card_event import CARD_EVENT_TEXTS
from src.services.quote_step import STEP_REFUSED_PREFIX
from tests.unit.adk_event_fakes import text_event, user_message
from tests.unit.test_quote_gate import _say, _ScriptedLlm

ROUTER = syd_orchestrator.name
QUESTION = "Come vuoi procedere? 1. Rendering 2. Preventivo 3. Solo analisi"
WHICH_ROOM = "È giusto? Da quale stanza partiamo?"
REPAINT = [text_event("user", "Voglio ridipingere"), text_event(ROUTER, WHICH_ROOM)]


def _to(agent: str) -> types.Content:
    call = types.FunctionCall(name="transfer_to_agent", args={"agent_name": agent})
    return types.Content(role="model", parts=[types.Part(function_call=call)])


def _state(quote: dict | None = None) -> dict:
    return {**session_context_delta(is_guest=False, phone_on_file=True, session_id="p1"), HOUSE_QUOTE_STATE_KEY: quote or {}}


async def _turn(
    words: str, router: list[types.Content], *, before: Sequence[Event] = REPAINT, quote: list[types.Content] | None = None,
    state: dict | None = None,
) -> list[Event]:
    """One turn of a router with the real hooks and scripted sub-agents."""
    def agent(name: str, script: list[types.Content], **kwargs) -> LlmAgent:
        return LlmAgent(name=name, model=_ScriptedLlm(script=script, requests=[]), **kwargs)

    root = agent(
        ROUTER, router, instruction=syd_orchestrator.instruction, before_tool_callback=syd_orchestrator.before_tool_callback,
        sub_agents=[
            agent("design", [_say("Cosa vuoi conservare?")], disallow_transfer_to_peers=True),
            agent("quote", quote or [_say("Quanti metri quadri?")], disallow_transfer_to_peers=True),
        ],
    )
    service = InMemorySessionService()
    session = await service.create_session(app_name="t", user_id="u", state=_state() if state is None else state)
    for event in before:
        await service.append_event(session, event.model_copy(deep=True))
    runner = Runner(app_name="t", agent=root, session_service=service)
    return [e async for e in runner.run_async(user_id="u", session_id=session.id, new_message=user_message(words))]


def _reply(events: list[Event]) -> tuple[str, str]:
    return next((e.author, text) for e in reversed(events) if (text := message_text(e.content)))


def _refusals(events: list[Event]) -> list[str]:
    results = [(r.response or {}).get("result") for e in events for r in e.get_function_responses()]
    return [r for r in results if isinstance(r, str) and r.startswith(STEP_REFUSED_PREFIX)]


@pytest.mark.parametrize("before", [REPAINT, []])
async def test_a_client_who_asked_for_no_rendering_gets_the_question(before: list[Event]):
    words = "Partiamo da camera da letto" if before else "Voglio ridipingere"
    events = await _turn(words, [_to("design"), _say(QUESTION)], before=before)
    assert _reply(events) == (ROUTER, QUESTION)
    [refusal] = _refusals(events)
    assert "1/2/3" in refusal


async def test_a_stored_quote_is_no_choice():
    state = _state({"status": "in_review", "quote_number": "PRV-2026-0003"})
    events = await _turn("Partiamo da camera da letto", [_to("design"), _say(QUESTION)], state=state)
    assert _reply(events) == (ROUTER, QUESTION)


@pytest.mark.parametrize(("before", "words"), [
    (REPAINT, "Fammi vedere come verrebbe la camera"),
    ([], "Vorrei un render del bagno"),
    ([*REPAINT, text_event("user", "camera"), text_event(ROUTER, QUESTION)], "1"),
    ([text_event("user", "Vorrei un render"), text_event(ROUTER, WHICH_ROOM)], "Partiamo da camera da letto"),
])
async def test_who_wants_a_rendering_reaches_design_at_once(before: list[Event], words: str):
    events = await _turn(words, [_to("design")], before=before)
    assert _reply(events)[0] == "design" and not _refusals(events)


async def test_a_quote_already_talked_about_goes_to_quote_without_the_question():
    before = [text_event("user", "Mi serve un preventivo"), text_event(ROUTER, WHICH_ROOM)]
    events = await _turn("Partiamo da camera da letto", [_to("design"), _to("quote")], before=before)
    assert _reply(events)[0] == "quote"
    [refusal] = _refusals(events)
    assert "`quote`" in refusal and "1/2/3" not in refusal


async def test_the_router_is_stopped_once_per_turn():
    """Words the reader does not know: the router may insist, and nothing loops."""
    events = await _turn("Che effetto farebbe un verde salvia?", [_to("design"), _to("design")])
    assert _reply(events)[0] == "design" and len(_refusals(events)) == 1


async def test_a_turn_quote_gave_back_is_not_sent_to_quote_again():
    before = [text_event("user", "Mi serve un preventivo"), text_event(ROUTER, "Certo.")]
    events = await _turn("e in verde salvia?", [_to("quote"), _to("design")], before=before, quote=[_to(ROUTER)])
    assert _reply(events)[0] == "design" and not _refusals(events)


async def test_the_other_agents_are_never_stopped():
    events = await _turn("Rifacciamo il pavimento", [_to("quote")])
    assert _reply(events)[0] == "quote" and not _refusals(events)


async def test_the_gate_is_off_outside_a_chat_turn():
    """No session facts: an eval without the orchestrator."""
    events = await _turn("Partiamo da camera da letto", [_to("design")], state={})
    assert _reply(events)[0] == "design"


async def test_a_tool_result_of_a_restored_chat_is_not_the_client_s_words():
    """After a restart the stored tool results are user content: "render" there is no request."""
    restored = _history_events([
        {"role": "user", "content": "Voglio ridipingere"},
        {"role": "tool", "content": "Nessun render del progetto"},
        {"role": "assistant", "content": WHICH_ROOM},
    ])
    events = await _turn("Partiamo da camera da letto", [_to("design"), _say(QUESTION)], before=restored)
    assert _reply(events) == (ROUTER, QUESTION)


@pytest.mark.parametrize("signal", list(CARD_EVENT_TEXTS.values()))
async def test_a_button_of_the_card_is_not_the_client_s_words(signal: str):
    before = [text_event("user", "Vorrei un render"), text_event("design", "Ecco."),
              text_event("user", f"###\n{signal}\n###"), text_event(ROUTER, "Richiesta inviata.")]
    events = await _turn("ora cambia il colore delle pareti in verde", [_to("design")], before=before)
    assert _reply(events)[0] == "design" and not _refusals(events)


async def test_an_answer_with_a_photo_is_read_without_its_label():
    before = [*REPAINT, text_event("user", "camera"), text_event(ROUTER, QUESTION)]
    events = await _turn("###\n1\n###\n[Foto f_1 · Camera]", [_to("design")], before=before)
    assert _reply(events)[0] == "design" and not _refusals(events)


@pytest.mark.parametrize("before", [[], [text_event("user", "Mi serve un preventivo"), text_event(ROUTER, "Certo.")]])
async def test_every_refusal_tells_the_router_how_to_go_on(before: list[Event]):
    """A rendering asked in words the reader does not know is never lost."""
    events = await _turn("Che effetto farebbe un verde salvia?", [_to("design"), _to("design")], before=before)
    [refusal] = _refusals(events)
    assert "richiama transfer_to_agent" in refusal and _reply(events)[0] == "design"


async def test_the_refusal_is_logged_without_the_client_s_words(caplog):
    caplog.set_level("INFO")
    await _turn("Partiamo da camera da letto", [_to("design"), _say(QUESTION)])
    [record] = [r for r in caplog.records if getattr(r, "event", None) == "render_path_gate"]
    assert record.path_choice is None and "camera" not in str(record.__dict__)


async def test_a_refused_transfer_is_not_a_transfer_in_the_routing_log():
    events = await _turn("Partiamo da camera da letto", [_to("design"), _say(QUESTION)])
    routing = routing_of(events, events[-1].invocation_id, ROUTER)
    assert routing["router_transfers"] == [] and routing["answered_by"] == ROUTER


def test_the_gate_names_the_design_agent():
    from src.adk.render_gate import DESIGN_AGENT

    assert DESIGN_AGENT == design_agent.name


def test_the_prompts_ask_the_question_when_the_client_picks_the_room():
    prompt = str(syd_orchestrator.static_instruction)
    intent_first = prompt.split("Regola Intent-First su Upload")[1].split("### ")[0]
    assert "Nel turno in cui il cliente sceglie la stanza" in intent_first and "select_room" in intent_first
    assert STEP_REFUSED_PREFIX in prompt
    chosen = prompt.split("Quando il cliente sceglie\n   da quale stanza partire")[1].split("\n3. ")[0]
    assert "rendering, preventivo o sola analisi" in " ".join(chosen.split())
