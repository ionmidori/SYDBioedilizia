"""Debris of the whole home: containers and trips, the cheapest mix (L4, A3).

The bundled rules do not name the trip code yet (PR B), so these tests add it to them, with the
new codes of the price book."""
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from src.schemas.intervention_spec import RoomInterventionSpec, StoredExtraItem, StoredMeasure
from src.schemas.quote import QuoteItem
from src.schemas.room import DEFAULT_ROOM_ID
from src.services import price_book, quote_build, quoted_works, room_aggregation
from src.services.assembly_library import load_library
from src.services.debris import DebrisMix, cheapest_mix
from src.services.insight_engine import SKUItemSuggestion
from src.services.intervention_expansion import ExpandedLine, Expansion, expand
from src.services.pricing_service import PricingService
from src.services.quote_build import (
    UnitBuild,
    build_draft,
    build_draft_keeping,
    expand_stored_spec,
    price_book_units,
    without_removed,
)
from src.services.quote_carry_over import CurrentQuote
from src.services.room_aggregation import aggregate_rooms, load_rules
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from tests.unit.new_price_book import new_book
from tests.unit.test_intervention_expansion import _analysis
from tests.unit.test_quote_build import PID, ROOMS, UID, _unit
from tests.unit.test_quote_relay_proposal import _asked, _flat_proposal, _relay, _team_line
from tests.unit.test_quoted_works import _analysis as _works_analysis
from tests.unit.test_room_quote import _FLAT_HISTORY, _quote

CONTAINER, TRIP = "SMAL-001", "SMAL-003"
RULES = replace(load_rules(), trip_sku=TRIP)


