"""One quote for the whole home (Phase 138, PR-3): every room analysed on its own
media and messages, in parallel, then merged into sections ("Generale" last)."""
import asyncio
import json
import re
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.api_core.exceptions import GoogleAPICallError, NotFound
from pydantic import ValidationError
from src.core.money import line_total, sum_amounts
from src.repositories.spec_store import CHAT_SPEC_KEY
from src.schemas.intervention_spec import RoomInterventionSpec, StoredElementChoice, StoredMeasure, StoredPackage
from src.schemas.quote import ManualWorkItem, QuoteItem
from src.schemas.room import DEFAULT_ROOM_ID, RoomBrief, RoomSchema
from src.services import prezzario_fallback
from src.services.assembly_library import load_library
from src.services.insight_engine import (
    ElementChoice,
    InsightAnalysis,
    InsightEngineError,
    PackageChoice,
    SKUItemSuggestion,
    SpecMeasure,
    UnmappedWorkEstimate,
)
from src.services.intervention_expansion import MEASURE_QUESTIONS, ExpandedLine, Expansion
from src.services.pricing_service import PricingService
from src.services.quote_carry_over import CurrentQuote
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult
from src.services.quote_room_scope import MessageScope, RoomScopeKind, RoomScopeUnavailable
from src.services.quote_step import SEND_BUTTON
from src.tools import quote_tools
from src.tools.quote_tools import (
    _CARD_DRAFT_NOTE,
    _CARD_MEASURES_NOTE,
    _ROOM_ANALYSIS_CONCURRENCY,
    MEASURES_TO_REPORT,
    WHICH_ROOM_QUESTION,
    suggest_quote_items_wrapper,
)
from src.utils.datetime_utils import utc_now

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")

PID = "proj1"


def _room(room_id: str, label: str, room_type: str, reference_photo_id: str | None = None) -> RoomSchema:
    now = utc_now()
    return RoomSchema(
        room_id=room_id, label=label, room_type=room_type, created_at=now, updated_at=now,
        reference_photo_id=reference_photo_id,
    )


def _file(file_id: str, room_id: str | None, file_type: str = "image", **metadata: Any) -> dict[str, Any]:
    return {
        "id": file_id, "type": file_type, "roomId": room_id, "url": f"https://signed.example/{file_id}?token=x",
        "metadata": {"storage_path": f"projects/{PID}/uploads/{file_id}.jpg", **metadata},
    }


def _path(file_id: str) -> str:
    return f"projects/{PID}/uploads/{file_id}.jpg"


def _s(sku: str, qty: float) -> SKUItemSuggestion:
    return SKUItemSuggestion(sku=sku, qty=qty, ai_reasoning=f"serve {sku}", phase="Lavori")


ROOMS = [_room(DEFAULT_ROOM_ID, "Generale", "altro"), _room("bagno1", "Bagno", "bagno", "f_bagno_old"),
         _room("cucina1", "Cucina", "cucina")]
FILES = [
    _file("f_bagno", "bagno1"), _file("f_bagno_old", "bagno1"), _file("v_bagno", "bagno1", "video"),
    _file("f_cucina", "cucina1"), _file("r_cucina", "cucina1", "render", source_file_id="f_cucina"),
    _file("f_vecchia", DEFAULT_ROOM_ID),
]
HISTORY = [
    {"role": "user", "content": "Ristrutturo casa: bagno e cucina."},
    {"role": "user", "content": "Nel bagno voglio la doccia", "room_id": "bagno1"},
    {"role": "user", "content": "In cucina un top in quarzo", "room_id": "cucina1"},
]
ANALYSES = {
    "Bagno": InsightAnalysis(
        summary="Bagno nuovo con doccia", completeness_score=0.9,
        suggestions=[_s("BAG-SAN-001", 1), _s("IMP-EL-002", 1), _s("SMAL-001", 0.4), _s("SC-002", 1)],
    ),
    "Cucina": InsightAnalysis(
        summary="Cucina con top in quarzo", completeness_score=0.9,
        suggestions=[_s("CUC-TOP-002", 3), _s("IMP-EL-002", 1), _s("SMAL-001", 0.5), _s("SC-002", 1)],
    ),
    # The rest of the home: nothing outside the two rooms in this chat.
    "Generale": InsightAnalysis(summary="Nient'altro", completeness_score=0.9, suggestions=[]),
}
GENERAL_MARKER = "Sezione da quotare: Generale"
GENERAL_CONTEXT_HEADER = "## Contesto generale del progetto"


def _unit_label(context: str) -> str:
    if GENERAL_MARKER in context:
        return "Generale"
    found = re.search(r"Stanza da quotare: (.+?) \(", context)
    return found.group(1) if found else "Cucina"


def _files_for_room(files: list[dict[str, Any]]):
    async def files_for_room(project_id, room_id, **_):
        assert project_id == PID
        return [f for f in files if f["roomId"] == room_id]
    return files_for_room


def _history(history: list[dict[str, Any]]):
    async def get_context(session_id, limit=10, room_id=None):
        return [m for m in history if room_id is None or m.get("room_id") == room_id][-limit:]
    return get_context


def _engine(analyses: dict[str, InsightAnalysis]):
    async def analyze(chat_history, media_urls=None, *, session_id=None, room_type=None):
        label = _unit_label(chat_history[0]["content"])
        if label not in analyses:
            label = next(name for name in analyses if f"Stanza da quotare: {name}" in chat_history[0]["content"])
        return analyses[label]
    return AsyncMock(side_effect=analyze)


@contextmanager
def _project(
    rooms=ROOMS, files=FILES, history=HISTORY, analyses=None, engine=None, specs=None, specs_at_save=None,
    specs_at_draft=None,
):
    """`specs`: what the tool reads before the analysis; `specs_at_save`: what is
    stored when it writes (a card confirmation made meanwhile), `specs` if None;
    `specs_at_draft`: what it reads again before the draft (a confirmation made after
    its write), else what is stored with what it wrote."""
    repo = MagicMock()
    repo.list_rooms = AsyncMock(return_value=rooms)
    repo.list_files = AsyncMock(return_value=files)
    repo.files_for_room = AsyncMock(side_effect=_files_for_room(files))
    store = MagicMock()
    store.written = {}
    current = specs if specs_at_save is None else specs_at_save
    first_read = iter([specs or {}])

    def load_all(project_id):
        assert project_id == PID
        later = specs_at_draft if specs_at_draft is not None else {**(current or {}), **store.written}
        return next(first_read, later)

    store.load_all = AsyncMock(side_effect=load_all)

    async def update(project_id, section_key, change):
        assert project_id == PID
        store.written[section_key] = change((current or {}).get(section_key))
        return store.written[section_key]

    store.update = AsyncMock(side_effect=update)
    saved = AsyncMock(return_value=DraftSaveResult(DraftSaveOutcome.CREATED, "draft", "PRV-2026-0042", 1))
    analyze = engine or _engine(analyses or ANALYSES)
    with patch.object(quote_tools, "get_room_repository", return_value=repo), \
         patch.object(quote_tools, "get_spec_store", return_value=store), \
       patch.object(quote_tools, "ConversationRepository") as conversations, \
         patch.object(quote_tools, "get_insight_engine") as get_engine, \
         patch.object(quote_tools, "_run_measurement_vision", AsyncMock(return_value=quote_tools._Measurement("\n\n## Misure: 6 mq", None))) as measure, \
         patch.object(quote_tools, "_structural_delta", AsyncMock(return_value="\n\n## Delta")) as delta, \
         patch.object(quote_tools, "save_ai_draft", saved), \
         patch.object(quote_tools, "gather_dossier_inputs", AsyncMock(return_value=None)), \
         patch.object(quote_tools, "schedule_room_vision") as schedule, \
         patch.object(quote_tools, "get_async_firestore_client"):
        conversations.return_value.get_context = AsyncMock(side_effect=_history(history))
        get_engine.return_value.analyze_project_for_quote = analyze
        yield {"analyze": analyze, "measure": measure, "delta": delta, "saved": saved, "repo": repo, "store": store,
               "schedule": schedule}


async def _quote() -> str:
    return await suggest_quote_items_wrapper(session_id=PID, project_id=PID, user_id="u1")


def _calls_by_room(analyze: AsyncMock) -> dict[str, Any]:
    out = {}
    for call in analyze.await_args_list:
        context = call.args[0][0]["content"]
        out[_unit_label(context)] = (context, call.args[1])
    return out


async def test_each_room_is_analysed_on_its_own_messages_and_media():
    with _project() as mocks:
        reply = await _quote()

    calls = _calls_by_room(mocks["analyze"])
    assert set(calls) == {"Bagno", "Cucina"}
    bagno_context, bagno_media = calls["Bagno"]
    cucina_context, cucina_media = calls["Cucina"]
    assert "Nel bagno voglio la doccia" in bagno_context and "top in quarzo" not in bagno_context
    assert "top in quarzo" in cucina_context and "doccia" not in cucina_context
    # The project-wide talk is background for every room; the other rooms are named as off-limits.
    assert "Ristrutturo casa" in bagno_context and "Ristrutturo casa" in cucina_context
    assert "altre stanze (Cucina)" in bagno_context
    # Only the room's own photos and videos, by Storage path (signed URLs expire), never a render.
    assert sorted(bagno_media) == sorted([_path("f_bagno"), _path("f_bagno_old"), _path("v_bagno")])
    assert cucina_media == [_path("f_cucina")]
    assert "PRV-2026-0042" in reply and "**Bagno** — Bagno nuovo con doccia" in reply


async def test_measures_start_from_the_room_reference_photo_and_the_delta_uses_the_room_render():
    with _project() as mocks:
        await _quote()

    measured = sorted(call.args[0] for call in mocks["measure"].await_args_list)
    # Only a room's own photos may lend each other their measures.
    assert all(call.kwargs["same_room"] for call in mocks["measure"].await_args_list)
    assert [_path("f_bagno_old"), _path("f_bagno")] in measured  # reference photo first
    assert [_path("f_cucina")] in measured
    # Only the kitchen has a render: compared with the photo it was made from.
    assert [call.args[:2] for call in mocks["delta"].await_args_list] == [
        (_path("f_cucina"), f"projects/{PID}/uploads/r_cucina.jpg"),
    ]


