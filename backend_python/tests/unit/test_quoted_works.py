"""New works for a room the quote already prices are added to its works, never put in their
place (src/services/quoted_works.py).

The real case (24 Dec 2026): a bedroom quoted with a new window and the painting. The client
cleared its chat, asked for other works there, and the prepared change had lost the window:
the model reads only the chat, and nobody had asked to take the window out."""
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from src.schemas.assembly_library import Assembly, AssemblyLibrary
from src.schemas.intervention_spec import ClientRequest, PrezzarioLine, RoomInterventionSpec
from src.schemas.quote import ManualWorkItem, QuoteItem, QuoteRoom
from src.schemas.room import RoomSchema
from src.services import assembly_library
from src.services.insight_engine import (
    ConditionSource,
    ElementChoice,
    InsightAnalysis,
    PackageChoice,
    SKUItemSuggestion,
    SpecMeasure,
    WindowSaid,
)
from src.services.intervention_expansion import ExpandedLine, Expansion, ExpansionWarning
from src.services.quote_build import expand_stored_spec, price_book_units
from src.services.quote_carry_over import CurrentQuote
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult
from src.services.quoted_works import _always, add_quoted_works, quoted_works, team_line_checks, team_line_note
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from src.vision.measure_room import PhotoWindow, RoomMeasurements
from tests.unit.test_quote_relay_proposal import RELAYED, WITH_THE_TEAM
from tests.unit.test_room_quote import ROOMS, _earlier_call, _file, _project, _quote, _room, _s, _stored

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")

# The bundled window package, priced by the square metre: read before the fixture below replaces it.
_REAL_WINDOWS = next(a for a in assembly_library.load_library().assemblies if a.id == "ASM-INFISSI")

CAMERA = _room("camera1", "Camera", "camera")
BAGNO = ROOMS[1]
WINDOW, PAINT, FLOOR = "INF-FIN-001", "PIT-001", "PAV-001"

# The window package as it priced the window before L4 (the library now quotes windows by hand):
# these tests are about the quoted works, and need a package with a line for each window.
def _sku(sku: str, unit: str, formula: str, **fields: Any) -> dict[str, Any]:
    return {"sku": sku, "unit": unit, "qty_formula": formula, "note": sku, **fields}


_PRICED_WINDOWS = Assembly.model_validate({
    "id": "ASM-INFISSI", "name": "Sostituzione Finestre / Serramenti", "description": "Infissi prezzati a finestra",
    "triggers": ["finestre"], "questions_required": [],
    "phases": [
        {"phase": "Demolizioni", "skus": [_sku("DEM-004", "cad", "n_finestre")]},
        {"phase": "Opere Murarie", "skus": [_sku("MUR-004", "mq", "n_finestre * 0.5")]},
        {"phase": "Finiture", "skus": [
            _sku(WINDOW, "cad", "n_finestre", conditional="if_pvc", default_choice=True),
            _sku("INF-FIN-002", "cad", "n_finestre", conditional="if_alluminio"),
            _sku(PAINT, "mq", "n_finestre * 1.5"),
        ]},
    ],
    "manual_items": [{"work": "Davanzale e controtelaio", "note": "Da quotare a mano."}],
})


def _use_package(monkeypatch: pytest.MonkeyPatch, package: Assembly) -> None:
    """The bundled library with `package` in the place of its own."""
    library = assembly_library.load_library()
    assert library is not None
    assemblies = [package if a.id == package.id else a for a in library.assemblies]
    monkeypatch.setattr(assembly_library, "_cache", library.model_copy(update={"assemblies": assemblies}))


@pytest.fixture(autouse=True)
def _priced_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_package(monkeypatch, _PRICED_WINDOWS)


# The painting package before L4: its work by hand told it apart from the ceiling, which shares its lines.
_WALLS_WITH_STUCCO = Assembly.model_validate({
    "id": "ASM-PARETI-BIANCHE", "name": "Imbiancatura / Tinteggiatura Pareti", "description": "Pareti",
    "triggers": ["pareti"], "questions_required": [],
    "phases": [{"phase": "Finiture", "skus": [_sku("MUR-005", "mq", "mq_pareti"), _sku(PAINT, "mq", "mq_pareti")]}],
    "manual_items": [{"work": "Stuccatura angoli e cornici", "note": "Da quotare a mano."}],
})


def _line(sku: str, qty: float = 1, room_id: str = "camera1", **fields: Any) -> QuoteItem:
    return QuoteItem(sku=sku, description=f"Voce {sku}", unit="cad", qty=qty, unit_price=100,
                     total=Decimal(100) * Decimal(str(qty)), room_id=room_id, **fields)


def _quoted(*items: QuoteItem, manual: tuple[str, ...] = (), room: RoomSchema = CAMERA) -> CurrentQuote:
    return CurrentQuote(
        items=list(items), rooms=[QuoteRoom(room_id=room.room_id, room_label=room.label, room_type=room.room_type)],
        manual_work=[ManualWorkItem(work=w, room_id=room.room_id, room_label=room.label, origin="package") for w in manual],
        version=11,
    )


# The bedroom of the real quote: painting (38 m² of walls) and one PVC window.
QUOTED = _quoted(_line("MUR-005", 38), _line(PAINT, 39.5), _line("DEM-004"), _line("MUR-004", 0.5), _line(WINDOW),
                 manual=("Stuccatura angoli e cornici", "Davanzale e controtelaio"))
SPEC = _stored(
    packages=[{"assembly_id": "ASM-PARETI-BIANCHE"}, {"assembly_id": "ASM-INFISSI", "conditions": ["if_pvc"]}],
    measures=[{"name": "mq", "value": 13, "source": "confirmed"},
              {"name": "mq_pareti", "value": 38, "source": "confirmed"}],
    windows=[{"kind": "finestra", "count": 1, "size_source": "reserve", "count_source": "declared"}],
)


def _analysis(*packages: str, suggestions: tuple[SKUItemSuggestion, ...] = (), measures: dict[str, float] | None = None,
              dropped: tuple[str, ...] = (), requests: tuple[str, ...] = (),
              choices: dict[str, Any] | None = None, asked: tuple[ClientRequest, ...] = ()) -> InsightAnalysis:
    measures = dict(measures or {})
    count = measures.pop("n_finestre", None)  # the number of windows is not a measure the model gives
    return InsightAnalysis(
        summary="Pavimento nuovo", completeness_score=0.9,
        windows=[] if count is None else [WindowSaid(kind="finestra", count=int(count), width_m=None,
                                                     height_m=None, opening=None)],
        packages=[PackageChoice(assembly_id=p) for p in packages], suggestions=list(suggestions),
        measures=[SpecMeasure(name=n, value=v, source="declared") for n, v in measures.items()],
        dropped_works=list(dropped), unmapped_work_requests=list(requests),
        element_choices=[ElementChoice(element=e, action=a) for e, a in (choices or {}).items()],
        client_requests=list(asked),
    )


NEW_FLOOR = _analysis("ASM-PAVIMENTO", measures={"mq": 13})


@contextmanager
def _asked(analysis: InsightAnalysis, *, relay: bool = True, current: CurrentQuote = QUOTED, spec: Any = SPEC,
           words: str = "In camera rifacciamo anche il pavimento", room: RoomSchema = CAMERA, archived: Any = None,
           others: tuple[RoomSchema, ...] = ()):
    specs = {room.room_id: spec} if spec is not None else {}
    staged = AsyncMock(return_value=RELAYED)
    with _project(rooms=[ROOMS[0], room, *others], files=[_file("f1", room.room_id)], analyses={room.label: analysis}, specs=specs,
                  history=[{"role": "user", "content": words, "room_id": room.room_id,
                            "timestamp": utc_now() + timedelta(hours=1)}]) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=WITH_THE_TEAM if relay else None)), \
         patch.object(quote_tools, "stage_proposal", staged):
        if archived is not None:
            async def load_all(project_id, *, include_archived=False):
                return {room.room_id: archived} if include_archived else {}
            mocks["store"].load_all = AsyncMock(side_effect=load_all)

        def built():
            if relay:
                return staged.await_args.kwargs["proposal"].built
            saved = mocks["saved"].await_args.args
            return type("Built", (), {"quote": saved[2], "manual_work": saved[3].manual_work,
                                      "ai_warnings": saved[3].ai_warnings})
        yield {**mocks, "staged": staged, "built": built}


def _works(built: Any, room_id: str = "camera1") -> dict[str, float]:
    works: dict[str, float] = {}
    for item in built.quote.items:
        if item.room_id == room_id:
            assert item.sku not in works, f"{item.sku} twice"
            works[item.sku] = item.qty
    return works


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
async def test_new_works_are_added_to_the_quoted_ones(relay):
    with _asked(NEW_FLOOR, relay=relay) as mocks:
        await _quote()

    works = _works(mocks["built"]())
    assert works[WINDOW] == 1 and works["DEM-004"] == 1
    assert works["MUR-005"] == 38 and works[PAINT] == 39.5 and works["MUR-004"] == 0.5
    assert works["DEM-002"] == 13 and works[FLOOR] == 13 and works["PAV-006"] == 14.42
    assert {w.work for w in mocks["built"]().manual_work} == {
        "Stuccatura angoli e cornici", "Davanzale e controtelaio"}
    if not relay:  # the card computes from the stored spec: it holds them all
        assert {p.assembly_id for p in mocks["store"].written["camera1"].packages} == {
            "ASM-PAVIMENTO", "ASM-PARETI-BIANCHE", "ASM-INFISSI"}


