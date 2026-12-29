"""A room's photos are measured only for a quote (plan L5 PR 4b-2): a rendering or an
analysis starts no measurement, and when `quote` starts every room of the project is asked."""
import asyncio
from collections.abc import Sequence
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.adk.agents import LlmAgent
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from src.adk import room_vision_gate as gate
from src.adk import tools
from src.adk.agents import design_agent, quote_agent, syd_orchestrator, triage_agent
from src.adk.session_context import ROOMS_STATE_KEY, room_index_entry, session_context_delta
from src.schemas.intervention_spec import RoomInterventionSpec, StoredMeasure
from src.schemas.room import DEFAULT_ROOM_ID, RoomSchema
from src.services import photo_measurement
from src.services import room_photo_vision as vision
from src.utils.datetime_utils import utc_now
from tests.unit.adk_event_fakes import text_event, user_message
from tests.unit.test_quote_gate import _say, _ScriptedLlm
from tests.unit.test_room_photo_vision import MEASURES, PROJECT, ROOM, _bytes, _file, _read, _repo, _room

ROUTER = syd_orchestrator.name
BATH = "r_bagno"
KITCHEN = "r_cucina"
RENDER_WISH = [text_event("user", "Vorrei un render del bagno"), text_event("design", "Ecco il render.")]
QUOTE_WISH = [text_event("user", "Mi serve un preventivo"), text_event(ROUTER, "Certo.")]


def _state(*rooms: str, guest: bool = False, measured_at: datetime | None = None) -> dict:
    index = [room_index_entry(room_id, room_id, "altro", measured_at=measured_at) for room_id in rooms or (ROOM,)]
    return {**session_context_delta(is_guest=guest, phone_on_file=True, session_id=PROJECT), ROOMS_STATE_KEY: index}


def _context(words: str, *, before: Sequence[Event] = (), state: dict | None = None, agent: str = ROUTER) -> SimpleNamespace:
    """What a tool or a callback reads in the turn where the client writes `words`."""
    message = f"###\n{words}\n###"
    events = [*before, text_event("user", message, "inv-now")]
    return SimpleNamespace(
        session=SimpleNamespace(id=PROJECT, events=events), state=_state() if state is None else state,
        agent_name=agent, invocation_id="inv-now", user_content=user_message(message),
    )


@pytest.fixture
def request_vision(monkeypatch) -> MagicMock:
    request = MagicMock(return_value=None)
    monkeypatch.setattr(gate, "request_room_vision", request)
    return request


@pytest.fixture
def request_rooms(monkeypatch) -> MagicMock:
    request = MagicMock(return_value=None)
    monkeypatch.setattr(gate, "request_rooms_vision", request)
    return request


def _rooms_asked(request: MagicMock) -> list[str]:
    return [room_id for call in request.call_args_list for room_id in call.args[1]]


@pytest.fixture
def photos(monkeypatch):
    """The real request and measurement on one room: a repository that keeps the estimate,
    a scripted vision model. `quote_turn` runs `quote`'s callback and waits for the vision."""
    def setup(room: RoomSchema, files: list[dict]) -> SimpleNamespace:
        repo = _repo(room, files)

        async def store(project_id: str, room_id: str, estimate) -> None:
            repo.require_room.return_value = repo.require_room.return_value.model_copy(update={"photo_estimate": estimate})

        repo.update_photo_estimate.side_effect = store
        measure = AsyncMock(return_value=MEASURES)
        monkeypatch.setattr(vision, "get_room_repository", lambda: repo)
        monkeypatch.setattr(vision, "download_session_media", _read)
        monkeypatch.setattr(vision, "photo_difference", AsyncMock(return_value="nota"))
        monkeypatch.setattr(photo_measurement, "measure_room_from_photo", measure)
        tasks: list[asyncio.Task[None]] = []
        monkeypatch.setattr(gate, "request_rooms_vision", lambda *args: tasks.append(vision.request_rooms_vision(*args)))

        async def quote_turn(words: str, *, before: Sequence[Event] = ()) -> None:
            # As the orchestrator does: the index is read from Firestore at every turn.
            state = _state(measured_at=vision.measured_at(repo.require_room.return_value))
            context = _context(words, before=before, state=state)
            assert await gate.measure_rooms_for_quote(context) is None
            await asyncio.gather(*tasks)

        return SimpleNamespace(repo=repo, measure=measure, quote_turn=quote_turn)
    return setup


# ── A room tool: measure now, or wait ───────────────────────────────────────

def test_a_photo_without_a_wish_waits(request_vision):
    context = _context("ecco il bagno")
    gate.measure_or_wait(context, PROJECT, ROOM)
    request_vision.assert_not_called()