async def test_the_saved_quote_has_a_section_per_room_and_project_wide_lines_in_generale():
    with _project() as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    by_room: dict[str | None, list[str]] = {}
    for item in quote.items:
        by_room.setdefault(item.room_id, []).append(item.sku)
    assert by_room == {
        "bagno1": ["BAG-SAN-001"],
        "cucina1": ["CUC-TOP-002"],
        DEFAULT_ROOM_ID: ["IMP-EL-002", "SMAL-001", "SC-002"],
    }
    general = {i.sku: i.qty for i in quote.items if i.room_id == DEFAULT_ROOM_ID}
    assert general == {"IMP-EL-002": 1.0, "SMAL-001": 1.0, "SC-002": 1.0}  # 0.4 + 0.5 container → 1
    assert [(s.room_id, s.room_label) for s in quote.rooms] == [
        ("bagno1", "Bagno"), ("cucina1", "Cucina"), (DEFAULT_ROOM_ID, "Generale"),
    ]
    assert sum_amounts(s.room_subtotal for s in quote.rooms) == quote.financials.subtotal
    request = mocks["saved"].await_args.args[3]
    assert request.summary == "Bagno: Bagno nuovo con doccia\nCucina: Cucina con top in quarzo"


async def test_rooms_run_in_parallel_within_the_limit():
    rooms = [_room(f"r{n}", f"Stanza {n}", "camera") for n in range(6)]
    files = [_file(f"f{n}", f"r{n}") for n in range(6)]
    running = peak = 0

    async def analyze(chat_history, media_urls=None, *, session_id=None, room_type=None):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return InsightAnalysis(summary="Pittura", completeness_score=0.9, suggestions=[_s("PIT-001", 10)])

    history = [{"role": "user", "content": f"pittura {n}", "room_id": f"r{n}"} for n in range(6)]
    with _project(rooms=rooms, files=files, history=history, engine=AsyncMock(side_effect=analyze)) as mocks:
        await _quote()

    assert mocks["analyze"].await_count == 6
    assert 1 < peak <= _ROOM_ANALYSIS_CONCURRENCY


async def test_a_room_short_of_data_asks_its_questions_instead_of_a_partial_quote():
    analyses = {
        **ANALYSES,
        "Cucina": InsightAnalysis(summary="Cucina", completeness_score=0.4, missing_info=["Quanti metri di top?"],
                                  suggestions=[_s("CUC-TOP-002", 1)]),
    }
    with _project(analyses=analyses) as mocks:
        reply = await _quote()

    assert "**Cucina**: Quanti metri di top?" in reply
    mocks["saved"].assert_not_awaited()


async def test_an_engine_failure_in_one_room_fails_the_quote():
    async def analyze(chat_history, media_urls=None, *, session_id=None, room_type=None):
        if "Stanza da quotare: Cucina" in chat_history[0]["content"]:
            raise InsightEngineError("boom")
        return ANALYSES["Bagno"]

    with _project(engine=AsyncMock(side_effect=analyze)) as mocks:
        reply = await _quote()

    assert reply == quote_tools.ANALYSIS_FAILED_REPLY
    mocks["saved"].assert_not_awaited()


async def test_a_room_with_nothing_to_quote_gets_no_section():
    analyses = {**ANALYSES, "Cucina": InsightAnalysis(summary="Solo foto", completeness_score=0.9, suggestions=[])}
    with _project(analyses=analyses) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert [s.room_id for s in quote.rooms] == ["bagno1", DEFAULT_ROOM_ID]


async def test_without_named_rooms_the_whole_chat_is_one_quote_without_sections():
    files = [_file("f_vecchia", DEFAULT_ROOM_ID)]
    history = [{"role": "user", "content": "Rifaccio il bagno", "attachments": {"images": [_path("f_vecchia")]}}]
    analysis = InsightAnalysis(summary="Bagno", completeness_score=0.9, suggestions=[_s("BAG-SAN-001", 1)])
    with _project(rooms=ROOMS[:1], files=files, history=history, engine=AsyncMock(return_value=analysis)) as mocks:
        await _quote()

    assert mocks["analyze"].await_count == 1
    assert mocks["analyze"].await_args.args[1] == [_path("f_vecchia")]
    quote = mocks["saved"].await_args.args[2]
    assert quote.rooms == [] and [i.room_id for i in quote.items] == [None]
    assert quote.financials.subtotal == Decimal("550.00")


async def test_a_room_whose_lines_were_all_discarded_stops_the_quote():
    analyses = {
        **ANALYSES,
        "Cucina": InsightAnalysis(summary="Cucina", completeness_score=0.9,
                                  packages=[PackageChoice(assembly_id="ASM-NON-ESISTE")]),
    }
    with _project(analyses=analyses) as mocks:
        reply = await _quote()

    assert "Per Cucina non riesco a preparare le voci" in reply
    assert "consulente" not in reply  # nobody would call: nothing reaches the team
    mocks["saved"].assert_not_awaited()


async def test_a_work_outside_the_price_book_is_quoted_by_hand():
    """An SKU the price book lacks: the technician quotes the work by hand, the quote is saved."""
    off_book = _s("NON-ESISTE-1", 1).model_copy(update={"ai_reasoning": "Nicchia in cartongesso sopra il lavello"})
    analyses = {**ANALYSES, "Cucina": InsightAnalysis(summary="Cucina", completeness_score=0.9, suggestions=[off_book])}
    with _project(analyses=analyses) as mocks:
        reply = await _quote()

    request = mocks["saved"].await_args.args[3]
    assert [(m.work, m.room_id, m.origin) for m in request.manual_work] == [
        ("Nicchia in cartongesso sopra il lavello (da valutare)", "cucina1", "client_request"),
    ]
    assert "Nicchia in cartongesso" in reply  # the client is told the technician quotes it


def test_an_off_book_suggestion_without_reasoning_still_names_a_work():
    blank = _s("NON-ESISTE-1", 1).model_copy(update={"ai_reasoning": "  "})
    assert quote_tools._off_book_work(blank) == f"{blank.phase} fuori listino (da valutare)"


async def test_a_firestore_error_in_one_room_fails_the_quote_without_saving():
    with _project() as mocks, \
         patch.object(quote_tools, "get_room_repository") as get_repo:
        repo = MagicMock()
        repo.list_rooms = AsyncMock(return_value=ROOMS)
        repo.list_files = AsyncMock(return_value=FILES)
        repo.files_for_room = AsyncMock(side_effect=GoogleAPICallError("index missing"))
        get_repo.return_value = repo
        reply = await _quote()

    assert reply == quote_tools.ANALYSIS_FAILED_REPLY
    mocks["analyze"].assert_not_awaited()
    mocks["saved"].assert_not_awaited()


async def test_a_chat_from_before_rooms_stays_one_quote_even_with_a_filed_photo():
    """No message tagged with a room: the talk is the whole project, not background."""
    history = [{"role": "user", "content": "Rifaccio bagno e cucina"}]
    analysis = InsightAnalysis(summary="Casa", completeness_score=0.9, suggestions=[_s("PIT-001", 10)])
    with _project(history=history, engine=AsyncMock(return_value=analysis)) as mocks:
        await _quote()

    assert mocks["analyze"].await_count == 1
    assert "Stanza da quotare" not in mocks["analyze"].await_args.args[0][0]["content"]
    assert mocks["saved"].await_args.args[2].rooms == []


async def test_a_room_created_in_the_turn_of_the_quote_gets_its_section():
    """Card-recap PR B: the first message ("rifaccio il bagno") is not saved yet and
    select_room has just created the room: the turn's message, tagged with it, makes
    the quote go room by room instead of one unit without sections."""
    turn = {"id": "m1", "role": "user", "content": "Rifaccio il bagno, 6 mq, con la doccia", "room_id": "bagno1"}
    with _project(rooms=[ROOMS[1]], files=[], history=[], analyses={"Bagno": ANALYSES["Bagno"]}) as mocks:
        await suggest_quote_items_wrapper(session_id=PID, project_id=PID, user_id="u1", turn_message=turn)

    calls = _calls_by_room(mocks["analyze"])
    assert set(calls) == {"Bagno"}
    # Not in Firestore yet: the room reads the turn's words from the history it was given.
    assert "6 mq, con la doccia" in calls["Bagno"][0]
    assert mocks["saved"].await_args.args[2].rooms[0].room_label == "Bagno"


async def test_a_chip_turn_reaches_its_room_before_it_is_saved():
    """The same gap for a message typed in the room's chip: "niente vasca" must reach the bathroom."""
    turn = {"id": "m9", "role": "user", "content": "Niente vasca, solo doccia", "room_id": "bagno1"}
    with _project(analyses=ANALYSES) as mocks:
        await suggest_quote_items_wrapper(session_id=PID, project_id=PID, user_id="u1", turn_message=turn)

    calls = _calls_by_room(mocks["analyze"])
    assert "Niente vasca" in calls["Bagno"][0] and "Niente vasca" not in calls["Cucina"][0]


# ── Works always go to rooms; "Generale" keeps only site costs (30 Nov 2026) ──

CORRIDOR = "Rifate anche il corridoio: parquet, circa 8 mq."
BOTH = "Per entrambe le stanze serve lo smaltimento delle macerie."
WHOLE = "Tinteggiamo tutta la casa."
UNCLEAR_WORK = "Rifacciamo il pavimento."
CORRIDOR_ROOM = _room("corr1", "Corridoio", "corridoio")
CORRIDOR_ANALYSES = {**ANALYSES, "Corridoio": InsightAnalysis(
    summary="Corridoio in parquet", completeness_score=0.9, suggestions=[_s("PAV-002", 8)],
)}


@contextmanager
def _scoped(scopes: dict[str, MessageScope]):
    """The room-scope check answering by message text (INFO for any other message)."""
    async def classify(messages, rooms, **_):
        return [scopes.get(m, MessageScope(RoomScopeKind.INFO)) for m in messages]

    with patch.object(quote_tools, "classify_room_scope", AsyncMock(side_effect=classify)) as check:
        yield check


def _own_talk(context: str) -> str:
    """A room's own conversation, without the project-wide background."""
    return context.split(GENERAL_CONTEXT_HEADER)[0]


async def test_generale_is_never_analysed_the_rooms_quote_the_works():
    with _project(history=[*HISTORY, {"role": "user", "content": CORRIDOR}]) as mocks, _scoped({}):
        await _quote()

    calls = _calls_by_room(mocks["analyze"])
    assert set(calls) == {"Bagno", "Cucina"}
    assert "sezione Generale" not in _own_talk(calls["Bagno"][0])  # no room is told Generale quotes works


async def test_a_new_place_becomes_a_room_with_its_works():
    created = ({"status": "success", "room_id": "corr1", "label": "Corridoio", "room_type": "corridoio",
                "created": True}, [*ROOMS, CORRIDOR_ROOM])
    history = [*HISTORY, {"role": "user", "content": CORRIDOR}]
    with _project(history=history, analyses=CORRIDOR_ANALYSES) as mocks, \
         _scoped({CORRIDOR: MessageScope(RoomScopeKind.ROOMS, (), ("Corridoio",))}), \
         patch.object(quote_tools, "select_room", AsyncMock(return_value=created)) as select:
        await _quote()

    select.assert_awaited_once_with(PID, "Corridoio", "corridoio")
    context, _ = _calls_by_room(mocks["analyze"])["Corridoio"]
    assert CORRIDOR in _own_talk(context)
    quote = mocks["saved"].await_args.args[2]
    assert {i.room_id for i in quote.items if i.sku == "PAV-002"} == {"corr1"}