async def test_a_cleared_room_keeps_the_works_the_team_has():
    """The real case: the clear hides the room's spec, but a quote with the team stays whole (D8)."""
    cleared = CAMERA.model_copy(update={"cleared_at": utc_now()})
    with _asked(NEW_FLOOR, room=cleared, archived=SPEC) as mocks:
        await _quote()

    works = _works(mocks["built"]())
    assert works[WINDOW] == 1 and works["MUR-005"] == 38 and works[FLOOR] == 13


async def test_a_cleared_room_starts_again_in_the_client_draft():
    """D7: what the client cleared is out of the draft."""
    cleared = CAMERA.model_copy(update={"cleared_at": utc_now()})
    with _asked(NEW_FLOOR, relay=False, room=cleared, archived=SPEC) as mocks:
        await _quote()

    assert WINDOW not in _works(mocks["built"]())


async def test_a_work_the_client_takes_out_leaves_and_the_team_is_told():
    analysis = _analysis("ASM-PARETI-BIANCHE", measures={"mq_pareti": 38}, dropped=("ASM-INFISSI",))
    with _asked(analysis, words="Togli la finestra") as mocks:
        await _quote()

    built = mocks["built"]()
    assert _works(built) == {"MUR-005": 38, PAINT: 38}
    assert [w.work for w in built.manual_work] == ["Stuccatura angoli e cornici"]
    assert any(f"Voce {WINDOW} (da 1 a 0)" in w.message for w in built.ai_warnings)


async def test_only_a_removal_keeps_the_other_works():
    """The model names the work to take out and nothing else."""
    with _asked(_analysis(dropped=("ASM-INFISSI",)), words="La finestra la tengo com'è") as mocks:
        await _quote()

    assert _works(mocks["built"]()) == {"MUR-005": 38, PAINT: 38}


async def test_a_replaced_line_leaves_and_the_new_one_comes_in():
    spec = _stored(packages=SPEC.packages, measures=SPEC.measures, extra_items=[{"sku": "PAV-001", "qty": 13}])
    quoted = _quoted(*QUOTED.items, _line("PAV-001", 13))
    analysis = _analysis(suggestions=(_s("PAV-002", 13),), dropped=("PAV-001",))
    with _asked(analysis, spec=spec, current=quoted, words="Al posto del gres voglio il parquet") as mocks:
        await _quote()

    works = _works(mocks["built"]())
    assert works["PAV-002"] == 13 and "PAV-001" not in works and works[WINDOW] == 1


async def test_the_same_work_asked_again_uses_the_new_values():
    with _asked(_analysis("ASM-INFISSI", measures={"n_finestre": 2}), spec=_stored(
        packages=SPEC.packages, windows=SPEC.windows,
        measures=[{"name": "mq_pareti", "value": 38, "source": "declared"}]),
                words="Le finestre sono due") as mocks:
        await _quote()

    works = _works(mocks["built"]())
    assert works[WINDOW] == 2 and works["MUR-005"] == 38


async def test_a_client_measure_wins_over_a_new_estimate():
    analysis = _analysis("ASM-PAVIMENTO", measures={"mq": 13})
    analysis.measures.append(SpecMeasure(name="mq_pareti", value=44, source="estimated"))
    with _asked(analysis, room=CAMERA.model_copy(update={"cleared_at": utc_now()}), archived=SPEC) as mocks:
        await _quote()

    assert _works(mocks["built"]())["MUR-005"] == 38


async def test_a_work_the_team_took_out_does_not_come_back():
    without_window = _quoted(_line("MUR-005", 38), _line(PAINT, 38), manual=("Stuccatura angoli e cornici",))
    with _asked(NEW_FLOOR, current=without_window) as mocks:
        await _quote()

    works = _works(mocks["built"]())
    assert WINDOW not in works and "DEM-004" not in works and works["MUR-005"] == 38


async def test_the_lines_the_team_edited_stay():
    edited = _line(WINDOW, 1, manual_override=True).model_copy(update={"unit_price": Decimal(850), "total": Decimal(850)})
    own = _line("TEAM-1", 2, manual_override=True)
    current = _quoted(*(i for i in QUOTED.items if i.sku != WINDOW), edited, own)
    with _asked(NEW_FLOOR, current=current) as mocks:
        await _quote()

    items = {i.sku: i for i in mocks["built"]().quote.items if i.room_id == "camera1"}
    assert items[WINDOW].unit_price == 850 and items["TEAM-1"].qty == 2 and FLOOR in items


async def test_a_quote_without_a_stored_spec_keeps_its_lines():
    current = _quoted(_line(WINDOW), _line("VOCE-RITIRATA", 3), manual=("Davanzale e controtelaio",))
    with _asked(NEW_FLOOR, current=current, spec=None) as mocks:
        await _quote()

    built = mocks["built"]()
    works = _works(built)
    assert works[WINDOW] == 1 and works[FLOOR] == 13
    # A line the price book no longer has is quoted by hand, never lost.
    assert {"Davanzale e controtelaio", "Voce VOCE-RITIRATA (da valutare)"} <= {w.work for w in built.manual_work}


async def test_a_whole_bathroom_takes_in_the_floor_already_quoted():
    quoted = _quoted(_line("DEM-002", 5), _line("PAV-004", 5), _line(FLOOR, 5.25), manual=("Battiscopa",), room=BAGNO)
    quoted = CurrentQuote(items=[i.model_copy(update={"room_id": "bagno1"}) for i in quoted.items],
                          rooms=quoted.rooms, manual_work=quoted.manual_work, version=1)
    spec = _stored(packages=[{"assembly_id": "ASM-PAVIMENTO"}], measures=[{"name": "mq", "value": 5, "source": "declared"}])
    with _asked(_analysis("ASM-BAGNO-FULL", measures={"mq": 5}), current=quoted, spec=spec, room=BAGNO,
                words="Rifacciamo tutto il bagno") as mocks:
        await _quote()

    assert _works(mocks["built"](), "bagno1")["DEM-002"] == 5  # not 10


async def test_the_floor_of_a_quoted_whole_bathroom_is_not_counted_twice():
    spec = _stored(packages=[{"assembly_id": "ASM-BAGNO-FULL"}], measures=[{"name": "mq", "value": 5, "source": "declared"}])
    quoted = CurrentQuote(items=[_line("DEM-002", 5, "bagno1"), _line("BAG-SAN-001", 1, "bagno1")], rooms=[], manual_work=[], version=1)
    with _asked(_analysis("ASM-PAVIMENTO", suggestions=(_s("BAG-MOB-001", 1),), measures={"mq": 5}), current=quoted, spec=spec,
                room=BAGNO, words="Nel bagno anche il mobile e il pavimento") as mocks:
        await _quote()

    works = _works(mocks["built"](), "bagno1")
    assert works["DEM-002"] == 5 and works["BAG-MOB-001"] == 1
    # The sanitary ware quoted on a retired code is now its fitting, under the new code.
    assert works["BAG-POSA-001"] == 1 and "BAG-SAN-001" not in works


async def test_a_quantity_the_kept_package_hides_reaches_the_team():
    with _asked(_analysis(suggestions=(_s(WINDOW, 3), _s("IMP-EL-001", 2)))) as mocks:
        await _quote()

    built = mocks["built"]()
    assert _works(built)[WINDOW] == 1
    assert any(WINDOW in w.message and "3" in w.message for w in built.ai_warnings)


async def test_the_model_reads_the_quoted_works_and_how_to_take_one_out():
    with _asked(NEW_FLOOR) as mocks:
        await _quote()

    context = mocks["analyze"].await_args.args[0][0]["content"]
    assert "ASM-INFISSI" in context and "Sostituzione Finestre / Serramenti" in context and "dropped_works" in context


async def test_a_new_room_reads_no_quoted_works():
    with _asked(NEW_FLOOR, current=CurrentQuote(items=[], rooms=[], manual_work=[], version=1), spec=None) as mocks:
        await _quote()

    assert "dropped_works" not in mocks["analyze"].await_args.args[0][0]["content"]


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
async def test_a_removal_the_analysis_does_not_name_is_asked(relay):
    """Every quoted work was kept: "ho preparato la modifica" would be false."""
    analysis = _analysis("ASM-PARETI-BIANCHE", measures={"mq_pareti": 38})
    with _asked(analysis, relay=relay, words="Togli la finestra") as mocks:
        reply = await _quote()

    assert "dimmi cosa vuoi cambiare in **Camera**" in reply
    mocks["staged"].assert_not_awaited()
    mocks["saved"].assert_not_awaited()