@pytest.fixture(autouse=True)
def _with_trips(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for module in (quote_build, quoted_works, room_aggregation, quote_tools):
        monkeypatch.setattr(module, "load_rules", lambda: RULES)
    PricingService.reset_price_book_cache()
    PricingService.apply_price_book(new_book(), version=2)
    yield
    PricingService.reset_price_book_cache()


def _priced(sku: str, qty: float = 1, room_id: str | None = "bagno1", *, override: bool = False) -> QuoteItem:
    item = PricingService.create_quote_from_skus(PID, UID, [{"sku": sku, "qty": qty, "room_id": room_id}]).items[0]
    return item.model_copy(update={"manual_override": override})


def _units(*skus: str) -> dict[str, QuoteItem]:
    return {sku: _priced(sku, room_id=None) for sku in skus}


def _share(qty: str, sku: str = CONTAINER) -> ExpandedLine:
    return ExpandedLine(sku=sku, qty=Decimal(qty), reasoning="macerie", origin="extra")


def _debris(items: list[QuoteItem]) -> list[tuple[str, float]]:
    return sorted((i.sku, i.qty) for i in items if i.sku in (CONTAINER, TRIP))


# ── The mix ───────────────────────────────────────────────────────────────────


def _mix(volume: str, *, trip_price: str | None = "160") -> DebrisMix:
    return cheapest_mix(
        Decimal(volume), container_price=Decimal(380), container_mc=Decimal(7),
        trip_price=None if trip_price is None else Decimal(trip_price), trip_mc=Decimal(2),
    )


@pytest.mark.parametrize(("volume", "containers", "trips", "cost"), [
    ("2", 0, 1, 160), ("4", 0, 2, 320), ("4.8", 1, 0, 380), ("5", 1, 0, 380), ("8", 1, 1, 540),
])
def test_debris_takes_the_cheapest_mix(volume: str, containers: int, trips: int, cost: int) -> None:
    mix = _mix(volume)
    assert (mix.containers, mix.trips) == (containers, trips)
    assert mix.containers * 380 + mix.trips * 160 == cost


@pytest.mark.parametrize(("volume", "trip_price", "expected"), [
    ("4", "190", DebrisMix(containers=1, trips=0)),  # same price: fewer trips
    ("0.1", None, DebrisMix(containers=1, trips=0)),  # no trip in the price book: a container at least
    ("8", None, DebrisMix(containers=2, trips=0)),
    ("0.1", "160", DebrisMix(containers=0, trips=1)),
])
def test_debris_mix_edges(volume: str, trip_price: str | None, expected: DebrisMix) -> None:
    assert _mix(volume, trip_price=trip_price) == expected


# ── The quote ─────────────────────────────────────────────────────────────────


def test_a_five_mq_floor_pays_one_trip() -> None:
    """A room keeps 0.29 of a container (2 decimals): 2.03 m³, not two trips."""
    out = aggregate_rooms([_priced(CONTAINER, 0.29)], rules=RULES, debris_units=_units(CONTAINER, TRIP))
    assert [(i.sku, i.qty, i.total, i.room_id) for i in out] == [(TRIP, 1.0, Decimal(160), DEFAULT_ROOM_ID)]


def test_without_the_trip_in_the_price_book_only_containers() -> None:
    out = aggregate_rooms([_priced(CONTAINER, 0.29)], rules=RULES, debris_units=_units(CONTAINER))
    assert _debris(out) == [(CONTAINER, 1.0)]


def test_a_chat_without_rooms_pays_whole_containers(monkeypatch: pytest.MonkeyPatch) -> None:
    """The full bathroom of 6 mq with the bundled rules and price book: 0.69 of a container was
    priced as such (3980.28 in total), now it is a container."""
    for module in (quote_build, room_aggregation):
        monkeypatch.setattr(module, "load_rules", load_rules)
    PricingService.reset_price_book_cache()
    PricingService.apply_price_book(price_book.seed_items(), version=1)
    library = load_library()
    assert library is not None
    analysis = _analysis(("ASM-BAGNO-FULL", []))
    expansion = expand(analysis, library, price_book_units(), {"mq": Decimal(6)})

    built = build_draft(PID, UID, [UnitBuild(None, None, expansion, None)], [], to_quote=False)

    assert [(i.qty, i.room_id) for i in built.quote.items if i.sku == CONTAINER] == [(1.0, None)]
    assert built.quote.financials.subtotal == Decimal("4098.08")


def test_a_chat_without_rooms_merges_containers_and_trips() -> None:
    built = build_draft(PID, UID, [_unit(None, None, _share("0.5"), _share("2", TRIP))], [], to_quote=False)
    assert _debris(built.quote.items) == [(CONTAINER, 1.0), (TRIP, 1.0)]  # 7.5 m³
    assert built.quote.financials.subtotal == Decimal(540)


def test_each_debris_line_holds_the_part_of_the_volume_it_takes_away() -> None:
    """Read again with the other rooms' debris: the volume stays the real one."""
    first = aggregate_rooms([_priced(CONTAINER, 0.5), _priced(TRIP, 2)], rules=RULES)
    assert [(i.sku, i.debris_mc) for i in first] == [(CONTAINER, 7.0), (TRIP, 0.5)]  # 7.5 m³

    again = aggregate_rooms(first, rules=RULES)
    assert [(i.sku, i.debris_mc) for i in again] == [(CONTAINER, 7.0), (TRIP, 0.5)]


def test_the_rounding_of_the_shares_is_not_read_again_as_debris() -> None:
    """0.51 + 0.50 of a container are 7.07 m³ and one container: the 0.07 the rounding added
    must not become a trip when the line is read again."""
    first = aggregate_rooms([_priced(CONTAINER, 0.51), _priced(CONTAINER, 0.50, "cucina1")], rules=RULES,
                            debris_units=_units(TRIP))
    assert [(i.sku, i.qty, i.debris_mc) for i in first] == [(CONTAINER, 1.0, 7.0)]

    again = aggregate_rooms(first, rules=RULES, debris_units=_units(TRIP))
    assert [(i.sku, i.qty) for i in again] == [(CONTAINER, 1.0)]


# ── The team's corrections ────────────────────────────────────────────────────


@pytest.mark.parametrize("to_quote", [True, False], ids=["rooms", "no rooms"])
def test_an_edited_container_is_not_doubled_by_a_trip(to_quote: bool) -> None:
    section = DEFAULT_ROOM_ID if to_quote else None
    team = _priced(CONTAINER, 2, section, override=True)
    built = build_draft(
        PID, UID, [_unit("bagno1" if to_quote else None, "Bagno" if to_quote else None, _share("0.29"))],
        ROOMS if to_quote else [], to_quote=to_quote, manual_overrides=[team],
    )
    assert _debris(built.quote.items) == [(CONTAINER, 2.0)]
    assert [w.skus for w in built.ai_warnings if w.kind == "admin_check"] == [[CONTAINER, TRIP]]


def test_a_computed_line_already_beside_the_team_s_stays_with_a_check() -> None:
    team = _priced(CONTAINER, 1, DEFAULT_ROOM_ID, override=True)
    built = build_draft(
        PID, UID, [_unit("bagno1", "Bagno", _share("0.29"))], ROOMS, to_quote=True,
        manual_overrides=[team], beside={(DEFAULT_ROOM_ID, TRIP)},
    )
    assert _debris(built.quote.items) == [(CONTAINER, 1.0), (TRIP, 1.0)]
    assert [w.skus for w in built.ai_warnings if w.kind == "admin_check"] == [[CONTAINER, TRIP]]


def _spec_at(when_from_now: int = 0) -> RoomInterventionSpec:
    return RoomInterventionSpec(
        measures=[StoredMeasure(name="mq", value=5, source="declared")],
        library_version="2.1.0", generated_at=utc_now() + timedelta(minutes=when_from_now),
    )


def _taken_out(sku: str, section: str | None, *left: QuoteItem) -> CurrentQuote:
    return CurrentQuote(
        items=list(left), rooms=[], manual_work=[], taken_out={(section, sku): utc_now() - timedelta(days=1)},
    )


@pytest.mark.parametrize("removed", [CONTAINER, TRIP], ids=["container", "trip"])
@pytest.mark.parametrize("section", ["bagno1", None], ids=["rooms", "no rooms"])
def test_a_removed_debris_line_does_not_come_back(removed: str, section: str | None) -> None:
    """The rooms only give container shares: without this a removed trip would return."""
    home = DEFAULT_ROOM_ID if section else None
    left = without_removed(
        Expansion(lines=[_share("0.29")]), _spec_at(-60 * 48), _taken_out(removed, home), section,
    )
    assert left.lines == []


def test_debris_the_team_took_out_and_the_client_asks_again_is_told() -> None:
    left = without_removed(
        Expansion(lines=[_share("0.29"), _share("1", TRIP)]), _spec_at(), _taken_out(CONTAINER, DEFAULT_ROOM_ID),
        "bagno1",
    )
    assert left.lines == []
    assert sorted(w.skus for w in left.warnings if w.kind == "taken_out_again") == [(CONTAINER,), (TRIP,)]


def test_debris_is_recalculated_while_the_quote_still_has_one_of_its_codes() -> None:
    current = _taken_out(CONTAINER, DEFAULT_ROOM_ID, _priced(TRIP, 1, DEFAULT_ROOM_ID))
    left = without_removed(Expansion(lines=[_share("0.29")]), _spec_at(), current, "bagno1")

    assert [line.sku for line in left.lines] == [CONTAINER]
    assert [(w.kind, w.skus) for w in left.warnings] == [("admin_check", (CONTAINER,))]


# ── The quoted works of a room ────────────────────────────────────────────────


def test_a_room_quoted_with_trips_keeps_its_debris() -> None:
    """The room's spec says containers, the quote has a trip: the same debris."""
    spec = _spec_at().model_copy(update={"extra_items": [StoredExtraItem(sku=CONTAINER, qty=0.29)]})
    library = load_library()
    assert library is not None
    current = CurrentQuote(items=[_priced(TRIP, 1, DEFAULT_ROOM_ID)], rooms=[], manual_work=[])

    quoted = quoted_works.quoted_works(
        current, "bagno1", spec, lambda s: expand_stored_spec(s, library, price_book_units()),
        price_book_units(), use_prezzario=False,
    )

    assert CONTAINER in quoted.home_skus
    assert f"- {CONTAINER}: " in quoted_works.works_block(quoted, library)


def test_debris_that_changes_code_is_not_a_reduced_work() -> None:
    current = CurrentQuote(items=[_priced(CONTAINER, 1, DEFAULT_ROOM_ID)], rooms=[], manual_work=[])
    assert quoted_works.reduced_works(current, [_priced(TRIP, 1, DEFAULT_ROOM_ID)], [], DEFAULT_ROOM_ID, "Generale") is None


async def test_debris_the_model_suggests_is_not_more_work_asked_of_the_team() -> None:
    """The backend computes the debris: a larger suggestion does not make the model's slip a request."""
    riv, san = await _flat_proposal(_asked(("BAG-RIV-001", 10), ("BAG-SAN-001", 1)))
    team_trip = _team_line(_priced(TRIP, 1, None), 1)
    current = CurrentQuote(items=[riv, san, team_trip], rooms=[], manual_work=[], version=3)
    engine = _asked(("BAG-RIV-001", 10), (TRIP, 3))
    with _relay(rooms=[], files=[], history=_FLAT_HISTORY, engine=engine, specs={}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)):
        reply = await _quote()

    mocks["relay"].assert_not_awaited()
    assert reply == quote_tools._no_change_reply([], "PRV-2026-0042")