async def test_a_message_for_both_rooms_is_each_room_s_talk():
    history = [*HISTORY, {"role": "user", "content": BOTH}]
    with _project(history=history) as mocks, \
         _scoped({BOTH: MessageScope(RoomScopeKind.ROOMS, ("Bagno", "Cucina"))}):
        await _quote()

    calls = _calls_by_room(mocks["analyze"])
    assert BOTH in _own_talk(calls["Bagno"][0]) and BOTH in _own_talk(calls["Cucina"][0])


async def test_a_whole_home_work_asks_once_which_other_rooms():
    history = [*HISTORY, {"role": "user", "content": WHOLE}]
    with _project(history=history) as mocks, _scoped({WHOLE: MessageScope(RoomScopeKind.ALL)}):
        reply = await _quote()

    assert reply == ("Hai chiesto un lavoro su tutta la casa: oltre a **Bagno** e **Cucina**, quali altre "
                     "stanze coinvolge? Dimmi i nomi e le aggiungo al preventivo.")
    mocks["analyze"].assert_not_awaited()
    mocks["saved"].assert_not_awaited()

    asked = [*history, {"role": "assistant", "content": reply}, {"role": "user", "content": "Solo quelle due."}]
    with _project(history=asked) as mocks, _scoped({WHOLE: MessageScope(RoomScopeKind.ALL)}):
        await _quote()

    calls = _calls_by_room(mocks["analyze"])
    assert WHOLE in _own_talk(calls["Bagno"][0]) and WHOLE in _own_talk(calls["Cucina"][0])


async def test_an_unclear_work_asks_which_room_and_analyses_nothing():
    history = [*HISTORY, {"role": "user", "content": UNCLEAR_WORK}]
    with _project(history=history) as mocks, _scoped({UNCLEAR_WORK: MessageScope(RoomScopeKind.UNCLEAR)}):
        reply = await _quote()

    assert reply == ("In quale stanza va questo lavoro: «Rifacciamo il pavimento.»? Dimmi la stanza (o le "
                     "stanze) e preparo il preventivo.")
    mocks["analyze"].assert_not_awaited()
    mocks["saved"].assert_not_awaited()


# 24 Dec 2026: "Voglio ridipingere" with a photo of each bedroom, the works named later from the
# living room's chip, then "non so le misure": SYD asked which room the first message was about.
VAGUE = "Voglio ridipingere"
BEDROOMS = [_room(DEFAULT_ROOM_ID, "Generale", "altro"), _room("camera1", "Camera da letto", "camera"),
            _room("camera2", "Camera ospiti", "camera"), _room("sogg1", "Soggiorno", "soggiorno")]
BEDROOM_FILES = [_file("f_camera1", "camera1"), _file("f_camera2", "camera2")]
BEDROOM_ANALYSES = {
    "Camera da letto": InsightAnalysis(summary="Camera", completeness_score=0.9, suggestions=[_s("PIT-001", 40)]),
    "Camera ospiti": InsightAnalysis(summary="Ospiti", completeness_score=0.9, suggestions=[_s("PIT-001", 30)]),
    "Soggiorno": InsightAnalysis(summary="Nulla", completeness_score=0.9, suggestions=[]),
}


def _repaint(*photos: str) -> list[dict[str, Any]]:
    return [
        {"role": "user", "content": VAGUE, "attachments": {"images": [_path(p) for p in photos], "videos": []}},
        {"role": "assistant", "content": "È giusto? Da quale stanza partiamo?"},
        {"role": "user", "content": "Partiamo da camera da letto", "room_id": "camera1"},
        {"role": "assistant", "content": "Cosa vuoi conservare?"},
        {"role": "user", "content": "Aggiungi al preventivo la tinteggiatura delle due camere", "room_id": "sogg1"},
        {"role": "assistant", "content": "Quali sono le misure?"},
        {"role": "user", "content": "non so le misure", "room_id": "sogg1"},
    ]


def _bedrooms(files: list[dict[str, Any]], *photos: str, rooms: list[RoomSchema] = BEDROOMS):
    return _project(rooms=rooms, files=files, history=_repaint(*photos), analyses=BEDROOM_ANALYSES)


async def test_a_vague_work_goes_to_the_rooms_of_its_photos_without_a_question():
    with _bedrooms(BEDROOM_FILES, "f_camera1", "f_camera2") as mocks, \
         _scoped({VAGUE: MessageScope(RoomScopeKind.UNCLEAR)}) as check:
        reply = await _quote()

    assert "In quale stanza" not in reply
    calls = _calls_by_room(mocks["analyze"])
    assert VAGUE in _own_talk(calls["Camera da letto"][0]) and VAGUE in _own_talk(calls["Camera ospiti"][0])
    assert "Soggiorno" not in calls or VAGUE not in _own_talk(calls["Soggiorno"][0])
    assert check.await_args.kwargs["photo_rooms"] == [["Camera da letto", "Camera ospiti"]]


async def test_what_the_check_understands_wins_over_the_photos():
    """The client said it is one room only: the photo of the other does not add it."""
    with _bedrooms(BEDROOM_FILES, "f_camera1", "f_camera2") as mocks, \
         _scoped({VAGUE: MessageScope(RoomScopeKind.ROOMS, ("Camera da letto",))}):
        await _quote()

    calls = _calls_by_room(mocks["analyze"])
    assert VAGUE in _own_talk(calls["Camera da letto"][0]) and VAGUE not in _own_talk(calls["Camera ospiti"][0])


async def test_the_photo_s_own_room_gets_the_work_when_two_share_a_name():
    twin = _room("camera_bis", "Camera da letto", "camera")
    analyses = {"Camera da letto": BEDROOM_ANALYSES["Camera da letto"], "Soggiorno": BEDROOM_ANALYSES["Soggiorno"]}
    history = [m for m in _repaint("f_camera1") if m.get("room_id") != "camera1"]
    files = [_file("f_camera1", "camera1"), _file("f_bis", "camera_bis")]
    with _project(rooms=[*BEDROOMS[:2], twin, BEDROOMS[3]], files=files, history=history, analyses=analyses) as mocks, \
         _scoped({VAGUE: MessageScope(RoomScopeKind.UNCLEAR)}):
        await _quote()

    bedrooms = [c.args[0][0]["content"] for c in mocks["analyze"].await_args_list if "Stanza da quotare: Camera" in c.args[0][0]["content"]]
    media = [c.args[1] for c in mocks["analyze"].await_args_list if "Stanza da quotare: Camera" in c.args[0][0]["content"]]
    told = [any("f_camera1" in ref for ref in refs) for talk, refs in zip(bedrooms, media, strict=True) if VAGUE in _own_talk(talk)]
    assert told == [True]


@pytest.mark.parametrize("photos, asked", [(["f_camera2"], False), (["f_camera2", "f_new"], True), ([], True)])
async def test_the_photos_of_this_turn_tell_the_room_too(photos: list[str], asked: bool):
    """The turn's message is not in Firestore yet: its photos come with it."""
    turn = {"id": "m9", "role": "user", "content": VAGUE, "photos": [_path(p) for p in photos]}
    history = [{"role": "user", "content": "Pareti bianche", "room_id": "camera1"}]
    files = [*BEDROOM_FILES, _file("f_new", None)]
    with _project(rooms=BEDROOMS, files=files, history=history, analyses=BEDROOM_ANALYSES) as mocks, \
         _scoped({VAGUE: MessageScope(RoomScopeKind.UNCLEAR)}):
        reply = await suggest_quote_items_wrapper(session_id=PID, project_id=PID, user_id="u1", turn_message=turn)

    assert (WHICH_ROOM_QUESTION in reply) is asked
    if not asked:
        calls = _calls_by_room(mocks["analyze"])
        assert VAGUE in _own_talk(calls["Camera ospiti"][0]) and VAGUE not in _own_talk(calls["Camera da letto"][0])


async def test_the_room_check_reads_what_the_client_wrote_after_each_message():
    with _bedrooms(BEDROOM_FILES), _scoped({VAGUE: MessageScope(RoomScopeKind.INFO)}) as scope:
        await _quote()

    at = scope.await_args.args[0].index(VAGUE)
    later = scope.await_args.kwargs["later"][at]
    assert later[0] == "[Camera da letto] Partiamo da camera da letto" and len(later) == 3
    assert not any(VAGUE in line for line in later)


async def test_a_vague_work_stays_with_its_rooms_in_the_next_call():
    """The first call only asked for details: the work must not fall back to the background."""
    history = [
        *_repaint("f_camera1", "f_camera2"),
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "suggest_quote_items"}]},
        {"role": "tool", "tool_call_id": "c1", "content": "**Camera ospiti**: quale colore?"},
        {"role": "user", "content": "beige", "room_id": "camera2"},
    ]
    with _project(rooms=BEDROOMS, files=BEDROOM_FILES, history=history, analyses=BEDROOM_ANALYSES) as mocks, \
         _scoped({VAGUE: MessageScope(RoomScopeKind.UNCLEAR)}):
        await _quote()

    assert VAGUE in _own_talk(_calls_by_room(mocks["analyze"])["Camera ospiti"][0])


@pytest.mark.parametrize("room_id", [None, DEFAULT_ROOM_ID, "sogg_cleared"])
async def test_a_photo_in_no_usable_room_still_asks(room_id: str | None):
    """One photo without a room, in Generale or in a room the client cleared: no room is guessed."""
    cleared = _room("sogg_cleared", "Studio", "altro").model_copy(update={"cleared_at": utc_now()})
    files = [_file("f_camera1", "camera1"), _file("f_camera2", room_id)]
    with _bedrooms(files, "f_camera1", "f_camera2", rooms=[*BEDROOMS, cleared]) as mocks, \
         _scoped({VAGUE: MessageScope(RoomScopeKind.UNCLEAR)}):
        reply = await _quote()

    assert reply.startswith("In quale stanza va questo lavoro: «Voglio ridipingere»")
    mocks["analyze"].assert_not_awaited()


async def test_a_room_that_cannot_be_created_is_asked_about():
    failed = ({"status": "error", "message": "Il progetto ha già il numero massimo di stanze"}, [])
    history = [*HISTORY, {"role": "user", "content": CORRIDOR}]
    with _project(history=history) as mocks, \
         _scoped({CORRIDOR: MessageScope(RoomScopeKind.ROOMS, (), ("Corridoio",))}), \
         patch.object(quote_tools, "select_room", AsyncMock(return_value=failed)):
        reply = await _quote()

    assert reply.startswith("Non riesco ad aggiungere la stanza **Corridoio**")
    assert "numero massimo di stanze" in reply
    mocks["analyze"].assert_not_awaited()