async def test_a_removal_not_named_next_to_new_works_is_a_check_for_the_team():
    with _asked(NEW_FLOOR, words="Togli la finestra e rifai il pavimento") as mocks:
        await _quote()

    built = mocks["built"]()
    assert FLOOR in _works(built)
    assert any(w.message == quote_tools._REMOVAL_TO_CHECK for w in built.ai_warnings)


# ── The quote decides, not the stored spec ────────────────────────────────────

def _warned(built: Any, *words: str) -> bool:
    return any(all(w in warning.message for w in words) for warning in built.ai_warnings)


async def _proposal(analysis: InsightAnalysis, **chat: Any) -> Any:
    with _asked(analysis, **chat) as mocks:
        await _quote()
        return mocks["built"]()


WINDOW_ONLY = _quoted(_line("DEM-004"), _line("MUR-004", 0.5), _line(WINDOW), _line(PAINT, 1.5),
                      manual=("Davanzale e controtelaio",))
WINDOW_SPEC = _stored(packages=SPEC.packages[1:], measures=SPEC.measures, windows=SPEC.windows)


async def test_the_only_work_of_a_room_can_be_taken_out():
    home = CurrentQuote(items=[*WINDOW_ONLY.items, _line("CUC-TOP-002", 3, "cucina1")],
                        rooms=[*WINDOW_ONLY.rooms, QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina")],
                        manual_work=WINDOW_ONLY.manual_work, version=11)
    built = await _proposal(_analysis(dropped=("ASM-INFISSI",)), current=home, spec=WINDOW_SPEC, others=(ROOMS[2],),
                            words="Togli la finestra")

    assert _works(built) == {} and built.manual_work == []


async def test_a_single_line_adds_to_the_same_line_of_a_new_package():
    """20 m² of painting quoted alone, then a new window with its touch-up."""
    built = await _proposal(_analysis("ASM-INFISSI", measures={"n_finestre": 1}), current=_quoted(_line(PAINT, 20)),
                            spec=_stored(extra_items=[{"sku": PAINT, "qty": 20}]))
    assert _works(built)[PAINT] == 21.5


@pytest.mark.parametrize("taken", [("DEM-004", WINDOW), ("DEM-004",)], ids=["the_window", "one_line"])
async def test_what_the_team_took_out_of_a_package_does_not_come_back(taken):
    """The hand-quoted works stay in the request when the team deletes the lines."""
    current = CurrentQuote(items=[i for i in QUOTED.items if i.sku not in taken], rooms=QUOTED.rooms,
                           manual_work=QUOTED.manual_work, version=11)
    works = _works(await _proposal(NEW_FLOOR, current=current))
    assert not works.keys() & set(taken)
    assert works["MUR-005"] == 38 and works[PAINT] == 39.5 and works[FLOOR] == 13


async def test_a_quantity_hidden_by_a_kept_package_is_not_called_already_quoted():
    with _asked(_analysis(suggestions=(_s(WINDOW, 3),)), words="Le finestre sono 3") as mocks:
        await _quote()
    assert _warned(mocks["built"](), WINDOW, "quantità 3")


async def test_an_element_the_client_keeps_is_a_removal_that_was_read():
    spec = _stored(packages=[{"assembly_id": "ASM-BAGNO-FULL"}, {"assembly_id": "ASM-SOFFITTO"}],
                   measures=[{"name": "mq", "value": 5, "source": "declared"}])
    first = await _proposal(_analysis("ASM-BAGNO-FULL", "ASM-SOFFITTO", measures={"mq": 5}), room=BAGNO, spec=None,
                            current=CurrentQuote(items=[], rooms=[], manual_work=[], version=1), words="Rifacciamo il bagno")
    quoted = CurrentQuote(items=first.quote.items, rooms=first.quote.rooms, manual_work=first.manual_work, version=2)
    built = await _proposal(_analysis("ASM-BAGNO-FULL", measures={"mq": 5}, choices={"box_doccia": "keep"}), room=BAGNO,
                            spec=spec, current=quoted, words="Togli il box doccia, tengo il mio")

    before, after = _works(first, "bagno1"), _works(built, "bagno1")
    # The fitting at a lump sum leaves; the other elements are still to fit, by hand.
    assert "BAG-POSA-001" in before and "BAG-POSA-001" not in after
    assert before.keys() - after.keys() == {"BAG-POSA-001"}
    assert "Posa di Sanitari e Rubinetteria (da valutare)" in {w.work for w in built.manual_work}


async def test_only_an_element_choice_changes_the_quoted_package():
    """"I sanitari li tengo": the model names the choice, not the package."""
    spec = _stored(packages=[{"assembly_id": "ASM-BAGNO-FULL"}], measures=[{"name": "mq", "value": 5, "source": "declared"}])
    first = await _proposal(_analysis("ASM-BAGNO-FULL", measures={"mq": 5}), room=BAGNO, spec=None,
                            current=CurrentQuote(items=[], rooms=[], manual_work=[], version=1), words="Rifacciamo il bagno")
    quoted = CurrentQuote(items=first.quote.items, rooms=first.quote.rooms, manual_work=first.manual_work, version=2)
    built = await _proposal(_analysis(choices={"sanitari": "reuse"}), room=BAGNO, spec=spec, current=quoted,
                            words="I sanitari li tengo, riutilizzate quelli")

    assert "BAG-POSA-001" in _works(first, "bagno1") and "BAG-POSA-001" not in _works(built, "bagno1")
    assert _works(built, "bagno1")["DEM-009"] == 1


async def test_a_line_the_team_edited_leaves_with_its_package():
    """The model names the line: the package does not bring it back at the list price."""
    current = _quoted(*(i for i in QUOTED.items if i.sku != WINDOW), _line(WINDOW, manual_override=True))
    built = await _proposal(_analysis("ASM-PARETI-BIANCHE", measures={"mq_pareti": 38}, dropped=(WINDOW,)),
                            current=current, words="Togli la finestra")
    assert WINDOW not in _works(built)


async def test_a_repeated_package_without_conditions_keeps_the_quoted_ones():
    spec = _stored(packages=[{"assembly_id": "ASM-INFISSI", "conditions": ["if_alluminio"]}], measures=SPEC.measures)
    current = _quoted(_line("DEM-004"), _line("MUR-004", 0.5), _line("INF-FIN-002"), _line(PAINT, 1.5))
    works = _works(await _proposal(_analysis("ASM-INFISSI", "ASM-PAVIMENTO", measures={"mq": 13}), current=current, spec=spec))
    assert works["INF-FIN-002"] == 1 and WINDOW not in works


async def test_a_whole_kitchen_keeps_the_works_by_hand_it_does_not_have():
    cucina = ROOMS[2]
    items = [i.model_copy(update={"room_id": "cucina1"}) for i in
             (_line("MUR-005", 30), _line(PAINT, 30))]
    current = CurrentQuote(items=items, rooms=[], version=1, manual_work=[
        ManualWorkItem(work="Stuccatura angoli e cornici", room_id="cucina1", room_label="Cucina", origin="package")])
    spec = _stored(packages=SPEC.packages[:1], measures=[{"name": "mq_pareti", "value": 30, "source": "declared"}])
    built = await _proposal(_analysis("ASM-CUCINA-FULL", measures={"mq": 10, "mq_pareti": 30, "ml_pensili": 3, "ml_parete": 3}),
                            current=current, spec=spec, room=cucina, words="Rifacciamo tutta la cucina")
    assert "Stuccatura angoli e cornici" in {w.work for w in built.manual_work}
    assert _works(built, "cucina1")[PAINT] == 30


async def test_an_applied_proposal_the_spec_does_not_know_keeps_its_quantities():
    built = await _proposal(NEW_FLOOR, spec=WINDOW_SPEC)
    works = _works(built)
    assert works[PAINT] == 39.5 and works["MUR-005"] == 38 and works[WINDOW] == 1


async def test_the_model_reads_the_quantities_and_a_smaller_one_is_a_check():
    current = _quoted(_line("IMP-EL-001", 4))
    with _asked(_analysis(suggestions=(_s("IMP-EL-001", 2),)), current=current,
                spec=_stored(extra_items=[{"sku": "IMP-EL-001", "qty": 4}])) as mocks:
        await _quote()

    context = mocks["analyze"].await_args.args[0][0]["content"]
    assert "(quantità 4)" in context and "quantità totale nuova" in context
    assert _warned(mocks["built"](), "da 4 a 2")


def _priced_by_hand(room_id: str = "camera1") -> QuoteItem:
    return QuoteItem(sku="PRZ A1.02", description="Sostituzione maniglie porte", unit="cad", qty=3, unit_price=20,
                     total=Decimal(60), room_id=room_id, price_source="Prezzario")


@pytest.mark.parametrize("enabled", [True, False])
async def test_a_prezzario_line_is_kept_and_follows_the_switch(enabled, monkeypatch):
    monkeypatch.setattr(quote_tools.settings, "PREZZARIO_FALLBACK_ENABLED", enabled)
    with patch.object(quote_tools, "price_unmapped", AsyncMock(return_value=[])):
        built = await _proposal(NEW_FLOOR, current=_quoted(_priced_by_hand()), spec=None)

    assert ("PRZ A1.02" in _works(built)) is enabled
    assert ("Sostituzione maniglie porte (da valutare)" in {w.work for w in built.manual_work}) is not enabled


async def test_the_same_article_worded_differently_is_one_work():
    line = PrezzarioLine(work="Cambio delle maniglie", codice="A1.02", unit="cad", unit_price=Decimal(20), qty=3, score=0.9)
    with patch.object(quote_tools, "price_unmapped", AsyncMock(return_value=[line])):
        built = await _proposal(_analysis("ASM-PAVIMENTO", measures={"mq": 13}, requests=("Cambio delle maniglie",)),
                                current=_quoted(_priced_by_hand()), spec=None)
    assert _works(built)["PRZ A1.02"] == 3


async def test_a_package_quoted_by_hand_for_its_room_stays():
    current = _quoted(_line(PAINT, 38), manual=("Rinnovo Bagno Parziale (da valutare)",))
    built = await _proposal(NEW_FLOOR, current=current, spec=_stored(packages=[{"assembly_id": "ASM-BAGNO-LIGHT"}]))
    assert "Rinnovo Bagno Parziale (da valutare)" in {w.work for w in built.manual_work}


async def test_a_home_line_that_goes_away_is_a_check_for_the_team():
    current = CurrentQuote(items=[*QUOTED.items, _line("TERM-CAL-001", 1, "generale")], rooms=QUOTED.rooms,
                           manual_work=QUOTED.manual_work, version=11)
    built = await _proposal(NEW_FLOOR, current=current)
    assert "TERM-CAL-001" in {i.sku for i in built.quote.items} or _warned(built, "TERM-CAL-001")


async def test_the_team_taking_the_quote_meanwhile_is_told_what_a_cleared_room_loses():
    cleared = CAMERA.model_copy(update={"cleared_at": utc_now()})
    with _asked(NEW_FLOOR, relay=False, room=cleared, archived=SPEC) as mocks:
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.WITH_THE_TEAM, "in_review", "PRV-2026-0042", 11)
        await _quote()
        built = mocks["staged"].await_args.kwargs["proposal"].built
    assert _warned(built, WINDOW, "da 1 a 0")


