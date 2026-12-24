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
from src.schemas.quote import ManualWorkItem, QuoteItem, QuoteRoom
from src.schemas.room import RoomSchema
from src.services.insight_engine import InsightAnalysis, PackageChoice, SKUItemSuggestion, SpecMeasure
from src.services.quote_carry_over import CurrentQuote
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from tests.unit.test_quote_relay_proposal import RELAYED, WITH_THE_TEAM
from tests.unit.test_room_quote import ROOMS, _file, _project, _quote, _room, _s, _stored

CAMERA = _room("camera1", "Camera", "camera")
BAGNO = ROOMS[1]
WINDOW, PAINT, FLOOR = "INF-FIN-001", "PIT-001", "PAV-001"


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
              {"name": "mq_pareti", "value": 38, "source": "confirmed"},
              {"name": "n_finestre", "value": 1, "source": "confirmed"}],
)


def _analysis(*packages: str, suggestions: tuple[SKUItemSuggestion, ...] = (), measures: dict[str, float] | None = None,
              dropped: tuple[str, ...] = (), requests: tuple[str, ...] = ()) -> InsightAnalysis:
    return InsightAnalysis(
        summary="Pavimento nuovo", completeness_score=0.9,
        packages=[PackageChoice(assembly_id=p) for p in packages], suggestions=list(suggestions),
        measures=[SpecMeasure(name=n, value=v, source="declared") for n, v in (measures or {}).items()],
        dropped_works=list(dropped), unmapped_work_requests=list(requests),
    )


NEW_FLOOR = _analysis("ASM-PAVIMENTO", measures={"mq": 13})


@contextmanager
def _asked(analysis: InsightAnalysis, *, relay: bool = True, current: CurrentQuote = QUOTED, spec: Any = SPEC,
           words: str = "In camera rifacciamo anche il pavimento", room: RoomSchema = CAMERA, archived: Any = None):
    specs = {room.room_id: spec} if spec is not None else {}
    staged = AsyncMock(return_value=RELAYED)
    with _project(rooms=[ROOMS[0], room], files=[_file("f1", room.room_id)], analyses={room.label: analysis}, specs=specs,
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
    assert works["DEM-002"] == 13 and works[FLOOR] == 13.65
    assert {w.work for w in mocks["built"]().manual_work} == {
        "Stuccatura angoli e cornici", "Davanzale e controtelaio", "Battiscopa"}
    if not relay:  # the card computes from the stored spec: it holds them all
        assert {p.assembly_id for p in mocks["store"].written["camera1"].packages} == {
            "ASM-PAVIMENTO", "ASM-PARETI-BIANCHE", "ASM-INFISSI"}


async def test_a_cleared_room_keeps_the_works_the_team_has():
    """The real case: the clear hides the room's spec, but a quote with the team stays whole (D8)."""
    cleared = CAMERA.model_copy(update={"cleared_at": utc_now()})
    with _asked(NEW_FLOOR, room=cleared, archived=SPEC) as mocks:
        await _quote()

    works = _works(mocks["built"]())
    assert works[WINDOW] == 1 and works["MUR-005"] == 38 and works[FLOOR] == 13.65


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
    assert any("Sostituzione Finestre" in w.message for w in built.ai_warnings)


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
        packages=SPEC.packages, measures=[{"name": "mq_pareti", "value": 38, "source": "declared"},
                                          {"name": "n_finestre", "value": 1, "source": "declared"}]),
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
    assert works[WINDOW] == 1 and works[FLOOR] == 13.65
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
    assert works["DEM-002"] == 5 and works["BAG-MOB-001"] == 1 and works["BAG-SAN-001"] == 1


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