async def test_a_failed_scope_check_asks_to_retry_and_guesses_no_room():
    history = [*HISTORY, {"role": "user", "content": UNCLEAR_WORK}]
    with _project(history=history) as mocks, \
         patch.object(quote_tools, "classify_room_scope", AsyncMock(side_effect=RoomScopeUnavailable("down"))):
        reply = await _quote()

    assert reply == quote_tools.ROOM_SCOPE_FAILED_REPLY
    mocks["analyze"].assert_not_awaited()
    mocks["saved"].assert_not_awaited()


async def test_the_room_question_is_never_asked_twice():
    """Asked "in quale stanza", the client's answer did not settle it: the work stays
    background and the quote goes on (no loop)."""
    asked = quote_tools._which_room_for_reply([UNCLEAR_WORK])
    history = [*HISTORY, {"role": "user", "content": UNCLEAR_WORK},
               {"role": "assistant", "content": asked}, {"role": "user", "content": "boh, vedi tu"}]
    with _project(history=history) as mocks, _scoped({UNCLEAR_WORK: MessageScope(RoomScopeKind.UNCLEAR),
                                                      "boh, vedi tu": MessageScope(RoomScopeKind.UNCLEAR)}):
        reply = await _quote()

    assert "In quale stanza" not in reply
    mocks["analyze"].assert_awaited()


async def test_site_works_go_to_every_room_without_a_question():
    boiler = "Sostituiamo anche la caldaia."
    history = [*HISTORY, {"role": "user", "content": boiler}]
    with _project(history=history) as mocks, _scoped({boiler: MessageScope(RoomScopeKind.SITE)}):
        reply = await _quote()

    assert "quali altre stanze" not in reply
    calls = _calls_by_room(mocks["analyze"])
    assert boiler in _own_talk(calls["Bagno"][0]) and boiler in _own_talk(calls["Cucina"][0])


async def test_a_place_of_an_old_message_is_not_created_again():
    """Rooms are created only from the messages after the last quote call."""
    history = [
        *HISTORY, {"role": "user", "content": CORRIDOR},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "suggest_quote_items"}]},
        {"role": "tool", "tool_call_id": "c1", "content": "Ho registrato la richiesta."},
        {"role": "user", "content": "Aggiungi la doccia nel bagno", "room_id": "bagno1"},
    ]
    with _project(history=history), \
         _scoped({CORRIDOR: MessageScope(RoomScopeKind.ROOMS, (), ("Corridoio",))}), \
         patch.object(quote_tools, "select_room", AsyncMock()) as select:
        await _quote()

    select.assert_not_awaited()


async def test_a_cleared_room_is_not_brought_back_by_the_whole_home():
    cleared = _room("sogg1", "Soggiorno", "soggiorno").model_copy(update={"cleared_at": utc_now()})
    asked = quote_tools._other_rooms_reply(["Bagno", "Cucina"])
    history = [*HISTORY, {"role": "user", "content": WHOLE},
               {"role": "assistant", "content": asked}, {"role": "user", "content": "Solo quelle due."}]
    with _project(rooms=[*ROOMS, cleared], history=history) as mocks, \
         _scoped({WHOLE: MessageScope(RoomScopeKind.ALL)}):
        await _quote()

    assert "Soggiorno" not in _calls_by_room(mocks["analyze"])


async def test_an_old_unclear_message_is_background_only():
    """Asked only about the messages after the last quote call."""
    history = [
        *HISTORY, {"role": "user", "content": UNCLEAR_WORK},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "suggest_quote_items"}]},
        {"role": "tool", "tool_call_id": "c1", "content": "Ho registrato la richiesta."},
        {"role": "user", "content": "Aggiungi la doccia nel bagno", "room_id": "bagno1"},
    ]
    with _project(history=history) as mocks, _scoped({UNCLEAR_WORK: MessageScope(RoomScopeKind.UNCLEAR)}):
        reply = await _quote()

    assert "In quale stanza" not in reply
    mocks["analyze"].assert_awaited()


# ── Phase 140 step 1: the code expands the model's spec ──────────────────────


def _bathroom(**fields: Any) -> InsightAnalysis:
    """A full bathroom of 6 mq, as the model compiles it (package + declared measure)."""
    spec: dict[str, Any] = {
        "summary": "Bagno da rifare, 6 mq",
        "completeness_score": 0.9,
        "packages": [PackageChoice(assembly_id="ASM-BAGNO-FULL")],
        "measures": [SpecMeasure(name="mq", value=6, source="declared")],
    }
    return InsightAnalysis(**{**spec, **fields})


def _saved_specs(store: MagicMock) -> dict[str, Any]:
    return store.written


async def test_package_choice_is_expanded_by_code():
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    bagno = {i.sku: i for i in quote.items if i.room_id == "bagno1"}
    # Perimeter of a square room of the declared 6 mq, tiles up to 2.10 m: computed by code.
    assert bagno["BAG-RIV-001"].qty == bagno["MUR-004"].qty == 20.58
    assert "ml_perimetro=9.8" in (bagno["BAG-RIV-001"].ai_reasoning or "")
    # The package's disposal is a container share (6 * 0.4 / 7 = 0.34 + 0.35 of the walls),
    # merged into "Generale" with the kitchen's 0.5: 1.19 of a container → one and a trip (no trip
    # without the package).
    assert {(i.sku, i.room_id, i.qty) for i in quote.items if i.sku.startswith("SMAL")} == {
        ("SMAL-001", DEFAULT_ROOM_ID, 1.0), ("SMAL-003", DEFAULT_ROOM_ID, 1.0),
    }


async def test_missing_measures_reply_points_to_card():
    """The card asks for the measure: the reply no longer asks it in words."""
    with _project(analyses={**ANALYSES, "Bagno": _bathroom(measures=[])}) as mocks:
        reply = await _quote()

    assert _CARD_MEASURES_NOTE in reply and "scheda" in _CARD_MEASURES_NOTE
    assert MEASURE_QUESTIONS["mq"] not in reply
    assert "**Bagno**" not in reply  # a room with nothing else to ask has no line of questions
    mocks["saved"].assert_not_awaited()


async def test_the_model_questions_stay_in_words_next_to_the_card():
    analysis = _bathroom(measures=[], completeness_score=0.5, missing_info=["Doccia o vasca?", "Che piastrelle?"])
    with _project(analyses={**ANALYSES, "Bagno": analysis}):
        reply = await _quote()

    assert "**Bagno**: Doccia o vasca? Che piastrelle?" in reply
    assert reply.endswith(_CARD_MEASURES_NOTE)
    assert MEASURE_QUESTIONS["mq"] not in reply


async def test_the_card_note_comes_once_for_all_the_rooms_that_need_it():
    analyses = {**ANALYSES, "Bagno": _bathroom(measures=[]), "Cucina": _bathroom(measures=[])}
    with _project(analyses=analyses):
        reply = await _quote()

    assert reply.count(_CARD_MEASURES_NOTE) == 1


async def test_a_measure_the_card_cannot_show_is_asked_in_words(caplog):
    """The spec could not be stored: no card for the room, so the question stays."""
    with _project(analyses={**ANALYSES, "Bagno": _bathroom(measures=[])}) as mocks:
        mocks["store"].update.side_effect = NotFound("room deleted")
        reply = await _quote()

    assert f"**Bagno**: {MEASURE_QUESTIONS['mq']}" in reply
    assert _CARD_MEASURES_NOTE not in reply


async def test_conflicting_values_ask_the_room_in_words_and_point_to_the_card():
    files = [_file("f_vecchia", DEFAULT_ROOM_ID)]
    history = [{"role": "user", "content": "Bagno da 6 mq e uno da 9"}]
    analysis = _bathroom(measures=[SpecMeasure(name="mq", value=6, source="declared"),
                                   SpecMeasure(name="mq", value=9, source="declared")])
    with _project(rooms=ROOMS[:1], files=files, history=history, engine=AsyncMock(return_value=analysis)):
        reply = await _quote()

    assert "a quale stanza" in reply and "6 e 9" in reply
    assert _CARD_MEASURES_NOTE in reply


async def test_a_missing_measure_is_taken_from_the_room_brief():
    bagno = ROOMS[1].model_copy(update={"brief": RoomBrief(floor_mq=6)})
    rooms = [ROOMS[0], bagno, ROOMS[2]]
    with _project(rooms=rooms, analyses={**ANALYSES, "Bagno": _bathroom(measures=[])}) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert {i.sku: i.qty for i in quote.items if i.room_id == "bagno1"}["BAG-RIV-001"] == 20.58
    assert _saved_specs(mocks["store"])["bagno1"].measures == [StoredMeasure(name="mq", value=6.0, source="brief")]


async def test_a_room_with_only_packages_is_not_stopped_by_minor_questions():
    """The gate reads the expanded lines: a room quoted by packages alone has lines."""
    analysis = _bathroom(missing_info=["Che piastrelle preferisci?"])
    with _project(analyses={**ANALYSES, "Bagno": analysis}) as mocks:
        reply = await _quote()

    assert "Che piastrelle" not in reply
    mocks["saved"].assert_awaited_once()


async def test_manual_work_and_warnings_reach_the_request():
    analysis = _bathroom(
        element_choices=[ElementChoice(element="sanitari", action="keep")],
        unmapped_work_requests=["Vespaio aerato sotto il pavimento"],
    )
    with _project(analyses={**ANALYSES, "Bagno": analysis}) as mocks:
        await _quote()

    request = mocks["saved"].await_args.args[3]
    bagno = {"room_id": "bagno1", "room_label": "Bagno"}
    assert ManualWorkItem(
        work="Posa di Box doccia e Rubinetteria (da valutare)", origin="package", **bagno
    ) in request.manual_work
    assert ManualWorkItem(work="Rimontaggio dei sanitari esistenti", origin="reuse", **bagno) in request.manual_work
    assert ManualWorkItem(
        work="Vespaio aerato sotto il pavimento", origin="client_request", **bagno
    ) in request.manual_work
    kept = [w for w in request.ai_warnings if w.kind == "element_kept_but_demolished"]
    assert len(kept) == 1 and "DEM-002" in kept[0].skus
    # The label is stored with the item: a room with only manual work has no quote section to name it.
    assert (kept[0].room_id, kept[0].room_label) == ("bagno1", "Bagno")