async def test_the_kept_lines_survive_a_second_change_and_the_card():
    """The draft saves them on the spec: the card and the next change add them up the same way."""
    with _asked(_analysis("ASM-INFISSI", measures={"n_finestre": 1}), relay=False, current=_quoted(_line(PAINT, 20)),
                spec=_stored(extra_items=[{"sku": PAINT, "qty": 20}])) as mocks:
        await _quote()
        built, spec = mocks["built"](), mocks["store"].written["camera1"]
    assert RoomInterventionSpec.from_stored(spec.model_dump()) == spec
    quoted = CurrentQuote(items=built.quote.items, rooms=built.quote.rooms, manual_work=built.manual_work, version=2)
    works = _works(await _proposal(NEW_FLOOR, current=quoted, spec=spec, relay=False))
    assert works[PAINT] == 21.5 and works[WINDOW] == 1 and works[FLOOR] == 13


# ── Second review (25 Dec 2026) ───────────────────────────────────────────────

@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
async def test_the_only_work_leaves_and_the_team_line_stays(relay):
    """The team's line made the emptied room look like one the analysis found nothing for."""
    current = CurrentQuote(items=[*WINDOW_ONLY.items, _line("TEAM-1", 2, manual_override=True)],
                           rooms=WINDOW_ONLY.rooms, manual_work=WINDOW_ONLY.manual_work, version=11)
    with _asked(_analysis(dropped=("ASM-INFISSI",)), relay=relay, current=current, spec=WINDOW_SPEC,
                words="Togli la finestra") as mocks:
        await _quote()

    built = mocks["built"]()
    assert _works(built) == {"TEAM-1": 2} and built.manual_work == []
    if not relay:  # or the card's next recalculation would quote the window again
        assert mocks["store"].written["camera1"].packages == []


async def test_a_whole_bathroom_takes_in_a_floor_no_spec_tells_of():
    current = CurrentQuote(items=[_line(s, q, "bagno1") for s, q in (("DEM-002", 5), ("PAV-004", 5), (FLOOR, 5.25))],
                           rooms=[], manual_work=[], version=1)
    built = await _proposal(_analysis("ASM-BAGNO-FULL", measures={"mq": 5}), current=current, spec=None, room=BAGNO,
                            words="Rifacciamo tutto il bagno")
    works = _works(built, "bagno1")
    assert (works["DEM-002"], works["PAV-004"], works[FLOOR]) == (5, 5, 5.25)


# A quote no spec tells of: walls (38 m²) and one window.
NO_SPEC = _quoted(_line("MUR-005", 38), _line(PAINT, 39.5), _line("DEM-004"), _line("MUR-004", 0.5), _line(WINDOW))


@pytest.mark.parametrize("windows,paint", [(1, 39.5), (2, 41)])
async def test_a_package_asked_again_takes_only_its_part_of_a_shared_line(windows, paint):
    built = await _proposal(_analysis("ASM-INFISSI", measures={"n_finestre": windows}), current=NO_SPEC, spec=None,
                            words="La finestra con il doppio vetro")
    assert _works(built) == {"MUR-005": 38, PAINT: paint, "DEM-004": windows, "MUR-004": windows / 2, WINDOW: windows}


async def test_a_package_asked_again_is_not_doubled_when_the_team_took_out_a_line():
    current = _quoted(_line("DEM-004"), _line(WINDOW), _line(PAINT, 1.5))
    works = _works(await _proposal(_analysis("ASM-INFISSI", "ASM-PAVIMENTO", measures={"n_finestre": 1, "mq": 13}),
                                   current=current, spec=None))
    assert (works["DEM-004"], works[WINDOW], works[PAINT]) == (1, 1, 1.5)


async def test_a_smaller_floor_replaces_the_quoted_one():
    current = _quoted(_line("DEM-002", 6), _line("PAV-004", 6), _line(FLOOR, 6))
    works = _works(await _proposal(_analysis("ASM-PAVIMENTO", measures={"mq": 5}), current=current, spec=None,
                                   words="Il pavimento è di 5 metri"))
    assert (works["DEM-002"], works["PAV-004"], works[FLOOR]) == (5, 5, 5)


async def test_the_walls_asked_again_keep_the_touch_up_of_the_window():
    works = _works(await _proposal(_analysis("ASM-PARETI-BIANCHE", measures={"mq_pareti": 30}), current=NO_SPEC, spec=None,
                                   words="Le pareti sono 30 metri"))
    assert works["MUR-005"] == 30 and works[PAINT] == 31.5 and works[WINDOW] == 1


async def test_a_new_ceiling_adds_to_the_quoted_walls(monkeypatch: pytest.MonkeyPatch):
    _use_package(monkeypatch, _WALLS_WITH_STUCCO)
    current = _quoted(_line("MUR-005", 38), _line(PAINT, 38), manual=("Stuccatura angoli e cornici",))
    works = _works(await _proposal(_analysis("ASM-SOFFITTO", measures={"mq": 13}), current=current, spec=None,
                                   words="Anche il soffitto"))
    assert works["MUR-005"] == 51 and works[PAINT] == 51


async def test_new_walls_leave_the_works_of_a_whole_bathroom():
    first = await _proposal(_analysis("ASM-BAGNO-FULL", measures={"mq": 5}), room=BAGNO, spec=None,
                            current=CurrentQuote(items=[], rooms=[], manual_work=[], version=1), words="Rifacciamo il bagno")
    quoted = CurrentQuote(items=first.quote.items, rooms=first.quote.rooms, manual_work=first.manual_work, version=2)
    built = await _proposal(_analysis("ASM-PARETI-BIANCHE", measures={"mq_pareti": 10}), room=BAGNO, spec=None,
                            current=quoted, words="Nel bagno anche la pittura")
    before, after = _works(first, "bagno1"), _works(built, "bagno1")
    assert after == before | {"MUR-005": 10, PAINT: 10}


PANEL = "IMP-EL-002"
PANEL_SPEC = _stored(extra_items=[{"sku": PAINT, "qty": 20}, {"sku": PANEL, "qty": 1}])