# ── Beside the team's lines ───────────────────────────────────────────────────


def _quoted_share(current: CurrentQuote) -> quoted_works.QuotedWorks:
    """The bathroom's works when its spec has half a container of debris of its own."""
    spec = _spec_at().model_copy(update={"extra_items": [StoredExtraItem(sku=CONTAINER, qty=0.5)]})
    library = load_library()
    assert library is not None
    return quoted_works.quoted_works(
        current, "bagno1", spec, lambda s: expand_stored_spec(s, library, price_book_units()),
        price_book_units(), use_prezzario=False,
    )


@pytest.mark.parametrize(("computed", "team"), [(CONTAINER, TRIP), (TRIP, CONTAINER)])
def test_a_team_debris_line_beside_the_computed_one_keeps_the_room_s_share(computed: str, team: str) -> None:
    current = CurrentQuote(
        items=[_priced(computed, 1, DEFAULT_ROOM_ID), _priced(team, 1, DEFAULT_ROOM_ID, override=True)],
        rooms=[], manual_work=[],
    )
    assert _quoted_share(current).general_extras == {CONTAINER: Decimal("0.5")}


def test_debris_the_model_states_again_replaces_the_room_s_share() -> None:
    quoted = _quoted_share(CurrentQuote(items=[_priced(TRIP, 2, DEFAULT_ROOM_ID)], rooms=[], manual_work=[]))
    again = SKUItemSuggestion(sku=TRIP, qty=2, ai_reasoning="macerie", phase="Lavori")
    library = load_library()

    merged = quoted_works.add_quoted_works(_works_analysis(suggestions=(again,)), quoted, library, {}, lambda _: [])

    assert merged is not None
    assert [(s.sku, s.qty) for s in merged.analysis.suggestions] == [(TRIP, 2)]


def test_a_trip_no_longer_computed_is_not_said_to_double_the_team_s_container() -> None:
    current = CurrentQuote(
        items=[_priced(CONTAINER, 1, DEFAULT_ROOM_ID, override=True), _priced(TRIP, 1, DEFAULT_ROOM_ID)],
        rooms=[], manual_work=[],
    )

    built, _ = build_draft_keeping(
        PID, UID, [_unit("bagno1", "Bagno", _share("2"))], ROOMS, to_quote=True, current=current,
        archived_room_ids=set(), keep_archived=False, rest_of_home_quoted=False,
    )

    assert _debris(built.quote.items) == [(CONTAINER, 1)]
    assert not any("due volte" in w.message for w in built.ai_warnings)