async def test_a_work_outside_the_price_book_is_priced_from_the_prezzario_once():
    """User decision (3 Dec 2026): the draft prices it from the Prezzario Regionale Lazio 2023,
    marked with its source; looked up once per analysis and stored on the room's spec."""
    vespaio = "Vespaio aerato sotto il pavimento"
    analysis = _bathroom(
        unmapped_work_requests=[vespaio, "Nicchia decorativa"],
        unmapped_work_estimates=[UnmappedWorkEstimate(work=vespaio, qty=6, unit="mq")],
    )
    rag = MagicMock()
    rag.search = AsyncMock(return_value=[{"id": "a", "score": 0.9, "metadata": {
        "codice": "A 3.01.15.f.", "unita_misura": "mq", "prezzo_euro": 25.62,
    }}])
    with _project(analyses={**ANALYSES, "Bagno": analysis}) as mocks,          patch.object(prezzario_fallback, "get_rag_service", return_value=rag):
        reply = await _quote()

    rag.search.assert_awaited_once()
    quote, request = mocks["saved"].await_args.args[2], mocks["saved"].await_args.args[3]
    [line] = [i for i in quote.items if i.sku == "PRZ A 3.01.15.f."]
    assert (line.room_id, line.description, line.qty, line.total) == ("bagno1", vespaio, 6, Decimal("153.72"))
    assert line.price_source == "Prezzario Regionale Lazio 2023 · art. A 3.01.15.f."
    assert quote.financials.subtotal == sum_amounts(i.total for i in quote.items)
    works = [m.work for m in request.manual_work if m.origin == "client_request"]
    assert works == ["Nicchia decorativa"]
    assert [x.codice for x in _saved_specs(mocks["store"])["bagno1"].prezzario_lines] == ["A 3.01.15.f."]
    assert "25" not in reply and "€" not in reply, "the client gets no figure"


def _only_priced_request(general: bool, completeness: float) -> quote_tools._UnitResult:
    line = ExpandedLine(sku="PRZ A.1", qty=Decimal("6"), reasoning="r", origin="prezzario")
    analysis = InsightAnalysis(summary="s", completeness_score=completeness, missing_info=["Quale pavimento?"])
    unit = quote_tools._QuoteUnit(room=None, context="", media=[], general=general)
    analysed = quote_tools._Analysed(validated=analysis, measures={}, library=None, fresh=None)
    return quote_tools._UnitResult(
        unit=unit, analysis=analysis, expansion=Expansion(lines=[line]), unknown_skus=[], analysed=analysed,
    )


@pytest.mark.parametrize(("general", "completeness", "needs_info"), [(False, 0.9, True), (True, 0.3, False)])
def test_a_priced_request_changes_no_gate(general: bool, completeness: float, needs_info: bool):
    """A prezzario line was a manual work before: the questions are asked (or not) as then."""
    assert _only_priced_request(general, completeness).needs_info is needs_info


async def test_client_reply_lists_the_work_quoted_by_hand():
    requests = [f"Lavoro speciale {n}" for n in range(1, 7)]
    analysis = InsightAnalysis(
        summary="Bagno", completeness_score=0.9, suggestions=[_s("BAG-SAN-001", 1)], unmapped_work_requests=requests,
    )
    with _project(analyses={**ANALYSES, "Bagno": analysis}):
        reply = await _quote()

    assert (
        "Alcune lavorazioni sono da definire nel preventivo: Lavoro speciale 1, Lavoro speciale 2, "
        "Lavoro speciale 3, Lavoro speciale 4, Lavoro speciale 5 e altre."
    ) in reply


async def test_a_price_book_gap_reaches_the_admin_not_the_client():
    book = [item for item in PricingService.load_price_book() if item["sku"] != "MUR-004"]
    new_tub = _bathroom(packages=[PackageChoice(assembly_id="ASM-BAGNO-FULL", conditions=["if_vasca_nuova"])])
    with _project(analyses={**ANALYSES, "Bagno": new_tub}) as mocks, \
         patch.object(PricingService, "load_price_book", return_value=book):
        reply = await _quote()

    request = mocks["saved"].await_args.args[3]
    gaps = [m for m in request.manual_work if m.origin == "price_book"]
    assert len(gaps) == 1 and "MUR-004" in gaps[0].work and gaps[0].room_id == "bagno1"
    assert any(w.kind == "price_book_mismatch" for w in request.ai_warnings)
    assert "MUR-004" not in reply and "Posa di vasca, sanitari e rubinetteria" in reply


async def test_the_spec_is_saved_on_each_room_with_the_extras_kept():
    analysis = _bathroom(suggestions=[_s("IMP-ID-003", 1), _s("NON-ESISTE-1", 2)])
    with _project(analyses={**ANALYSES, "Bagno": analysis}) as mocks:
        await _quote()

    specs = _saved_specs(mocks["store"])
    assert set(specs) == {"bagno1", "cucina1"}  # "Generale" is not analysed: works go to rooms (30 Nov 2026)
    spec = specs["bagno1"]
    assert spec.packages == [StoredPackage(assembly_id="ASM-BAGNO-FULL")]
    assert spec.measures == [StoredMeasure(name="mq", value=6.0, source="declared")]
    assert [x.sku for x in spec.extra_items] == ["IMP-ID-003"]  # the unknown SKU is not stored
    library = load_library()
    assert library is not None and spec.library_version == library.version


async def test_a_spec_save_failure_does_not_block_the_quote(caplog):
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks:
        mocks["store"].update.side_effect = NotFound("room deleted")
        reply = await _quote()

    mocks["saved"].assert_awaited_once()
    assert "PRV-2026-0042" in reply
    assert "Intervention spec not saved" in caplog.text


async def test_without_the_library_the_single_lines_still_make_the_quote():
    with _project() as mocks, patch.object(quote_tools, "load_library", return_value=None):
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert [i.sku for i in quote.items if i.room_id == "bagno1"] == ["BAG-SAN-001"]
    mocks["store"].update.assert_not_awaited()


async def test_a_chat_without_rooms_points_to_the_card_for_the_missing_measure():
    files = [_file("f_vecchia", DEFAULT_ROOM_ID)]
    history = [{"role": "user", "content": "Rifaccio il bagno"}]
    engine = AsyncMock(return_value=_bathroom(measures=[]))
    with _project(rooms=ROOMS[:1], files=files, history=history, engine=engine) as mocks:
        reply = await _quote()

    assert _CARD_MEASURES_NOTE in reply and MEASURE_QUESTIONS["mq"] not in reply
    mocks["saved"].assert_not_awaited()
    # Saved before the gate, with what the card asks for.
    assert _saved_specs(mocks["store"])[CHAT_SPEC_KEY].missing_measures == ["mq"]


async def test_the_disposal_share_is_asked_only_outside_the_chosen_packages():
    with _project() as mocks:
        await _quote()

    calls = _calls_by_room(mocks["analyze"])
    for label in ("Bagno", "Cucina"):
        assert "solo se nessun pacchetto scelto lo comprende" in calls[label][0]


async def test_a_spec_that_cannot_be_built_does_not_block_the_quote(caplog):
    invalid = ValidationError.from_exception_data("RoomInterventionSpec", [])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks, \
         patch.object(quote_tools, "spec_from_analysis", side_effect=invalid):
        await _quote()

    mocks["saved"].assert_awaited_once()
    mocks["store"].update.assert_not_awaited()
    assert "Intervention spec not saved" in caplog.text


async def test_an_infinite_quantity_is_rejected_not_fatal():
    """JSON `Infinity` passes the model's ge=0.01: the bounds check drops the line."""
    analysis = InsightAnalysis(
        summary="Bagno", completeness_score=0.9, suggestions=[_s("BAG-SAN-001", 1), _s("PIT-001", float("inf"))],
    )
    with _project(analyses={**ANALYSES, "Bagno": analysis}) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert [i.sku for i in quote.items if i.room_id == "bagno1"] == ["BAG-SAN-001"]


async def test_a_quote_without_rooms_names_no_room_on_the_manual_work():
    files = [_file("f_vecchia", DEFAULT_ROOM_ID)]
    history = [{"role": "user", "content": "Rifaccio il bagno"}]
    analysis = InsightAnalysis(
        summary="Bagno", completeness_score=0.9, suggestions=[_s("BAG-SAN-001", 1)],
        unmapped_work_requests=["Vespaio aerato"],
    )
    with _project(rooms=ROOMS[:1], files=files, history=history, engine=AsyncMock(return_value=analysis)) as mocks:
        await _quote()

    request = mocks["saved"].await_args.args[3]
    assert request.manual_work == [ManualWorkItem(work="Vespaio aerato", origin="client_request")]


def _draft_specs(saved: AsyncMock) -> dict[str | None, Any]:
    return {s.room_id: s.spec for s in saved.await_args.kwargs["specs"]}


async def test_the_draft_carries_the_spec_of_each_quoted_room():
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks:
        await _quote()

    specs = _draft_specs(mocks["saved"])
    assert set(specs) == {"bagno1", "cucina1"}, "one spec per quoted room"
    assert specs["bagno1"] == _saved_specs(mocks["store"])["bagno1"], "the same spec as the room's"
    assert specs["bagno1"].packages == [StoredPackage(assembly_id="ASM-BAGNO-FULL")]


async def test_the_draft_of_a_chat_without_rooms_carries_its_spec_without_a_room():
    files = [_file("f_vecchia", DEFAULT_ROOM_ID)]
    history = [{"role": "user", "content": "Rifaccio il bagno di 6 mq"}]
    with _project(rooms=ROOMS[:1], files=files, history=history, engine=AsyncMock(return_value=_bathroom())) as mocks:
        await _quote()

    specs = _draft_specs(mocks["saved"])
    assert list(specs) == [None]
    assert specs[None].measures == [StoredMeasure(name="mq", value=6.0, source="declared")]
    assert set(_saved_specs(mocks["store"])) == {CHAT_SPEC_KEY}


async def test_without_the_library_the_draft_has_no_spec():
    with _project() as mocks, patch.object(quote_tools, "load_library", return_value=None):
        await _quote()

    assert mocks["saved"].await_args.kwargs["specs"] == []


# ── Phase 140 step 3: the client's confirmations survive a new analysis ──────


def _stored(**fields: Any) -> RoomInterventionSpec:
    return RoomInterventionSpec.model_validate({"library_version": "2.1.0", "generated_at": utc_now(), **fields})


async def test_confirmed_measure_used_in_expansion():
    """The client confirmed 8 mq on the card; the new analysis says 6: the lines use 8,
    the 6 is a proposal for the client and a check for the team."""
    stored = _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs={"bagno1": stored}) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    bagno = {i.sku: i.qty for i in quote.items if i.room_id == "bagno1"}
    assert bagno["BAG-RIV-001"] == bagno["MUR-004"] == 23.75  # 4 × √8 m of walls, tiles up to 2.10 m
    assert _saved_specs(mocks["store"])["bagno1"].measures == [
        StoredMeasure(name="mq", value=8.0, source="confirmed", proposed=6.0)
    ]
    request = mocks["saved"].await_args.args[3]
    checks = [w for w in request.ai_warnings if w.kind == "admin_check" and "confermato 8" in w.message]
    assert len(checks) == 1 and checks[0].room_id == "bagno1"