def _with_panel(*others: QuoteItem, **fields: Any) -> CurrentQuote:
    return CurrentQuote(items=[_line(PAINT, 20), _line(PANEL, 1, "generale", **fields), *others],
                        rooms=[*QUOTED.rooms, QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina")],
                        manual_work=[], version=1)


@pytest.mark.parametrize("current", [
    _with_panel(), _with_panel(_line("CUC-TOP-002", 3, "cucina1")), _with_panel(manual_override=True),
], ids=["alone", "beside_a_room_no_spec_tells_of", "edited_by_the_team"])
async def test_a_home_line_of_the_room_can_be_taken_out(current):
    with _asked(_analysis(dropped=(PANEL,)), current=current, spec=PANEL_SPEC, others=(ROOMS[2],),
                words="Togli il quadro elettrico nuovo") as mocks:
        await _quote()

    built = mocks["built"]()
    assert f"- {PANEL}: " in mocks["analyze"].await_args_list[0].args[0][0]["content"]
    assert PANEL not in {i.sku for i in built.quote.items} and _works(built)[PAINT] == 20
    assert _warned(built, PANEL)


async def test_a_home_line_the_team_edited_is_not_doubled():
    built = await _proposal(NEW_FLOOR, current=_with_panel(manual_override=True), spec=PANEL_SPEC)
    assert [i.qty for i in built.quote.items if i.sku == PANEL] == [1]


async def test_a_quoted_floor_does_not_ask_its_measure_for_another_work():
    current = _quoted(_line("DEM-002", 13), _line("PAV-004", 13), _line(FLOOR, 13.65))
    current.items.append(_line("SMAL-001", 1, "generale"))
    built = await _proposal(_analysis(suggestions=(_s("IMP-EL-001", 2),)), current=current, spec=None,
                            words="Aggiungi due prese")
    assert _works(built) == {"DEM-002": 13, "PAV-004": 13, FLOOR: 13.65, "IMP-EL-001": 2}
    assert [i.qty for i in built.quote.items if i.sku == "SMAL-001"] == [1]


async def test_a_line_the_team_added_stays_beside_the_same_quoted_one():
    current = _quoted(_line(PAINT, 39.5), _line(PAINT, 10, manual_override=True))
    built = await _proposal(NEW_FLOOR, current=current, spec=None)
    assert sorted(i.qty for i in built.quote.items if i.sku == PAINT) == [10, 39.5]


# ── The client's requests (S4.2) ──────────────────────────────────────────────

DRAINS = ClientRequest(intent="do_not_touch", element="scarichi", words="non spostare gli scarichi")
KEEP_DOORS = ClientRequest(intent="keep", element="porte", words="le porte restano")
PAINTING = ClientRequest(intent="do", element="pareti", words="dipingere le pareti")
NEW_FLOOR_ASKED = ClientRequest(intent="do", element="pavimento", words="rifacciamo anche il pavimento")
SPEC_ASKED = SPEC.model_copy(update={"client_requests": [DRAINS, PAINTING]})
WITH_KITCHEN = CurrentQuote(
    items=[*WINDOW_ONLY.items, _line("CUC-TOP-002", 3, "cucina1")],
    rooms=[*WINDOW_ONLY.rooms, QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina")],
    manual_work=WINDOW_ONLY.manual_work, version=11,
)


async def test_quoted_works_keep_the_requests():
    """The quoted works join the analysis: what the client asked goes with them."""
    analysis = NEW_FLOOR.model_copy(update={"client_requests": [NEW_FLOOR_ASKED]})
    with _asked(analysis, relay=False, spec=SPEC_ASKED) as mocks:
        await _quote()

    spec = mocks["store"].written["camera1"]
    assert "ASM-INFISSI" in {p.assembly_id for p in spec.packages}
    assert spec.client_requests == [DRAINS, NEW_FLOOR_ASKED]


async def test_a_constraint_alone_is_added_to_a_priced_room():
    """No work in the analysis: the spec is not saved, or the card would lose its works. The limit is."""
    with _asked(_analysis(asked=(KEEP_DOORS, NEW_FLOOR_ASKED)), relay=False, spec=SPEC_ASKED,
                words="Le porte restano") as mocks:
        reply = await _quote()

    assert "già nel preventivo" in reply
    mocks["saved"].assert_not_awaited()
    assert mocks["store"].written == {
        "camera1": SPEC.model_copy(update={"client_requests": [KEEP_DOORS, DRAINS, PAINTING]})}


async def test_a_constraint_with_the_team_changes_only_the_register():
    asked = NEW_FLOOR.model_copy(update={"client_requests": [KEEP_DOORS, NEW_FLOOR_ASKED]})
    with _asked(NEW_FLOOR, spec=SPEC_ASKED) as mocks:
        await _quote()
        assert mocks["store"].written == {}  # nothing new to remember: nothing written
        without = mocks["built"]()
    with _asked(asked, spec=SPEC_ASKED) as mocks:
        reply = await _quote()
        built = mocks["built"]()

    assert "Ho preparato la modifica" in reply
    mocks["saved"].assert_not_awaited()
    assert (built.quote.items, built.manual_work) == (without.quote.items, without.manual_work)
    assert mocks["store"].written == {
        "camera1": SPEC.model_copy(update={"client_requests": [KEEP_DOORS, DRAINS, PAINTING]})}


async def test_a_cleared_room_is_not_reopened_by_a_constraint():
    """The write finds no active spec: the room the client cleared stays archived."""
    cleared = CAMERA.model_copy(update={"cleared_at": utc_now()})
    asked = NEW_FLOOR.model_copy(update={"client_requests": [KEEP_DOORS]})
    with _asked(asked, room=cleared, spec=None, archived=SPEC_ASKED) as mocks:
        reply = await _quote()
    assert "Ho preparato la modifica" in reply
    assert mocks["store"].written == {}

    # Cleared while the analysis was running.
    with _asked(asked, spec=SPEC_ASKED) as mocks:
        mocks["store"].update.side_effect = lambda _project, _key, change: change(None)
        reply = await _quote()
    assert "Ho preparato la modifica" in reply


async def test_a_room_left_without_works_keeps_the_limits():
    """"Non cambiate la finestra, resta quella": its only work leaves, the room does not."""
    keep_window = ClientRequest(intent="keep", element="infissi", words="tenete la finestra che c'è")
    spec = WINDOW_SPEC.model_copy(update={"client_requests": [DRAINS]})
    with _asked(_analysis(dropped=("ASM-INFISSI",), asked=(keep_window,)), relay=False, current=WITH_KITCHEN,
                spec=spec, others=(ROOMS[2],), words="Togli la finestra, tenete quella che c'è") as mocks:
        await _quote()

    written = mocks["store"].written["camera1"]
    assert written.packages == []
    assert written.client_requests == [keep_window, DRAINS]


@pytest.mark.parametrize("words, dropped", [
    ("Togli la camera", ()), ("Toglila", ()), ("Toglila", ("ASM-INFISSI",)),  # the analysis may name its works
])
async def test_a_room_taken_out_whole_loses_its_limits(words, dropped):
    spec = WINDOW_SPEC.model_copy(update={"client_requests": [DRAINS]})
    with _asked(_analysis(dropped=dropped, asked=(KEEP_DOORS,)), relay=False, current=WITH_KITCHEN, spec=spec,
                others=(ROOMS[2],), words=words) as mocks:
        reply = await _quote()

    assert reply.startswith("Ho tolto **Camera**")
    assert mocks["store"].written["camera1"].client_requests == []


# ── The draft against the client's requests (S4.3) ────────────────────────────

FLOOR_STAYS = ClientRequest(intent="keep", element="pavimento", words="il pavimento resta")


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
async def test_a_limit_said_earlier_is_checked_on_a_new_analysis(relay):
    """The new analysis forgets the limit: the register does not, whether the spec is saved or not."""
    with _asked(NEW_FLOOR, relay=relay, spec=SPEC.model_copy(update={"client_requests": [FLOOR_STAYS]})) as mocks:
        await _quote()

    [warning] = [w for w in mocks["built"]().ai_warnings if w.kind == "constraint_violated"]
    assert warning.room_id == "camera1" and "il pavimento resta" in warning.message
    assert {"DEM-002", FLOOR} <= set(warning.skus)


async def test_a_relay_proposal_carries_the_warnings():
    niche = ClientRequest(intent="do", element="altro", words="una nicchia nel muro")
    built = await _proposal(NEW_FLOOR.model_copy(update={"client_requests": [NEW_FLOOR_ASKED, niche]}))
    [warning] = [w for w in built.ai_warnings if w.kind == "request_unplaced"]
    assert "una nicchia nel muro" in warning.message and "pavimento" not in warning.message


async def test_a_room_taken_out_has_no_warnings():
    spec = WINDOW_SPEC.model_copy(update={"client_requests": [KEEP_DOORS]})
    mirror = ClientRequest(intent="keep", element="altro", words="lo specchio resta")
    with _asked(_analysis(asked=(mirror,)), relay=False, current=WITH_KITCHEN, spec=spec, others=(ROOMS[2],),
                words="Togli la camera") as mocks:
        await _quote()

    assert [w for w in mocks["built"]().ai_warnings if w.room_id == "camera1"] == []


async def test_a_limit_said_after_the_card_choice_is_checked_on_a_new_analysis():
    keep = ClientRequest(intent="keep", element="pavimento", words="il pavimento resta")
    spec = _stored(
        packages=[{"assembly_id": "ASM-CUCINA-FULL"}],
        element_choices=[{"element": "pavimento", "action": "replace", "confirmed": True}],
    )
    kitchen = _analysis("ASM-CUCINA-FULL", asked=(keep,), measures={"mq": 10, "mq_pareti": 30, "ml_pensili": 3})
    with _asked(kitchen, relay=False, current=None, spec=spec, room=ROOMS[2], words="Rifacciamo la cucina") as mocks:
        await _quote()

    built = mocks["built"]()
    assert FLOOR in _works(built, "cucina1")  # the card's choice changes only from the card
    [warning] = [w for w in built.ai_warnings if w.kind == "constraint_violated"]
    assert FLOOR in warning.skus


# ── The drain the client does not want moved ──────────────────────────────────

MOVED_DRAIN = "IMP-ID-003"
WHOLE_BATH = _analysis("ASM-BAGNO-FULL", measures={"mq": 6, "mq_pareti": 20}, suggestions=(_s(MOVED_DRAIN, 1),),
                       asked=(DRAINS,))


def _about_the_drain(built: Any) -> list[str]:
    return [w.kind for w in built.ai_warnings if MOVED_DRAIN in w.skus]


async def test_the_first_draft_leaves_the_drain_where_the_client_wants_it():
    with _asked(WHOLE_BATH, relay=False, current=None, spec=None, room=BAGNO, words="Rifacciamo il bagno") as mocks:
        await _quote()

    built = mocks["built"]()
    assert MOVED_DRAIN not in _works(built, "bagno1") and "BAG-RIV-001" in _works(built, "bagno1")
    assert _about_the_drain(built) == ["constraint_applied"]
    # The spec keeps it: the next recalculation finds it, and says it again.
    assert [i.sku for i in mocks["store"].written["bagno1"].extra_items] == [MOVED_DRAIN]


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
@pytest.mark.parametrize("edited", [False, True], ids=["quoted", "edited_by_the_team"])
@pytest.mark.parametrize("repeated", [False, True], ids=["left_out", "repeated"])
async def test_a_quoted_drain_stays_whatever_the_new_analysis_says(relay, edited, repeated):
    quoted = _quoted(*QUOTED.items, _line(MOVED_DRAIN, manual_override=edited))
    analysis = _analysis("ASM-PAVIMENTO", measures={"mq": 13}, asked=(DRAINS,),
                         suggestions=(_s(MOVED_DRAIN, 1),) if repeated else ())
    # A room of any type: the drain is quoted there already.
    with _asked(analysis, relay=relay, current=quoted, room=CAMERA.model_copy(update={"room_type": "bagno"})) as mocks:
        await _quote()

    built = mocks["built"]()
    assert _works(built)[MOVED_DRAIN] == 1
    assert "constraint_applied" not in _about_the_drain(built)


async def test_a_quote_that_cannot_be_read_keeps_the_drain():
    with _asked(WHOLE_BATH, relay=True, current=None, spec=None, room=BAGNO, words="Rifacciamo il bagno") as mocks:
        await _quote()

    built = mocks["built"]()
    assert MOVED_DRAIN in _works(built, "bagno1")
    assert _about_the_drain(built) == ["constraint_violated"]


async def test_the_team_hears_of_a_drain_taken_out_of_a_proposal():
    """The client may have changed idea and the analysis missed it: never "già nel preventivo"."""
    bath = _quoted(_line("IMP-ID-004", room_id="bagno1"), room=BAGNO)
    spec = _stored(packages=[], extra_items=[{"sku": "IMP-ID-004", "qty": 1}])
    spec = spec.model_copy(update={"client_requests": [DRAINS]})
    with _asked(_analysis(suggestions=(_s(MOVED_DRAIN, 1),)), current=bath, spec=spec, room=BAGNO,
                words="Il lavandino lo vorrei sull'altra parete") as mocks:
        reply = await _quote()

    assert "già nel preventivo" not in reply
    built = mocks["built"]()
    assert _works(built, "bagno1") == {"IMP-ID-004": 1}
    assert _about_the_drain(built) == ["constraint_applied"]


@pytest.mark.parametrize("when", ["specs_at_save", "specs_at_draft"])
async def test_the_drain_stays_out_when_the_card_is_confirmed_during_the_analysis(when):
    """The lines are computed again from the confirmed measure: checked in the same way."""
    meanwhile = {"bagno1": _stored(measures=[{"name": "mq", "value": 9, "source": "confirmed"}],
                                   client_requests=[DRAINS], extra_items=[{"sku": MOVED_DRAIN, "qty": 1}])}
    with _project(rooms=ROOMS[:2], files=[_file("f1", "bagno1")], analyses={"Bagno": WHOLE_BATH},
                  history=[{"role": "user", "content": "Rifacciamo il bagno", "room_id": "bagno1"}],
                  **{when: meanwhile}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=None)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=None)):
        await _quote()

    quote, request = mocks["saved"].await_args.args[2:4]
    lines = {i.sku: i.qty for i in quote.items if i.room_id == "bagno1"}
    assert lines["DEM-002"] == 9 and MOVED_DRAIN not in lines
    assert _about_the_drain(request) == ["constraint_applied"]