@pytest.mark.parametrize(("before", "words", "agent"), [
    ([], "ecco il bagno, mi serve un preventivo", ROUTER),
    (QUOTE_WISH, "ecco il bagno", ROUTER),
    ([], "ecco il bagno", "quote"),
])
def test_a_photo_with_the_quote_asked_is_measured(request_vision, before, words, agent):
    context = _context(words, before=before, agent=agent)
    gate.measure_or_wait(context, PROJECT, ROOM)
    request_vision.assert_called_once()
    assert request_vision.call_args.args[:2] == (PROJECT, ROOM)
    assert words in request_vision.call_args.args[2]


@pytest.mark.parametrize("words", ["fammi un render", "vorrei solo un'analisi"])
def test_a_rendering_is_never_measured(request_vision, words):
    context = _context(words)
    gate.measure_or_wait(context, PROJECT, ROOM)
    request_vision.assert_not_called()


# ── `quote` starts: every room of the project ───────────────────────────────

async def test_a_rendering_then_a_quote_measures_when_the_quote_starts(photos):
    """The room holds the client's photo and its render: one measure, of the photo."""
    room = photos(_room(), [_file("g1", "render"), _file("f1")])
    await room.quote_turn("ora fammi il preventivo", before=RENDER_WISH)
    room.measure.assert_awaited_once_with(_bytes(f"projects/{PROJECT}/f1.jpg"), "image/jpeg")


async def test_a_measured_room_costs_no_model_call_at_the_next_quote_turn(photos):
    room = photos(_room(), [_file("f1")])
    await room.quote_turn("vorrei un preventivo")
    room.repo.require_room.reset_mock()
    await room.quote_turn("sono 18 mq", before=QUOTE_WISH)
    room.measure.assert_awaited_once()
    room.repo.require_room.assert_not_awaited()


async def test_a_photo_sent_on_a_render_turn_is_measured_at_the_next_quote(photos):
    """Sent with the room's chip while `design` had the turn: no room tool and no callback ran."""
    room = photos(_room(), [_file("f1")])
    await room.quote_turn("vorrei un preventivo")
    newer = {**_file("f2"), "roomId": ROOM, "uploadedAt": utc_now() + timedelta(seconds=1)}
    room.repo.files_for_room.return_value = [newer, _file("f1")]
    room.repo.photos_uploaded_after.return_value = [newer]
    await room.quote_turn("riprendiamo il preventivo", before=QUOTE_WISH)
    assert room.measure.await_count == 2


async def test_windows_named_later_measure_the_room(photos):
    """The client's floor and walls need no photo; windows without a size do."""
    spec = RoomInterventionSpec(library_version="1", generated_at=utc_now(), measures=[
        StoredMeasure(name="mq", value=18, source="confirmed"),
        StoredMeasure(name="mq_pareti", value=42, source="confirmed"),
    ])
    room = photos(_room().model_copy(update={"intervention_spec": spec}), [_file("f1")])
    await room.quote_turn("vorrei un preventivo, sono 18 mq")
    room.measure.assert_not_awaited()
    await room.quote_turn("cambio anche le finestre", before=QUOTE_WISH)
    room.measure.assert_awaited_once()


async def test_a_quote_for_the_whole_home_measures_every_room(request_rooms):
    context = _context(
        "preventivo per tutto l'appartamento", before=RENDER_WISH, state=_state(ROOM, BATH, KITCHEN, DEFAULT_ROOM_ID),
    )
    await gate.measure_rooms_for_quote(context)
    assert _rooms_asked(request_rooms) == [ROOM, BATH, KITCHEN]


async def test_a_quote_after_a_restart_still_measures(request_rooms):
    """A new session: only the room index, rebuilt from Firestore."""
    await gate.measure_rooms_for_quote(_context("riprendiamo il preventivo", state=_state(ROOM, BATH)))
    assert _rooms_asked(request_rooms) == [ROOM, BATH]


async def test_the_callback_passes_when_each_room_was_measured(request_rooms):
    """Read with the turn: the rooms are not read again to know it."""
    at = utc_now()
    await gate.measure_rooms_for_quote(_context("vorrei un preventivo", state=_state(ROOM, measured_at=at)))
    await gate.measure_rooms_for_quote(_context("vorrei un preventivo", state=_state(BATH)))
    assert [call.args[1] for call in request_rooms.call_args_list] == [{ROOM: at}, {BATH: None}]


async def test_a_photo_filed_after_the_quote_started_is_measured(request_vision):
    gate.measure_or_wait(_context("e questa", before=QUOTE_WISH), PROJECT, ROOM)
    assert [call.args[1] for call in request_vision.call_args_list] == [ROOM]