async def test_confirmed_choice_used_in_expansion():
    stored = _stored(element_choices=[{"element": "sanitari", "action": "replace", "confirmed": True}])
    analysis = _bathroom(element_choices=[ElementChoice(element="sanitari", action="keep")])
    with _project(analyses={**ANALYSES, "Bagno": analysis}, specs={"bagno1": stored}) as mocks:
        await _quote()

    request = mocks["saved"].await_args.args[3]
    assert all(m.origin != "reuse" for m in request.manual_work)  # replaced, not taken off and put back
    assert _saved_specs(mocks["store"])["bagno1"].element_choices == [
        StoredElementChoice(element="sanitari", action="replace", confirmed=True)
    ]


async def test_spec_saved_for_chat_without_rooms():
    files = [_file("f_vecchia", DEFAULT_ROOM_ID)]
    history = [{"role": "user", "content": "Rifaccio il bagno"}]
    with _project(rooms=ROOMS[:1], files=files, history=history, engine=AsyncMock(return_value=_bathroom())) as mocks:
        await _quote()

    mocks["saved"].assert_awaited_once()
    spec = _saved_specs(mocks["store"])[CHAT_SPEC_KEY]
    assert spec.measures == [StoredMeasure(name="mq", value=6.0, source="declared")]
    assert spec.missing_measures == [] and spec.conflicts == {}


async def test_missing_measures_saved_before_gate():
    with _project(analyses={**ANALYSES, "Bagno": _bathroom(measures=[])}) as mocks:
        reply = await _quote()

    assert _CARD_MEASURES_NOTE in reply
    mocks["saved"].assert_not_awaited()
    assert _saved_specs(mocks["store"])["bagno1"].missing_measures == ["mq"]


async def test_conflicting_measures_are_saved_for_the_card():
    files = [_file("f_vecchia", DEFAULT_ROOM_ID)]
    history = [{"role": "user", "content": "Bagno da 6 mq e uno da 9"}]
    analysis = _bathroom(measures=[SpecMeasure(name="mq", value=6, source="declared"),
                                   SpecMeasure(name="mq", value=9, source="declared")])
    with _project(rooms=ROOMS[:1], files=files, history=history, engine=AsyncMock(return_value=analysis)) as mocks:
        await _quote()

    spec = _saved_specs(mocks["store"])[CHAT_SPEC_KEY]
    assert spec.conflicts == {"mq": [6.0, 9.0]} and spec.missing_measures == ["mq"]


async def test_specs_not_readable_are_not_overwritten(caplog):
    """A confirmation the analysis could not read must not be replaced by the model's values."""
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks:
        mocks["store"].load_all.side_effect = GoogleAPICallError("unavailable")
        reply = await _quote()

    assert "PRV-2026-0042" in reply
    mocks["store"].update.assert_not_awaited()
    assert "Intervention specs not readable" in caplog.text
    assert PID not in caplog.text


async def test_a_confirmation_made_during_the_analysis_is_kept():
    """The client confirms 9 mq on the card while the model analyses: the save re-reads it."""
    meanwhile = _stored(measures=[{"name": "mq", "value": 9, "source": "confirmed"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs_at_save={"bagno1": meanwhile}) as mocks:
        await _quote()

    assert _saved_specs(mocks["store"])["bagno1"].measures == [
        StoredMeasure(name="mq", value=9.0, source="confirmed", proposed=6.0)
    ]


async def test_a_confirmed_keep_against_a_model_replace_is_a_check():
    stored = _stored(element_choices=[{"element": "sanitari", "action": "keep", "confirmed": True}])
    analysis = _bathroom(element_choices=[ElementChoice(element="sanitari", action="replace")])
    with _project(analyses={**ANALYSES, "Bagno": analysis}, specs={"bagno1": stored}) as mocks:
        await _quote()

    request = mocks["saved"].await_args.args[3]
    checks = [w for w in request.ai_warnings if w.kind == "admin_check" and "sanitari" in w.message]
    assert len(checks) == 1 and checks[0].room_id == "bagno1"


# ── A chat without rooms that gains rooms keeps its confirmations ────────────

_CHAT_CONFIRMED = {"chat": _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])}


async def test_chat_confirmations_are_not_moved_to_the_one_room_quoted():
    """The first room of a chat without rooms is not the room of what was confirmed
    before it (a bathroom's 8 mq would price the kitchen and look confirmed): the
    team reads them, the card asks again."""
    files = [_file("f_bagno", "bagno1")]
    history = [{"role": "user", "content": "Rifaccio il bagno", "room_id": "bagno1"}]
    with _project(files=files, history=history, analyses={**ANALYSES, "Bagno": _bathroom()},
                  specs=_CHAT_CONFIRMED) as mocks:
        await _quote()

    assert all(m.source != "confirmed" for m in _saved_specs(mocks["store"])["bagno1"].measures)
    request = mocks["saved"].await_args.args[3]
    notes = [w for w in request.ai_warnings if w.kind == "admin_check" and "non assegnate" in w.message]
    assert len(notes) == 1 and "pavimento della stanza (m²) 8" in notes[0].message


async def test_chat_confirmations_are_not_assigned_with_several_rooms():
    """Two rooms or more: whose were the 8 mq? No section takes them (a wrong measure
    would price a room and look confirmed); the team reads them, the card asks again."""
    with _project(specs=_CHAT_CONFIRMED) as mocks:
        await _quote()

    specs = _saved_specs(mocks["store"])
    assert all(m.source != "confirmed" for spec in specs.values() for m in spec.measures)
    request = mocks["saved"].await_args.args[3]
    notes = [w for w in request.ai_warnings if w.kind == "admin_check" and "non assegnate" in w.message]
    assert len(notes) == 1 and notes[0].room_id is None
    assert "pavimento della stanza (m²) 8" in notes[0].message


async def test_chat_confirmations_never_replace_a_room_spec():
    files = [_file("f_bagno", "bagno1")]
    history = [{"role": "user", "content": "Rifaccio il bagno", "room_id": "bagno1"}]
    own = _stored(measures=[{"name": "mq", "value": 5, "source": "confirmed"}])
    with _project(files=files, history=history, analyses={**ANALYSES, "Bagno": _bathroom()},
                  specs={**_CHAT_CONFIRMED, "bagno1": own}) as mocks:
        await _quote()

    assert _saved_specs(mocks["store"])["bagno1"].measures[0].value == 5.0


# ── Phase 140 step 3: the tool's draft goes through the shared pipeline ──────


async def test_lines_follow_a_confirmation_made_during_the_analysis():
    """The client confirms 9 mq on the card while the model analyses (6 mq): the draft uses 9."""
    meanwhile = _stored(measures=[{"name": "mq", "value": 9, "source": "confirmed"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs_at_save={"bagno1": meanwhile}) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert {i.sku: i.qty for i in quote.items if i.room_id == "bagno1"}["MUR-004"] == 25.2  # 4 × √9 m of walls, up to 2.10 m
    assert _draft_specs(mocks["saved"])["bagno1"] == _saved_specs(mocks["store"])["bagno1"]
    request = mocks["saved"].await_args.args[3]
    assert any(w.kind == "admin_check" and "confermato 9" in w.message for w in request.ai_warnings)


async def test_lines_follow_a_confirmation_made_after_the_spec_was_saved():
    """The client confirms 9 mq on the card after the tool saved the spec (6 mq), while
    other rooms are still analysed: the draft the tool saves uses 9, it never
    replaces the card's draft with the old value."""
    later = _stored(measures=[{"name": "mq", "value": 9, "source": "confirmed"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs_at_draft={"bagno1": later}) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert {i.sku: i.qty for i in quote.items if i.room_id == "bagno1"}["MUR-004"] == 25.2  # 4 × √9 m of walls, up to 2.10 m
    assert _draft_specs(mocks["saved"])["bagno1"] == later


async def test_conflicting_new_values_for_a_confirmed_measure_reach_the_team():
    stored = _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])
    analysis = _bathroom(measures=[SpecMeasure(name="mq", value=6, source="declared"),
                                   SpecMeasure(name="mq", value=9, source="declared")])
    with _project(analyses={**ANALYSES, "Bagno": analysis}, specs={"bagno1": stored}) as mocks:
        await _quote()

    request = mocks["saved"].await_args.args[3]
    assert any(w.kind == "admin_check" and "più valori (6, 9)" in w.message for w in request.ai_warnings)


async def test_the_spec_keeps_the_team_checks_the_card_cannot_rebuild():
    """Several values for a confirmed measure, a confirmed choice the model contradicts,
    a package chosen twice: the card recomputes the draft without the analysis, so
    these checks live in the spec, each with what answers it."""
    stored = _stored(
        measures=[{"name": "mq", "value": 8, "source": "confirmed"}],
        element_choices=[{"element": "sanitari", "action": "keep", "confirmed": True}],
    )
    analysis = _bathroom(
        packages=[PackageChoice(assembly_id="ASM-BAGNO-FULL"), PackageChoice(assembly_id="ASM-BAGNO-FULL")],
        measures=[SpecMeasure(name="mq", value=6, source="declared"), SpecMeasure(name="mq", value=9, source="declared")],
        element_choices=[ElementChoice(element="sanitari", action="replace")],
    )
    with _project(analyses={**ANALYSES, "Bagno": analysis}, specs={"bagno1": stored}) as mocks:
        await _quote()

    checks = {(c.measure, c.element): c.message for c in _saved_specs(mocks["store"])["bagno1"].admin_checks}
    assert "più valori (6, 9)" in checks[("mq", None)]
    assert "sanitari" in checks[(None, "sanitari")]
    assert "scelto più volte" in checks[(None, None)]
    assert len(checks) == 3


async def test_a_new_analysis_replaces_the_stored_checks():
    """A package no longer repeated is no longer a check: checks never pile up."""
    stored = _stored(admin_checks=[{"message": "Bagno completo scelto più volte"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs={"bagno1": stored}) as mocks:
        await _quote()
    assert _saved_specs(mocks["store"])["bagno1"].admin_checks == []


async def test_the_spec_keeps_no_proposal_check():
    """An open proposal is rebuilt from the measure (`proposal_checks`): not stored twice."""
    stored = _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs={"bagno1": stored}) as mocks:
        await _quote()
    assert _saved_specs(mocks["store"])["bagno1"].admin_checks == []


async def test_a_whole_chat_unit_is_not_on_the_card_once_rooms_have_specs():
    """The tool falls back to the whole chat while rooms have specs: the card shows
    the rooms, not the chat, so the measure is asked in words."""
    files = [_file("f_vecchia", DEFAULT_ROOM_ID)]
    history = [{"role": "user", "content": "Rifaccio il bagno"}]
    engine = AsyncMock(return_value=_bathroom(measures=[]))
    room_spec = {"bagno1": _stored(measures=[{"name": "mq", "value": 5, "source": "declared"}])}
    with _project(rooms=ROOMS[:1], files=files, history=history, engine=engine, specs=room_spec):
        reply = await _quote()

    assert _CARD_MEASURES_NOTE not in reply and MEASURE_QUESTIONS["mq"] in reply


async def test_the_tool_draft_has_a_price_range():
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks:
        await _quote()

    estimate = mocks["saved"].await_args.args[2].estimate
    assert estimate is not None and estimate.low < estimate.high


# ── Phase 140 step 3: the reply invites to the card, with no amount ──────────


async def test_draft_reply_invites_confirmation():
    """The draft rests on a measure the model estimated: the client confirms it on the card."""
    estimated = [SpecMeasure(name="mq", value=6, source="estimated")]
    with _project(analyses={**ANALYSES, "Bagno": _bathroom(measures=estimated)}):
        reply = await _quote()

    assert _CARD_DRAFT_NOTE in reply and "scheda" in _CARD_DRAFT_NOTE
    assert reply.index(_CARD_DRAFT_NOTE) < reply.index(SEND_BUTTON)


async def test_draft_reply_does_not_invite_for_what_the_client_said():
    """A measure the client declared is accepted as it is (U3): nothing to confirm."""
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}):
        reply = await _quote()

    assert _CARD_DRAFT_NOTE not in reply


async def test_draft_reply_points_to_the_send_button_and_asks_nothing():
    """U1: the click on the card is the consent: the chat never asks to send."""
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}):
        reply = await _quote()

    assert f"«{SEND_BUTTON}»" in reply and "scheda" in reply
    assert "Vuoi che invii" not in reply and "Confermi" not in reply and not reply.rstrip().endswith("?")