async def test_the_drain_stays_out_when_the_quote_goes_back_to_the_client():
    """No proposal any more: the lines come from the spec saved now."""
    bath = _quoted(_line("IMP-ID-004", room_id="bagno1"), room=BAGNO)
    with _asked(WHOLE_BATH, current=bath, spec=_stored(), room=BAGNO, words="Rifacciamo il bagno") as mocks:
        mocks["staged"].return_value = None
        await _quote()

    quote, request = mocks["saved"].await_args.args[2:4]
    assert MOVED_DRAIN not in {i.sku for i in quote.items}
    assert _about_the_drain(request) == ["constraint_applied"]


async def test_a_chat_without_rooms_leaves_the_drain_out_too():
    with _project(rooms=ROOMS[:1], files=[], history=[{"role": "user", "content": "Rifacciamo il bagno"}],
                  engine=AsyncMock(return_value=WHOLE_BATH)) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=None)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=None)):
        await _quote()

    quote, request = mocks["saved"].await_args.args[2:4]
    assert "BAG-RIV-001" in {i.sku for i in quote.items} and MOVED_DRAIN not in {i.sku for i in quote.items}
    assert _about_the_drain(request) == ["constraint_applied"]


async def test_a_room_left_with_nothing_does_not_stop_the_quote_of_the_home():
    """Its only proposed work was the drain: no work to quote there, not a failed analysis."""
    only_drain = _analysis(suggestions=(_s(MOVED_DRAIN, 1),), asked=(DRAINS,))
    kitchen = _analysis(suggestions=(_s("CUC-TOP-002", 3),))
    with _project(rooms=ROOMS[:3], analyses={"Bagno": only_drain, "Cucina": kitchen}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=None)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=None)):
        await _quote()

    quote, request = mocks["saved"].await_args.args[2:4]
    assert [(i.room_id, i.sku) for i in quote.items] == [("cucina1", "CUC-TOP-002")]
    assert [w.room_id for w in request.ai_warnings if w.kind == "constraint_applied"] == ["bagno1"]


async def test_the_team_hears_of_the_drain_of_a_room_left_out():
    """A room nobody talked about since the last call, with no work but the drain: left out
    with a note to the client, while the technician still reads what was taken out."""
    only_drain = _analysis(suggestions=(_s(MOVED_DRAIN, 1),), asked=(DRAINS,))
    kitchen = _analysis(suggestions=(_s("CUC-TOP-002", 3),))
    history = [{"id": "u1", "role": "user", "content": "Rifacciamo il bagno", "room_id": "bagno1"}, *_earlier_call("ok"),
               {"id": "u2", "role": "user", "content": "In cucina un top in quarzo", "room_id": "cucina1"}]
    with _project(rooms=ROOMS[:3], history=history, analyses={"Bagno": only_drain, "Cucina": kitchen}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=None)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=None)):
        reply = await _quote()

    assert "**Bagno**: non ho lavori da quotare" in reply
    [warning] = [w for w in mocks["saved"].await_args.args[3].ai_warnings if w.kind == "constraint_applied"]
    assert (warning.room_id, warning.room_label, warning.skus) == ("bagno1", "Bagno", [MOVED_DRAIN])


# ── The technician's lines when the card recalculates (no analysis) ───────────


def _expansion(*lines: tuple[str, str], warnings: tuple[str, ...] = ()) -> Expansion:
    return Expansion(
        lines=[ExpandedLine(sku=sku, qty=Decimal(qty), reasoning="", origin="package") for sku, qty in lines],
        warnings=[ExpansionWarning("admin_check", message) for message in warnings],
    )