async def test_the_callback_leaves_no_event_before_the_model(request_rooms):
    """An event before the model's answer would count as a turn begun, and a video the
    model refuses would then not be retried without it (adk_orchestrator): ADK's runner."""
    quote = LlmAgent(
        name="quote", model=_ScriptedLlm(script=[_say("Quanti metri quadri?")], requests=[]),
        before_agent_callback=quote_agent.before_agent_callback,
    )
    service = InMemorySessionService()
    session = await service.create_session(app_name="t", user_id="u", session_id=PROJECT, state=_state())
    runner = Runner(app_name="t", agent=quote, session_service=service)
    events = [e async for e in runner.run_async(user_id="u", session_id=session.id, new_message=user_message("preventivo"))]
    assert _rooms_asked(request_rooms) == [ROOM]
    assert [e for e in events if e.content is None] == []


async def test_a_guest_has_no_room_to_measure(request_rooms):
    await gate.measure_rooms_for_quote(_context("vorrei un preventivo", state=_state(guest=True)))
    request_rooms.assert_not_called()


async def test_outside_a_chat_turn_nothing_is_asked(request_rooms):
    """No session facts: an eval without the orchestrator."""
    await gate.measure_rooms_for_quote(_context("vorrei un preventivo", state={}))
    request_rooms.assert_not_called()


async def test_an_unreadable_session_waits(request_vision, request_rooms):
    tool_context, callback_context = _context("vorrei un preventivo"), _context("vorrei un preventivo")
    tool_context.session.events = callback_context.session.events = None
    gate.measure_or_wait(tool_context, PROJECT, ROOM)
    assert await gate.measure_rooms_for_quote(callback_context) is None
    request_vision.assert_not_called()
    request_rooms.assert_not_called()


# ── Wiring, logs ────────────────────────────────────────────────────────────

def test_only_quote_asks_at_its_start():
    assert quote_agent.before_agent_callback is gate.measure_rooms_for_quote
    assert [a.before_agent_callback for a in (syd_orchestrator, triage_agent, design_agent)] == [None] * 3
    assert gate.QUOTE_AGENT == quote_agent.name


async def test_each_decision_is_logged_without_the_project(request_vision, request_rooms, caplog):
    caplog.set_level("INFO")
    gate.measure_or_wait(_context("ecco il bagno"), PROJECT, ROOM)
    gate.measure_or_wait(_context("mi serve un preventivo"), PROJECT, ROOM)
    await gate.measure_rooms_for_quote(_context("vorrei un preventivo"))
    records = [r for r in caplog.records if getattr(r, "event", None) == "room_vision_gate"]
    assert [r.outcome for r in records] == ["not_yet", "now", "quote_started"]
    assert all(PROJECT not in str(r.__dict__) for r in records)


async def test_rooms_filed_together_are_all_measured_at_the_quote(monkeypatch, request_vision, request_rooms):
    """Two assign_media_to_room in one response, each with its own state: ADK's runner."""
    def assign(file_id: str, room_id: str) -> types.Part:
        args = {"file_id": file_id, "room_id": room_id, "session_id": PROJECT}
        return types.Part(function_call=types.FunctionCall(name="assign_media_to_room", args=args))

    to_quote = types.FunctionCall(name="transfer_to_agent", args={"agent_name": "quote"})
    router = [
        types.Content(role="model", parts=[assign("f1", ROOM), assign("f2", BATH)]),
        _say("Messe nelle stanze."),
        types.Content(role="model", parts=[types.Part(function_call=to_quote)]),
    ]
    quote = LlmAgent(
        name="quote", model=_ScriptedLlm(script=[_say("Quanti metri quadri?")], requests=[]),
        before_agent_callback=quote_agent.before_agent_callback, disallow_transfer_to_peers=True,
    )
    root = LlmAgent(
        name=ROUTER, model=_ScriptedLlm(script=router, requests=[]),
        tools=[tools.assign_media_to_room_adk], sub_agents=[quote],
    )
    monkeypatch.setattr(tools, "is_anonymous_user", AsyncMock(return_value=False))
    monkeypatch.setattr(tools.room_tools, "assign_media", AsyncMock(return_value={"status": "success"}))
    service = InMemorySessionService()
    session = await service.create_session(app_name="t", user_id="u", session_id=PROJECT, state=_state(ROOM, BATH))
    for event in RENDER_WISH:
        await service.append_event(session, event.model_copy(deep=True))
    runner = Runner(app_name="t", agent=root, session_service=service)

    async def turn(words: str) -> None:
        async for _ in runner.run_async(user_id="u", session_id=PROJECT, new_message=user_message(words)):
            pass

    await turn("ecco due foto nuove")
    request_vision.assert_not_called()
    request_rooms.assert_not_called()
    await turn("fammi il preventivo")
    assert _rooms_asked(request_rooms) == [ROOM, BATH]