async def test_draft_reply_does_not_invite_when_everything_is_confirmed():
    confirmed = _stored(measures=[{"name": "mq", "value": 6, "source": "confirmed"}])
    analyses = {**ANALYSES, "Bagno": _bathroom(), "Cucina": InsightAnalysis(summary="Cucina", completeness_score=0.9)}
    with _project(analyses=analyses, specs={"bagno1": confirmed}):
        reply = await _quote()

    assert _CARD_DRAFT_NOTE not in reply


async def test_draft_reply_does_not_invite_when_the_card_cannot_show_the_spec():
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks:
        mocks["store"].update.side_effect = NotFound("room deleted")
        reply = await _quote()

    assert _CARD_DRAFT_NOTE not in reply


async def test_a_revision_does_not_invite_to_the_card():
    """The quote was already sent: the card is read-only, the team decides the revision."""
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks:
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.REVISED, "draft", "PRV-2026-0042", 2, True)
        reply = await _quote()

    assert "nuova versione" in reply and _CARD_DRAFT_NOTE not in reply
    assert f"«{SEND_BUTTON}»" in reply and "Vuoi che invii" not in reply


async def test_a_revision_with_something_to_complete_says_so():
    """U3 holds for a revision too: the client completes «Da completare» before the button."""
    estimated = [SpecMeasure(name="mq", value=6, source="estimated")]
    with _project(analyses={**ANALYSES, "Bagno": _bathroom(measures=estimated)}) as mocks:
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.REVISED, "draft", "PRV-2026-0042", 2, True)
        reply = await _quote()

    assert _CARD_DRAFT_NOTE in reply


@pytest.mark.parametrize("outcome", [DraftSaveOutcome.UPDATED, DraftSaveOutcome.REVISED])
async def test_the_reply_never_reads_as_if_the_team_had_the_request(outcome):
    """Review finding: "Il team esaminerà la richiesta" right after "Ho registrato" read as sent."""
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}) as mocks:
        mocks["saved"].return_value = DraftSaveResult(outcome, "draft", "PRV-2026-0042", 2, False)
        reply = await _quote()

    assert "non ancora inviata" in reply and "Quando la invii" in reply
    assert "Il team esaminerà" not in reply


async def test_no_amount_in_reply():
    """Neither the questions to the client nor the draft's reply tell an amount or a range."""
    with _project(analyses={**ANALYSES, "Bagno": _bathroom(measures=[])}):
        gated = await _quote()
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}):
        drafted = await _quote()

    for reply in (gated, drafted):
        assert not any(sign in reply for sign in ("€", "euro", "%"))


def _room_talk(context: str, label: str) -> str:
    """The room's own conversation block of an analysis context."""
    return context.split(f"## Conversazione della stanza {label}\n")[1].split("## Contesto generale")[0]


async def test_a_message_without_a_room_that_names_one_room_is_that_room_s_talk():
    """A correction typed with no room chip ("il bagno è 8 mq") is the room's
    fact, not background: the analysis must weigh it against the brief."""
    history = [
        {"id": "m1", "role": "user", "content": "Il bagno è 5 metri quadri"},
        *({**m, "id": f"m{i}"} for i, m in enumerate(HISTORY, start=2)),
        {"id": "m5", "role": "assistant", "content": "Ho registrato la richiesta."},
        {"id": "m6", "role": "user", "content": "Correggo: il bagno è 8 metri quadri"},
    ]
    with _project(history=history) as mocks:
        await _quote()

    calls = _calls_by_room(mocks["analyze"])
    bagno = _room_talk(calls["Bagno"][0], "Bagno")
    # In chat order: the old measure, the room's own message, then the correction.
    assert bagno.index("5 metri quadri") < bagno.index("Nel bagno voglio la doccia") < bagno.index("8 metri quadri")
    assert "8 metri quadri" not in _room_talk(calls["Cucina"][0], "Cucina")
    # A message naming several rooms stays project-wide background.
    assert "Ristrutturo casa" not in bagno and "Ristrutturo casa" in calls["Bagno"][0]


async def test_a_message_naming_one_room_is_that_room_s_talk_whatever_chip_it_was_sent_with():
    """ "Il bagno è 11 mq" typed in Generale, "top in quarzo" asked in the bathroom chip."""
    history = [
        {"id": "m1", "role": "user", "content": "Ristrutturo casa: bagno e cucina."},
        {"id": "m2", "role": "user", "content": "Nel bagno voglio la doccia", "room_id": "bagno1"},
        {"id": "m3", "role": "user", "content": "In cucina un top in quarzo", "room_id": "bagno1"},
        {"id": "m4", "role": "user", "content": "Il bagno è 11 metri quadri", "room_id": DEFAULT_ROOM_ID},
    ]
    with _project(history=history) as mocks:
        await _quote()

    calls = _calls_by_room(mocks["analyze"])
    bagno = _room_talk(calls["Bagno"][0], "Bagno")
    assert "doccia" in bagno and "11 metri quadri" in bagno and "top in quarzo" not in bagno
    assert "top in quarzo" in _room_talk(calls["Cucina"][0], "Cucina")
    assert "Generale" not in calls  # works go to rooms (30 Nov 2026)


async def test_a_room_named_only_from_other_chips_is_quoted():
    history = [
        {"id": "m1", "role": "user", "content": "Nel bagno voglio la doccia", "room_id": "bagno1"},
        {"id": "m2", "role": "user", "content": "In cucina un top in quarzo", "room_id": DEFAULT_ROOM_ID},
    ]
    files = [f for f in FILES if f["roomId"] != "cucina1"]
    with _project(history=history, files=files) as mocks:
        await _quote()

    assert "top in quarzo" in _room_talk(_calls_by_room(mocks["analyze"])["Cucina"][0], "Cucina")


async def test_a_room_whose_only_talk_names_another_room_is_not_quoted():
    history = [{"id": "m1", "role": "user", "content": "In cucina un top in quarzo", "room_id": "bagno1"}]
    files = [f for f in FILES if f["roomId"] != "bagno1"]
    with _project(history=history, files=files) as mocks:
        await _quote()

    assert "Bagno" not in _calls_by_room(mocks["analyze"])


async def test_an_old_room_message_the_named_room_cannot_see_stays_with_its_room(monkeypatch):
    """Older than the chat window, it would reach neither room: it stays where it was typed."""
    monkeypatch.setattr(quote_tools, "_QUOTE_HISTORY_MESSAGES", 2)
    history = [
        {"id": "m1", "role": "user", "content": "In cucina un top in quarzo", "room_id": "bagno1"},
        {"id": "m2", "role": "user", "content": "Nel bagno voglio la doccia", "room_id": "bagno1"},
        {"id": "m3", "role": "user", "content": "Cucina: pensili nuovi", "room_id": "cucina1"},
    ]
    with _project(history=history) as mocks:
        await _quote()

    assert "top in quarzo" in _room_talk(_calls_by_room(mocks["analyze"])["Bagno"][0], "Bagno")


async def test_a_room_is_also_named_by_its_type_when_it_is_the_only_one():
    rooms = [*ROOMS[:2], _room("cucina1", "Cucina di Anna", "cucina")]
    history = [*HISTORY, {"role": "user", "content": "In cucina il pavimento è 12 mq"}]
    with _project(rooms=rooms, history=history) as mocks:
        await _quote()

    assert "12 mq" in _room_talk(_calls_by_room(mocks["analyze"])["Cucina di Anna"][0], "Cucina di Anna")


async def test_the_reply_says_which_value_was_used_and_where_the_new_one_waits():
    """The agent once told the client "recepisco 8 mq" while the lines used the
    confirmed 6: the tool states the value it used and the one waiting on the card."""
    stored = _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs={"bagno1": stored}):
        reply = await _quote()

    assert (
        "**Bagno** — pavimento della stanza: calcolato su 8 m², il valore confermato da te. "
        "Il nuovo valore 6 m² è nella scheda qui sotto: confermalo lì per usarlo."
    ) in reply
    assert "€" not in reply
    # First, under its own heading: flash-lite skipped it in the middle of the reply (eval room_correction).
    assert reply.startswith(f"{MEASURES_TO_REPORT}\n**Bagno** — pavimento della stanza: calcolato su 8 m²")


async def test_a_proposal_already_waiting_on_the_card_is_not_reported_again():
    """Test chat of 18/11: the note came back at every call of the tool (3 turns)."""
    stored = _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed", "proposed": 6}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs={"bagno1": stored}):
        reply = await _quote()

    assert "calcolato su" not in reply
    assert not reply.startswith(MEASURES_TO_REPORT)