@pytest.mark.parametrize("items, computed, unchosen, flagged", [
    pytest.param((_line(PAINT, 30, manual_override=True),), ((PAINT, "38"),), ((PAINT, "38"),), True, id="other_quantity"),
    pytest.param((_line(PAINT, 30, manual_override=True),), (), ((PAINT, "30"),), True, id="element_kept_by_the_client"),
    pytest.param((_line(PAINT, 38, manual_override=True),), ((PAINT, "38"),), ((PAINT, "38"),), False, id="only_the_price"),
    pytest.param((_line("TEAM-1", 2, manual_override=True),), ((PAINT, "38"),), ((PAINT, "38"),), False, id="only_the_team_has_it"),
    pytest.param((_line(PAINT, 38), _line(PAINT, 5, manual_override=True)), ((PAINT, "38"),), ((PAINT, "38"),), False,
                 id="beside_a_computed_line"),
    pytest.param((_line(PAINT, 38), _line(PAINT, 5, manual_override=True)), (), ((PAINT, "38"),), True,
                 id="beside_a_line_the_client_no_longer_wants"),
    pytest.param((_line(PAINT, 20, manual_override=True), _line(PAINT, 18, manual_override=True)), ((PAINT, "38"),),
                 ((PAINT, "38"),), False, id="split_in_two_same_total"),
    pytest.param((_line(PAINT, 20, manual_override=True), _line(PAINT, 10, manual_override=True)), ((PAINT, "38"),),
                 ((PAINT, "38"),), True, id="split_in_two_other_total"),
    pytest.param((_line(PAINT, 30, "bagno1", manual_override=True),), ((PAINT, "38"),), ((PAINT, "38"),), False,
                 id="another_room"),
])
def test_team_line_checks_only_where_the_calculation_differs(items, computed, unchosen, flagged):
    checks = team_line_checks(_quoted(*items), "camera1", _expansion(*computed), _expansion(*unchosen))
    assert [(c.kind, c.message, c.skus) for c in checks] == (
        [("admin_check", team_line_note(PAINT), (PAINT,))] if flagged else []
    )


def test_a_team_line_check_is_not_said_twice():
    """The last analysis left the same check in the spec."""
    said = _expansion((PAINT, "38"), warnings=(team_line_note(PAINT),))
    assert team_line_checks(_quoted(_line(PAINT, 30, manual_override=True)), "camera1", said, said) == []


def test_a_line_a_condition_or_a_reuse_decides_is_not_always_given() -> None:
    """What tells a package without its spec (L4, A2): only the lines it gives in every case."""
    line = {"unit": "cad", "qty_formula": "1", "note": "n"}
    package = Assembly.model_validate({
        "id": "ASM-T", "name": "Prova", "description": "t", "triggers": ["t"], "questions_required": [],
        "phases": [{"phase": "Lavori", "skus": [
            {**line, "sku": "FISSA"}, {**line, "sku": "SALVO", "unless": ["if_x"]}, {**line, "sku": "RIUSO"},
        ]}],
        "elements": [{"element": "sanitari", "label": "Sanitari", "supply_skus": ["FISSA"], "reuse_skus": ["RIUSO"],
                      "reuse_work": "Rimontaggio"}],
    })
    assert _always(package, project_wide=()) == {"FISSA"}


def test_the_default_choice_of_a_package_tells_it_is_there() -> None:
    """A line given when the client says nothing is a sign of the package, unlike the other choices."""
    line = {"unit": "cad", "qty_formula": "1", "note": "n"}
    package = Assembly.model_validate({
        "id": "ASM-T", "name": "Prova", "description": "t", "triggers": ["t"], "questions_required": [],
        "phases": [{"phase": "Lavori", "skus": [
            {**line, "sku": "SOLITA", "conditional": "if_a", "default_choice": True, "unless": ["if_x"]},
            {**line, "sku": "ALTRA", "conditional": "if_b"},
        ]}],
    })
    assert _always(package, project_wide=()) == {"SOLITA"}


def test_a_work_by_hand_leaves_with_its_package() -> None:
    library = AssemblyLibrary.model_validate({
        "version": "t", "description": "t",
        "dependency_rules": [{"rule": "mano", "triggers_sku": ["INF-POR-002"], "by_hand": True}],
        "assemblies": [{
            "id": "ASM-PORTE", "name": "Porte", "description": "t", "triggers": ["t"], "questions_required": [],
            "phases": [{"phase": "Lavori", "skus": [
                {"sku": "INF-POR-002", "unit": "cad", "qty_formula": "n_porte", "note": "Porta scorrevole"},
                {"sku": "DEM-005", "unit": "cad", "qty_formula": "n_porte", "note": "n"},
            ]}],
        }],
    })
    spec = _stored(
        packages=[{"assembly_id": "ASM-PORTE"}], measures=[{"name": "n_porte", "value": 2, "source": "confirmed"}]
    )
    units = price_book_units()
    current = _quoted(_line("DEM-005", 2), manual=("Porta scorrevole (INF-POR-002) (da valutare)",))
    quoted = quoted_works(
        current, "camera1", spec, lambda s: expand_stored_spec(s, library, units), units, use_prezzario=False
    )

    merged = add_quoted_works(_analysis(dropped=("ASM-PORTE",)), quoted, library, {}, lambda _: [])

    assert merged is not None and merged.analysis.unmapped_work_requests == []


# ── Review of L4: a package asked again, after the library changed its lines ──

_EMPTY = CurrentQuote(items=[], rooms=[], manual_work=[], version=1)
_CUCINA = _room("cucina1", "Cucina", "cucina")
_BATH_MEASURES = {"mq": 6, "ml_perimetro": 10, "h_rivestimento": 2.1}


def _declared(package: str, measures: dict[str, float]) -> RoomInterventionSpec:
    return _stored(
        packages=[{"assembly_id": package}],
        measures=[{"name": n, "value": v, "source": "declared"} for n, v in measures.items()],
    )


async def _quoted_by_us(analysis: InsightAnalysis, room: RoomSchema) -> CurrentQuote:
    first = await _proposal(analysis, room=room, spec=None, current=_EMPTY, words="Rifacciamo la stanza")
    return CurrentQuote(items=first.quote.items, rooms=first.quote.rooms, manual_work=first.manual_work, version=2)


def _client_said(words: str, *conditions: str) -> list[ConditionSource]:
    return [ConditionSource(condition=c, source="client", words=words) for c in conditions]


def _with_conditions(analysis: InsightAnalysis, *conditions: str, words: str) -> InsightAnalysis:
    """The first package with `conditions`, said by the client with `words`."""
    package = analysis.packages[0].model_copy(update={
        "conditions": list(conditions), "condition_sources": _client_said(words, *conditions),
    })
    return analysis.model_copy(update={"packages": [package]})


@pytest.mark.parametrize(("package", "room", "measures"), [
    ("ASM-BAGNO-FULL", BAGNO, _BATH_MEASURES),
    ("ASM-CUCINA-FULL", _CUCINA, {"mq": 12, "ml_pensili": 4}),
], ids=["bathroom", "kitchen"])
async def test_the_floor_asked_again_in_a_whole_room_is_not_added(package, room, measures):
    current = await _quoted_by_us(_analysis(package, measures=measures), room)

    built = await _proposal(_analysis("ASM-PAVIMENTO", measures={"mq": measures["mq"]}), room=room,
                            spec=_declared(package, measures), current=current, words="Il pavimento in gres")

    assert _works(built, room.room_id) == {i.sku: i.qty for i in current.items if i.room_id == room.room_id}
    assert any("è già compreso in" in w.message for w in built.ai_warnings)


async def test_a_new_material_replaces_a_floor_no_spec_tells_of():
    current = await _quoted_by_us(_analysis("ASM-PAVIMENTO", measures={"mq": 12}), CAMERA)
    parquet = _with_conditions(_analysis("ASM-PAVIMENTO", measures={"mq": 12}), "if_parquet", words="il parquet")

    works = _works(await _proposal(parquet, current=current, spec=None, words="Meglio il parquet"))

    assert works.keys() == {"DEM-002", "PAV-004", "PAV-002"}
    assert works["PAV-002"] == 12


async def test_a_ceiling_adds_to_walls_whose_spec_the_quote_no_longer_matches():
    current = _quoted(_line("MUR-005", 38), _line(PAINT, 38))

    works = _works(await _proposal(
        _analysis("ASM-SOFFITTO", measures={"mq": 13}), current=current,
        spec=_declared("ASM-PARETI-BIANCHE", {"mq_pareti": 40}), words="Anche il soffitto",
    ))

    assert (works["MUR-005"], works[PAINT]) == (51, 51)


@pytest.mark.parametrize("walls", [37, 40])
async def test_walls_only_painted_and_asked_again_are_not_painted_twice(walls):
    again = _with_conditions(_analysis("ASM-PARETI-BIANCHE", measures={"mq_pareti": walls}), "if_solo_pittura", words="Le pareti")

    works = _works(await _proposal(again, current=_quoted(_line(PAINT, 37)), spec=None, words="Le pareti"))

    assert works == {PAINT: walls}


@pytest.mark.parametrize("repeated", [True, False], ids=["asked_again", "kept"])
async def test_walls_read_from_the_photo_stay_marked_in_the_quote(repeated):
    """The stored conditions come back into the new request: with them, where they came from."""
    walls = {"assembly_id": "ASM-PARETI-BIANCHE", "conditions": ["if_rasatura_zl"], "from_photo": ["if_rasatura_zl"]}
    stored = _stored(packages=[walls], measures=[{"name": "mq_pareti", "value": 40, "source": "declared"}])
    current = _quoted(_line("MUR-008", 40), _line(PAINT, 40))
    analysis = (
        _analysis("ASM-PARETI-BIANCHE", measures={"mq_pareti": 40}) if repeated
        else _analysis("ASM-SOFFITTO", measures={"mq": 13})
    )

    built = await _proposal(analysis, current=current, spec=stored, words="Anche il soffitto")

    assert "MUR-008" in _works(built)
    assert any("ricavato dalla foto" in w.message for w in built.ai_warnings)


@pytest.mark.parametrize("stored", [True, False], ids=["with_spec", "without_spec"])
async def test_a_whole_bathroom_takes_the_hand_works_of_the_light_one(stored):
    current = await _quoted_by_us(_analysis("ASM-BAGNO-LIGHT", measures=_BATH_MEASURES), BAGNO)

    built = await _proposal(
        _analysis("ASM-BAGNO-FULL", measures=_BATH_MEASURES), room=BAGNO, current=current,
        spec=_declared("ASM-BAGNO-LIGHT", _BATH_MEASURES) if stored else None, words="Rifacciamo tutto il bagno",
    )

    assert "BAG-POSA-001" in _works(built, "bagno1")
    assert not {w.work for w in built.manual_work} & {"Rimozione, posa e allacci dei sanitari", "Posa della rubinetteria"}


# ── Windows priced by the square metre (L5) ──────────────────────────────────


@pytest.fixture
def real_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_package(monkeypatch, _REAL_WINDOWS)


_ROW = {"kind": "finestra", "count": 2, "width_m": 1.2, "height_m": 1.4, "opening": "battente",
        "size_source": "declared", "count_source": "declared"}


def _new_windows() -> CurrentQuote:
    return _quoted(_line("INF-FIN-003", 3.36), _line("INF-CTR-001", 2), _line("MUR-004", 1), _line(PAINT, 3))


def _new_windows_spec(*conditions: str) -> RoomInterventionSpec:
    return _stored(packages=[{"assembly_id": "ASM-INFISSI", "conditions": list(conditions)}], windows=[_ROW])


async def test_new_window_sizes_recompute_the_quoted_package(real_windows):
    """The client says three windows now, without asking for any new work."""
    analysis = _analysis().model_copy(update={"windows": [WindowSaid(
        kind="finestra", count=3, width_m=1.2, height_m=1.4, opening="battente",
    )]})

    built = await _proposal(analysis, current=_new_windows(), spec=_new_windows_spec("if_pvc"),
                            words="Le finestre sono 3")

    works = _works(built)
    assert (works["INF-FIN-003"], works["INF-CTR-001"], works[PAINT]) == (5.04, 3, 4.5)


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "draft"])
async def test_a_chat_against_the_card_s_windows_reaches_the_team(real_windows, relay):
    """The card wins, so the lines do not change: the team must still hear what the client said."""
    card = {**_ROW, "size_source": "confirmed", "count_source": "confirmed"}
    spec = _stored(packages=[{"assembly_id": "ASM-INFISSI", "conditions": ["if_pvc"]}], windows=[card])
    analysis = _analysis().model_copy(update={"windows": [WindowSaid(
        kind="finestra", count=4, width_m=None, height_m=None, opening=None,
    )]})

    built = await _proposal(analysis, relay=relay, current=_new_windows(), spec=spec, words="Le finestre sono 4")

    assert _works(built)["INF-FIN-003"] == 3.36
    assert _warned(built, "4 finestre", "Usata la scheda")


async def test_new_works_keep_the_quoted_windows_as_they_are(real_windows):
    built = await _proposal(NEW_FLOOR, current=_new_windows(), spec=_new_windows_spec("if_pvc"))

    assert _works(built)["INF-FIN-003"] == 3.36 and _works(built)[FLOOR] == 13


async def test_a_new_material_takes_the_quoted_windows_out(real_windows):
    """No spec tells of the quoted lines: the PVC one leaves, the aluminium work comes in."""
    analysis = _analysis("ASM-INFISSI", measures={"n_finestre": 2}).model_copy(update={
        "packages": [PackageChoice(
            assembly_id="ASM-INFISSI", conditions=["if_alluminio"],
            condition_sources=_client_said("in alluminio", "if_alluminio"),
        )],
    })

    built = await _proposal(analysis, current=_new_windows(), spec=None, words="Le voglio in alluminio")

    assert "INF-FIN-003" not in _works(built)
    assert any("alluminio" in w.work for w in built.manual_work)


async def test_a_corrected_old_window_line_counts_for_the_new_code(real_windows):
    current = _quoted(_line("INF-FIN-001", 2, manual_override=True))

    built = await _proposal(_analysis("ASM-INFISSI", measures={"n_finestre": 2}), current=current, spec=None,
                            words="Due finestre nuove in PVC")

    works = _works(built)
    assert works["INF-FIN-001"] == 2 and "INF-FIN-003" not in works and works["INF-CTR-001"] == 2
    assert _warned(built, "INF-FIN-001", "non è aggiunta")


_DISPOSAL = "Lo smaltimento degli infissi è già nel prezzo a mq: verificare"


@pytest.mark.parametrize("edited", [True, False], ids=["by_the_team", "computed"])
async def test_disposal_beside_the_window_price_is_flagged(real_windows, edited):
    current = _quoted(*_new_windows().items, _line("DEM-004", 2, manual_override=edited))

    built = await _proposal(NEW_FLOOR, current=current, spec=_new_windows_spec("if_pvc"))

    assert _works(built)["DEM-004"] == 2
    assert [w.message for w in built.ai_warnings].count(_DISPOSAL) == 1


async def test_a_window_work_beside_quoted_windows_is_not_priced_from_the_prezzario(real_windows, monkeypatch):
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(quote_tools, "price_unmapped", search)

    await _proposal(_analysis(requests=("Finestre in legno", "Cancello in ferro")), current=_new_windows(),
                    spec=_new_windows_spec("if_pvc"), words="Aggiungi un cancello")

    assert search.await_args.args[0] == ["Cancello in ferro"]


_ALUMINIUM = "Infissi in alluminio forniti e montati, con smaltimento dei vecchi (mq da misurare)"


def _aluminium_windows() -> CurrentQuote:
    """Windows the team prices by hand: the quote has only the works around them."""
    return _quoted(_line("INF-CTR-001", 2), _line("MUR-004", 1), _line(PAINT, 3), manual=(_ALUMINIUM,))


async def test_a_change_of_colour_keeps_the_quoted_material(real_windows):
    analysis = _analysis().model_copy(update={
        "packages": [PackageChoice(
            assembly_id="ASM-INFISSI", conditions=["if_colore_non_standard"],
            condition_sources=_client_said("grigie", "if_colore_non_standard"),
        )],
    })

    built = await _proposal(analysis, current=_aluminium_windows(), spec=_new_windows_spec("if_alluminio"),
                            words="Le voglio grigie")

    assert "INF-FIN-003" not in _works(built)
    assert _ALUMINIUM in {w.work for w in built.manual_work}
    assert any("colore non standard" in w.message for w in built.ai_warnings)


async def test_a_window_work_beside_hand_quoted_windows_is_not_priced_from_the_prezzario(real_windows, monkeypatch):
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(quote_tools, "price_unmapped", search)

    await _proposal(_analysis(requests=("Infissi in alluminio", "Cancello in ferro")), current=_aluminium_windows(),
                    spec=_new_windows_spec("if_alluminio"), words="Aggiungi un cancello")

    assert search.await_args.args[0] == ["Cancello in ferro"]


_PHOTO_OF_TWO = RoomMeasurements(
    room_type="camera", estimated_floor_mq=13, estimated_walls_mq=38, estimated_ceiling_mq=13,
    estimated_perimeter_ml=15, confidence_score=0.8,
    windows=[PhotoWindow(kind="finestra", count=2, width_m=1.2, height_m=1.4)],
)


@pytest.mark.parametrize("number", ["declared", "reserve"])
async def test_a_photo_that_arrives_later_keeps_the_quoted_works(number: str) -> None:
    """The number stays, said or not: the photo's is never taken. Nothing leaves or comes twice."""
    spec = _stored(
        packages=SPEC.packages, measures=SPEC.measures,
        windows=[{"kind": "finestra", "count": 1, "size_source": "reserve", "count_source": number}],
    )
    with _asked(NEW_FLOOR, spec=spec) as mocks:
        mocks["measure"].return_value = quote_tools._Measurement("", _PHOTO_OF_TWO)
        await _quote()

    built = mocks["built"]()
    lines = [item.sku for item in built.quote.items if item.room_id == "camera1"]
    works = _works(built)
    assert len(lines) == len(set(lines)) and {item.sku for item in QUOTED.items} <= set(lines)
    assert (works[WINDOW], works["DEM-004"], works["MUR-004"], works["MUR-005"]) == (1, 1, 0.5, 38)