async def test_no_value_note_without_a_proposal():
    stored = _stored(measures=[{"name": "mq", "value": 6, "source": "confirmed"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs={"bagno1": stored}):
        reply = await _quote()

    assert "calcolato su" not in reply


async def test_a_revision_reply_also_reports_the_values_first():
    """A client who already received the quote corrects a measure: the revision path
    returned before the note and the agent said "recepito" (final review, PR 1)."""
    stored = _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])
    with _project(analyses={**ANALYSES, "Bagno": _bathroom()}, specs={"bagno1": stored}) as mocks:
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.REVISED, "draft", "PRV-2026-0042", 2, True)
        reply = await _quote()

    assert reply.startswith(f"{MEASURES_TO_REPORT}\n**Bagno** — pavimento della stanza: calcolato su 8 m²")
    assert "nuova versione" in reply


async def test_questions_for_one_room_still_report_the_values_of_another():
    stored = _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])
    cucina = InsightAnalysis(
        summary="Cucina da definire", completeness_score=0.3,
        missing_info=["Il top lo vuoi in quarzo o in laminato?"], suggestions=[_s("CUC-TOP-002", 3)],
    )
    with _project(analyses={**ANALYSES, "Bagno": _bathroom(), "Cucina": cucina}, specs={"bagno1": stored}):
        reply = await _quote()

    assert reply.startswith(f"{MEASURES_TO_REPORT}\n**Bagno** — pavimento della stanza: calcolato su 8 m²")
    assert "quarzo o in laminato" in reply


# ─── A room without works no longer blocks the home quote ───────────────────
# 18/11: an old room with no works ("Soggiorno") stopped the quote turn after
# turn. Left out when the client has not talked about it since the last quote
# call, or when that call already asked about it; asked when named now.

NO_WORKS = InsightAnalysis(summary="Cucina", completeness_score=0.2, missing_info=["Quali lavori in cucina?"],
                           suggestions=[])
CUCINA_LEFT_OUT = "**Cucina**: non ho lavori da quotare per questa stanza, quindi non l'ho inclusa nel preventivo."


def _earlier_call(reply: str) -> list[dict[str, Any]]:
    return [
        {"id": "t_c1", "role": "tool", "content": reply, "tool_call_id": "c1"},
        {"id": "a_c1", "role": "assistant", "content": "...",
         "tool_calls": [{"id": "c1", "name": "suggest_quote_items", "args": {}}]},
    ]


def _saved_sections(saved: AsyncMock) -> list[str]:
    return [room.room_label for room in saved.await_args.args[2].rooms]


async def test_a_stale_room_without_works_leaves_the_quote_with_a_note():
    history = [*HISTORY, *_earlier_call("ok"),
               {"id": "u9", "role": "user", "content": "Nel bagno anche il bidet", "room_id": "bagno1"}]
    with _project(history=history, analyses={**ANALYSES, "Cucina": NO_WORKS}) as mocks:
        reply = await _quote()

    mocks["saved"].assert_awaited_once()
    assert "Cucina" not in _saved_sections(mocks["saved"])
    assert CUCINA_LEFT_OUT in reply and "Quali lavori in cucina?" not in reply


async def test_a_room_asked_last_time_and_still_without_works_leaves_the_quote():
    # As Firestore holds it: the str tool result wrapped by ADK, saved as JSON.
    history = [*HISTORY, *_earlier_call(json.dumps({"result": "Prima...\n\n**Cucina**: Quali lavori in cucina?"})),
               {"id": "u9", "role": "user", "content": "la cucina non la includere"}]
    with _project(history=history, analyses={**ANALYSES, "Cucina": NO_WORKS}) as mocks:
        reply = await _quote()

    mocks["saved"].assert_awaited_once()
    assert "Cucina" not in _saved_sections(mocks["saved"])
    assert CUCINA_LEFT_OUT in reply


async def test_a_room_named_now_with_vague_works_is_asked():
    # First call: the client named the kitchen, the gate asks its works.
    with _project(analyses={**ANALYSES, "Cucina": NO_WORKS}) as mocks:
        reply = await _quote()

    assert "**Cucina**: Quali lavori in cucina?" in reply
    mocks["saved"].assert_not_awaited()


async def test_every_room_without_works_keeps_the_gate():
    history = [*HISTORY, *_earlier_call("ok")]
    bagno = NO_WORKS.model_copy(update={"summary": "Bagno", "missing_info": ["Quali lavori in bagno?"]})
    with _project(history=history, analyses={**ANALYSES, "Bagno": bagno, "Cucina": NO_WORKS}) as mocks:
        reply = await _quote()

    assert "**Cucina**: Quali lavori in cucina?" in reply
    mocks["saved"].assert_not_awaited()


async def test_a_room_with_works_but_missing_data_is_never_left_out():
    history = [*HISTORY, *_earlier_call("**Cucina**: Quanti metri di top?")]
    cucina = InsightAnalysis(summary="Cucina", completeness_score=0.4, missing_info=["Quanti metri di top?"],
                             suggestions=[_s("CUC-TOP-002", 1)])
    with _project(history=history, analyses={**ANALYSES, "Cucina": cucina}) as mocks:
        reply = await _quote()

    assert "**Cucina**: Quanti metri di top?" in reply
    mocks["saved"].assert_not_awaited()


async def test_a_shared_measure_is_not_given_whole_to_each_room():
    with _project() as mocks:
        await _quote()
    context, _ = _calls_by_room(mocks["analyze"])["Bagno"]
    assert "non attribuirla per intero a questa stanza" in context


def test_the_agent_relays_the_room_questions_word_for_word():
    """The questions are asked once: the tool finds their words in SYD's last reply."""
    from src.prompts.components.modes import ROOMS_PROTOCOL

    assert "parola per parola" in ROOMS_PROTOCOL.split("per lavori su tutta la casa")[1].split("\n   - ")[0]


# ── P0.3 (F-05): each room is analysed with its own domain ──────────────────


async def test_each_room_is_analysed_with_its_room_type():
    with _project() as mocks:
        await _quote()
    types = {
        _unit_label(call.args[0][0]["content"]): call.kwargs.get("room_type")
        for call in mocks["analyze"].await_args_list
    }
    assert types == {"Bagno": "bagno", "Cucina": "cucina"}


async def test_a_room_is_told_which_items_are_not_for_it():
    with _project() as mocks:
        await _quote()
    calls = _calls_by_room(mocks["analyze"])
    bagno_context, cucina_context = calls["Bagno"][0], calls["Cucina"][0]
    assert "Le voci e i pacchetti da bagno (BAG-*)" in cucina_context
    assert "un lavoro da bagno chiesto qui va in `unmapped_work_requests`" in cucina_context
    assert "da cucina (CUC-*)" not in cucina_context
    assert "Le voci e i pacchetti da cucina (CUC-*)" in bagno_context
    # The bathroom is never given a bathroom example of what does not belong to it.
    assert "da bagno (BAG-*)" not in bagno_context and "lavoro da bagno" not in bagno_context


def test_a_corridor_is_told_both_domains():
    note = quote_tools._domain_note("corridoio")
    assert "Le voci e i pacchetti da bagno (BAG-*) e da cucina (CUC-*)" in note
    assert "un lavoro da bagno o da cucina chiesto qui" in note
    assert quote_tools._domain_note("altro") == ""


async def test_a_bathroom_tile_proposed_for_the_kitchen_is_quoted_by_hand():
    """P0.3 (F-05): the kitchen's paraschizzi came out as BAG-RIV-001 (audit 3 Dec)."""
    tile = _s("BAG-RIV-001", 3).model_copy(update={"ai_reasoning": "Paraschizzi in ceramica"})
    analyses = {**ANALYSES, "Cucina": InsightAnalysis(summary="Cucina", completeness_score=0.9, suggestions=[tile])}
    with _project(analyses=analyses) as mocks:
        await _quote()
    quote = mocks["saved"].await_args.args[2]
    assert "BAG-RIV-001" not in {i.sku for i in quote.items}
    request = mocks["saved"].await_args.args[3]
    assert ("Paraschizzi in ceramica (da valutare)", "cucina1", "client_request") in [
        (m.work, m.room_id, m.origin) for m in request.manual_work
    ]


# ── A chat without rooms: the team's lines (26 Dec 2026) ─────────────────────

_FLAT_HISTORY = [{"role": "user", "content": "Rifaccio tutto, 6 mq. Prepara il preventivo"}]


@contextmanager
def _flat(current: CurrentQuote | None, **analysis: Any):
    engine = AsyncMock(return_value=_bathroom(**analysis))
    with _project(rooms=[], files=[], history=_FLAT_HISTORY, engine=engine, specs={}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)):
        yield mocks


async def _flat_draft() -> list[QuoteItem]:
    with _flat(None) as mocks:
        await _quote()
    return mocks["saved"].await_args.args[2].items


def _team_edit(items: list[QuoteItem], case: str) -> CurrentQuote:
    sku = "BAG-RIV-001"
    line = next(i for i in items if i.sku == sku)

    def edited(**change: Any) -> QuoteItem:
        new = line.model_copy(update={**change, "manual_override": True})
        return new.model_copy(update={"total": line_total(new.qty, new.unit_price)})

    taken_out = {}
    if case == "removed":
        items = [i for i in items if i.sku != sku]
        taken_out = {(None, sku): utc_now() - timedelta(days=1)}
    elif case == "added":
        items = [*items, edited(sku="CUC-TOP-002", qty=2, unit_price=150)]
    else:
        change = {"quantity": {"qty": 30}, "price": {"unit_price": 80}, "both": {"qty": 30, "unit_price": 80}}[case]
        items = [edited(**change) if i.sku == sku else i for i in items]
    return CurrentQuote(items=items, rooms=[], manual_work=[], version=1, taken_out=taken_out)


def _amounts(items: Any) -> list[tuple[str, float, Decimal]]:
    return sorted((i.sku, i.qty, i.total) for i in items)


@pytest.mark.parametrize("case", ["quantity", "price", "both", "added"])
async def test_a_chat_without_rooms_keeps_the_team_s_lines_in_the_draft(case: str) -> None:
    current = _team_edit(await _flat_draft(), case)
    with _flat(current) as mocks:
        await _quote()

    assert _amounts(mocks["saved"].await_args.args[2].items) == _amounts(current.items)


async def test_a_chat_without_rooms_keeps_out_a_removed_line_with_a_check() -> None:
    current = _team_edit(await _flat_draft(), "removed")
    with _flat(current) as mocks:
        await _quote()

    quote, request = mocks["saved"].await_args.args[2:4]
    assert _amounts(quote.items) == _amounts(current.items)
    assert [w.skus for w in request.ai_warnings if w.kind == "taken_out_again"] == [["BAG-RIV-001"]]
