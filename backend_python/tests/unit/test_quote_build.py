"""Phase 140 step 3: one pipeline from the expanded lines to the draft, shared by the
quote tool (after the model's analysis) and the confirmation card (no model)."""
import logging
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from src.core.config import settings
from src.core.money import line_total, to_cents
from src.schemas.intervention_spec import PrezzarioLine, RoomInterventionSpec, StoredMeasure, StoredMeasureSource
from src.schemas.quote import ManualWorkItem, QuoteAiWarning, QuoteItem, QuoteRoom, RevisionRoomSpec
from src.schemas.room import DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, RoomSchema
from src.schemas.windows import StoredWindow, WindowSource
from src.services.assembly_library import load_library
from src.services.intervention_expansion import ExpandedLine, Expansion, ExpansionWarning, LineOrigin, ManualWork
from src.services.quote_build import (
    UnitBuild,
    build_draft,
    build_draft_keeping,
    expand_stored_spec,
    price_book_units,
    without_removed,
)
from src.services.quote_carry_over import (
    LEGACY_CHECK,
    LEGACY_SECTION_ID,
    LEGACY_SECTION_LABEL,
    CarriedSections,
    CurrentQuote,
)
from src.services.quoted_works import team_line_note
from src.utils.datetime_utils import utc_now

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")

# A guest's project id is an access token: never in the logs.
PID = "guest-session-token-123"
UID = "uid-1"


def _room(room_id: str, label: str, room_type: str) -> RoomSchema:
    now = utc_now()
    return RoomSchema(room_id=room_id, label=label, room_type=room_type, created_at=now, updated_at=now)


ROOMS = [_room(DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, "altro"), _room("bagno1", "Bagno", "bagno"),
         _room("cucina1", "Cucina", "cucina")]


def _line(sku: str, qty: str, *measures: str, origin: LineOrigin = "package") -> ExpandedLine:
    return ExpandedLine(sku=sku, qty=Decimal(qty), reasoning=f"serve {sku}", origin=origin, measures=measures)


def _spec(source: StoredMeasureSource) -> RoomInterventionSpec:
    return RoomInterventionSpec(
        measures=[StoredMeasure(name="mq", value=6, source=source)], library_version="2.1.0", generated_at=utc_now()
    )


def _unit(section_id: str | None, label: str | None, *lines: ExpandedLine,
          spec: RoomInterventionSpec | None = None, **expansion: object) -> UnitBuild:
    return UnitBuild(section_id=section_id, label=label, expansion=Expansion(lines=list(lines), **expansion), spec=spec)


def test_rooms_become_sections_and_project_wide_lines_go_to_generale() -> None:
    built = build_draft(PID, UID, [
        _unit("bagno1", "Bagno", _line("BAG-RIV-001", "13.86", "mq"), _line("SMAL-001", "0.4", origin="extra")),
        _unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"), _line("SMAL-001", "0.5", origin="extra")),
    ], ROOMS, to_quote=True)

    quote = built.quote
    assert (quote.project_id, quote.user_id) == (PID, UID)
    assert [r.room_id for r in quote.rooms] == ["bagno1", "cucina1", DEFAULT_ROOM_ID]
    assert {i.room_id: i.qty for i in quote.items if i.sku == "SMAL-001"} == {DEFAULT_ROOM_ID: 1.0}
    assert quote.financials.subtotal == sum(i.total for i in quote.items)


_VESPAIO = PrezzarioLine(work="Vespaio aerato", codice="A 3.01.15.f.", unit="mq",
                         unit_price=Decimal("25.62"), qty=12, score=0.9)


def _prezzario_spec() -> RoomInterventionSpec:
    return RoomInterventionSpec(
        unmapped_work_requests=["Vespaio aerato"], prezzario_lines=[_VESPAIO],
        library_version="2.1.0", generated_at=utc_now(),
    )


def test_a_prezzario_line_is_priced_in_the_total_with_its_source() -> None:
    library = load_library()
    assert library is not None
    expansion = expand_stored_spec(_prezzario_spec(), library, price_book_units())
    assert expansion.manual_work == [], "re-expanded from the stored spec: no Pinecone, no manual work"

    built = build_draft(PID, UID, [
        _unit("bagno1", "Bagno", _line("BAG-RIV-001", "10", "mq"), *expansion.lines, spec=_spec("confirmed")),
    ], ROOMS, to_quote=True)

    [item] = [i for i in built.quote.items if i.sku == "PRZ A 3.01.15.f."]
    assert (item.description, item.unit, item.qty, item.unit_price, item.total, item.room_id) == (
        "Vespaio aerato", "mq", 12, 25.62, Decimal("307.44"), "bagno1",
    )
    assert item.price_source == "Prezzario Regionale Lazio 2023 · art. A 3.01.15.f."
    assert built.quote.financials.subtotal == sum(i.total for i in built.quote.items)
    assert all(i.price_source is None for i in built.quote.items if i.sku != item.sku)
    assert built.manual_work == []
    estimate = built.quote.estimate
    assert estimate is not None
    assert estimate.precision < 95, "the prezzario line widens the range like a model quantity"


def test_switched_off_the_stored_prezzario_lines_go_back_to_the_technician(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "PREZZARIO_FALLBACK_ENABLED", False)
    library = load_library()
    assert library is not None
    expansion = expand_stored_spec(_prezzario_spec(), library, price_book_units())
    assert expansion.lines == []
    assert [m.work for m in expansion.manual_work] == ["Vespaio aerato"]


def test_an_unknown_sku_is_still_dropped() -> None:
    """Only a prezzario line brings its own price: any other SKU the book lacks is dropped."""
    built = build_draft(PID, UID, [_unit(None, None, _line("NOPE-001", "3", origin="extra"))], ROOMS, to_quote=False)
    assert built.quote.items == []


def test_a_quote_without_rooms_has_no_sections() -> None:
    built = build_draft(PID, UID, [_unit(None, None, _line("BAG-RIV-001", "13.86", "mq"))], ROOMS, to_quote=False)
    assert built.quote.rooms == []
    assert [i.room_id for i in built.quote.items] == [None]


def test_the_range_is_centred_on_the_grand_total() -> None:
    built = build_draft(
        PID, UID, [_unit(None, None, _line("BAG-RIV-001", "13.86", "mq"), spec=_spec("confirmed"))], ROOMS,
        to_quote=False,
    )
    total = built.quote.financials.grand_total
    estimate = built.quote.estimate
    assert estimate is not None
    # Within a cent: the amounts are rounded before the VAT scaling.
    assert abs(estimate.low - to_cents(total * Decimal("0.95"))) <= Decimal("0.01")
    assert abs(estimate.high - to_cents(total * Decimal("1.05"))) <= Decimal("0.01")
    assert estimate.precision == 95


def test_each_room_ranges_on_its_own_measures() -> None:
    """The same line in two rooms: confirmed in one (±5 %), estimated in the other (±25 %)."""
    built = build_draft(PID, UID, [
        _unit("bagno1", "Bagno", _line("BAG-RIV-001", "10", "mq"), spec=_spec("confirmed")),
        _unit("cucina1", "Cucina", _line("BAG-RIV-001", "10", "mq"), spec=_spec("estimated")),
    ], ROOMS, to_quote=True)
    assert built.quote.estimate is not None
    assert built.quote.estimate.precision == 85


def test_manual_work_widens_the_range_and_names_the_room() -> None:
    work = ManualWork(work="Vespaio aerato", origin="client_request")
    warning = ExpansionWarning("admin_check", "Da verificare", ("BAG-RIV-001",))
    narrow = build_draft(PID, UID, [_unit("bagno1", "Bagno", _line("BAG-RIV-001", "10", "mq"))], ROOMS, to_quote=True)
    built = build_draft(PID, UID, [
        _unit("bagno1", "Bagno", _line("BAG-RIV-001", "10", "mq"), manual_work=[work], warnings=[warning]),
    ], ROOMS, to_quote=True)

    assert built.manual_work == [ManualWorkItem(work="Vespaio aerato", room_id="bagno1", room_label="Bagno",
                                                origin="client_request")]
    assert built.ai_warnings == [QuoteAiWarning(kind="admin_check", message="Da verificare", room_id="bagno1",
                                                room_label="Bagno", skus=["BAG-RIV-001"])]
    assert narrow.quote.estimate is not None and built.quote.estimate is not None
    assert built.quote.estimate.high > narrow.quote.estimate.high
    assert built.quote.estimate.low == narrow.quote.estimate.low


def test_the_specs_are_the_units_that_have_one() -> None:
    spec = _spec("declared")
    built = build_draft(PID, UID, [
        _unit("bagno1", "Bagno", _line("BAG-RIV-001", "10", "mq"), spec=spec),
        _unit(DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, _line("SC-002", "1", origin="extra")),
    ], ROOMS, to_quote=True)
    assert built.specs == [RevisionRoomSpec(room_id="bagno1", spec=spec)]


def test_a_draft_without_priced_lines_has_no_range() -> None:
    built = build_draft(PID, UID, [_unit(None, None, _line("NOT-IN-BOOK", "1", origin="extra"))], ROOMS, to_quote=False)
    assert built.quote.items == [] and built.quote.estimate is None


def test_a_suspicious_total_is_logged_without_the_project_id(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    build_draft(PID, UID, [_unit(None, None, _line("BAG-RIV-001", "0.01", "mq"), _line("MUR-004", "0.01", "mq"))],
                ROOMS, to_quote=False)
    assert "Suspicious grand total" in caplog.text
    assert PID not in caplog.text


# ── Sections carried over from the current quote ─────────────────────────────


def _carried() -> CarriedSections:
    return CarriedSections(
        items=[QuoteItem(sku="OLD-001", description="Voce precedente", unit="cad", qty=1, unit_price=100,
                         total=Decimal("100.00"), manual_override=True, room_id=LEGACY_SECTION_ID)],
        rooms=[QuoteRoom(room_id=LEGACY_SECTION_ID, room_label=LEGACY_SECTION_LABEL, room_type="altro")],
        manual_work=[ManualWorkItem(work="Rimozione sanitari", room_id=LEGACY_SECTION_ID,
                                    room_label=LEGACY_SECTION_LABEL, origin="client_request")],
        warnings=[QuoteAiWarning(kind="admin_check", message=LEGACY_CHECK, room_id=LEGACY_SECTION_ID,
                                 room_label=LEGACY_SECTION_LABEL)],
    )


def test_carried_sections_join_the_draft_with_recomputed_totals() -> None:
    built = build_draft(PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))], ROOMS,
                        to_quote=True, carried=_carried())

    quote = built.quote
    assert {r.room_id for r in quote.rooms} == {"cucina1", LEGACY_SECTION_ID}
    assert {r.room_id: r.room_subtotal for r in quote.rooms}[LEGACY_SECTION_ID] == Decimal("100.00")
    assert quote.financials.subtotal == sum(i.total for i in quote.items)
    old = next(i for i in quote.items if i.sku == "OLD-001")
    assert (old.unit_price, old.manual_override) == (100, True)
    assert quote.estimate is not None


def test_carried_warnings_and_manual_work_are_appended() -> None:
    built = build_draft(PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))], ROOMS,
                        to_quote=True, carried=_carried())

    assert built.ai_warnings[-1].message == LEGACY_CHECK
    assert [m.work for m in built.manual_work][-1] == "Rimozione sanitari"
    assert [s.room_id for s in built.specs] == []


def test_default_carried_keeps_the_old_behaviour() -> None:
    units = [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))]
    built = build_draft(PID, UID, units, ROOMS, to_quote=True)

    assert [r.room_id for r in built.quote.rooms] == ["cucina1"]
    assert [i.sku for i in built.quote.items] == ["CUC-TOP-002"]
    assert built.ai_warnings == []



def _old(sku: str, room_id: str | None, override: bool = False) -> QuoteItem:
    return QuoteItem(sku=sku, description=sku, unit="cad", qty=1, unit_price=10, total=Decimal("10.00"),
                     room_id=room_id, manual_override=override)


def test_build_draft_keeping_carries_untouched_sections_with_live_labels_in_room_order() -> None:
    """The bathroom, renamed since, keeps its lines under its current name, before the kitchen
    (project order); "Richiesta precedente" before "Generale", which stays last."""
    current = CurrentQuote(
        items=[_old("OLD-BAG", "bagno1"), _old("OLD-1", None)],
        rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno vecchio", room_type="bagno")],
        manual_work=[],
    )
    built, carried = build_draft_keeping(
        PID, UID,
        [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"), _line("SMAL-001", "0.5", origin="extra"))],
        ROOMS, to_quote=True, current=current, archived_room_ids=set(), keep_archived=False,
        rest_of_home_quoted=False,
    )

    assert [(r.room_id, r.room_label) for r in built.quote.rooms] == [
        ("bagno1", "Bagno"), ("cucina1", "Cucina"), (LEGACY_SECTION_ID, LEGACY_SECTION_LABEL),
        (DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL),
    ]
    assert {i.sku for i in carried.items} == {"OLD-BAG", "OLD-1"}


def _old_share(sku: str, qty: float, room_id: str | None, override: bool = False) -> QuoteItem:
    return QuoteItem(sku=sku, description=sku, unit="cad", qty=qty, unit_price=100, total=to_cents(qty * 100),
                     room_id=room_id, manual_override=override)


def test_a_carried_project_wide_line_joins_the_new_one_instead_of_doubling_it() -> None:
    """Revision 5 of a real quote: the bathroom's debris share (0.69 of a container) of the
    request made before the rooms was carried beside the kitchen's container, so the
    debris was quoted twice. The shares of the whole home fill one count of containers."""
    current = CurrentQuote(
        items=[_old("OLD-BAG", None), _old_share("SMAL-001", 0.69, None)], rooms=[], manual_work=[],
    )
    built, _ = build_draft_keeping(
        PID, UID,
        [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"), _line("SMAL-001", "0.5", origin="extra"))],
        ROOMS, to_quote=True, current=current, archived_room_ids=set(), keep_archived=False,
        rest_of_home_quoted=False,
    )

    debris = [i for i in built.quote.items if i.sku.startswith("SMAL")]
    # 0.69 + 0.5 = 1.19 of a container: one and a trip.
    assert [(i.sku, i.room_id, i.qty) for i in debris] == [
        ("SMAL-001", DEFAULT_ROOM_ID, 1.0), ("SMAL-003", DEFAULT_ROOM_ID, 1.0),
    ]
    assert LEGACY_SECTION_LABEL in (debris[0].ai_reasoning or "")
    assert "OLD-BAG" in {i.sku for i in built.quote.items if i.room_id == LEGACY_SECTION_ID}
    assert built.quote.financials.subtotal == sum(
        (to_cents(i.total) for i in built.quote.items), Decimal(0)
    )


def test_a_carried_whole_container_counts_the_debris_it_really_takes_away() -> None:
    """A chat without rooms pays one container for 4.83 m³; the 2.03 m³ of a room quoted later
    fit in it, so the home does not pay a second one."""
    before = build_draft(PID, UID, [_unit(None, None, _line("SMAL-001", "0.69", origin="extra"))], [], to_quote=False)
    current = CurrentQuote(items=before.quote.items, rooms=[], manual_work=[])

    built, _ = build_draft_keeping(
        PID, UID, [_unit("cucina1", "Cucina", _line("SMAL-001", "0.29", origin="extra"))],
        ROOMS, to_quote=True, current=current, archived_room_ids=set(), keep_archived=False,
        rest_of_home_quoted=False,
    )

    assert [(i.room_id, i.qty, i.debris_mc) for i in built.quote.items] == [(DEFAULT_ROOM_ID, 1.0, 6.86)]


def test_a_carried_generale_is_not_added_twice() -> None:
    """24 Dec 2026: the new room brings no site cost, so the quote's own "Generale" is carried:
    its joined lines made a section, and the carried one was listed beside it."""
    current = CurrentQuote(
        items=[_old("OLD-BAG", "bagno1"), _old_share("SMAL-001", 1, DEFAULT_ROOM_ID)],
        rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno"),
               QuoteRoom(room_id=DEFAULT_ROOM_ID, room_label=DEFAULT_ROOM_LABEL, room_type="altro")],
        manual_work=[],
    )
    built, _ = build_draft_keeping(
        PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))],
        ROOMS, to_quote=True, current=current, archived_room_ids=set(), keep_archived=True,
        rest_of_home_quoted=False,
    )

    assert [r.room_id for r in built.quote.rooms] == ["bagno1", "cucina1", DEFAULT_ROOM_ID]
    assert sum(r.room_subtotal for r in built.quote.rooms) == built.quote.financials.subtotal


def test_a_project_wide_line_the_team_edited_is_carried_as_it_is() -> None:
    current = CurrentQuote(
        items=[_old("OLD-BAG", None), _old_share("SMAL-001", 3, None, override=True)], rooms=[], manual_work=[],
    )
    built, _ = build_draft_keeping(
        PID, UID,
        [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"), _line("SMAL-001", "0.5", origin="extra"))],
        ROOMS, to_quote=True, current=current, archived_room_ids=set(), keep_archived=False,
        rest_of_home_quoted=False,
    )

    assert sorted((i.sku, i.room_id, i.qty) for i in built.quote.items if i.sku.startswith("SMAL")) == [
        ("SMAL-001", LEGACY_SECTION_ID, 3.0), ("SMAL-003", DEFAULT_ROOM_ID, 2.0),
    ]


def test_build_draft_keeping_drops_an_archived_room_for_the_client() -> None:
    current = CurrentQuote(items=[_old("OLD-BAG", "bagno1")],
                           rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno")], manual_work=[])
    built, carried = build_draft_keeping(
        PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))], ROOMS, to_quote=True,
        current=current, archived_room_ids={"bagno1"}, keep_archived=False, rest_of_home_quoted=False,
    )
    assert carried.empty and "OLD-BAG" not in {i.sku for i in built.quote.items}


def test_build_draft_keeping_without_rooms_carries_nothing() -> None:
    current = CurrentQuote(items=[_old("OLD-1", None)], rooms=[], manual_work=[])
    built, carried = build_draft_keeping(
        PID, UID, [_unit(None, None, _line("BAG-RIV-001", "13.86", "mq"))], ROOMS, to_quote=False,
        current=current, archived_room_ids=set(), keep_archived=False, rest_of_home_quoted=False,
    )
    assert carried.empty and [i.sku for i in built.quote.items] == ["BAG-RIV-001"]


def _emptied(room_id: str, label: str, **spec) -> UnitBuild:
    """A room without lines, with the spec the analysis (or the card) left."""
    stored = RoomInterventionSpec.model_validate({"library_version": "2.1.0", "generated_at": utc_now(), **spec})
    return replace(_unit(room_id, label), spec=stored)


QUOTED_BATHROOM = CurrentQuote(
    items=[_old("OLD-BAG", "bagno1")],
    rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno")], manual_work=[],
)


def _keeping(*units: UnitBuild, **options):
    return build_draft_keeping(
        PID, UID, list(units), ROOMS, to_quote=True, current=QUOTED_BATHROOM, archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=False, **options,
    )


def test_a_quoted_room_without_works_keeps_its_section() -> None:
    """The card's recalculation too: a spec without works never empties the quote."""
    kitchen = _unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))
    beside, _ = _keeping(_emptied("bagno1", "Bagno"), kitchen)
    alone, _ = _keeping(_emptied("bagno1", "Bagno"))

    assert {i.sku for i in beside.quote.items} == {"OLD-BAG", "CUC-TOP-002"}
    assert [i.sku for i in alone.quote.items] == ["OLD-BAG"]
    assert not beside.specs and not alone.specs


def test_a_room_leaves_when_the_client_asks_or_keeps_every_element() -> None:
    kitchen = _unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))
    asked, _ = _keeping(_emptied("bagno1", "Bagno"), kitchen, removed_room_ids={"bagno1"})
    # The package is there, the client keeps all it would redo: no line is the client's choice.
    kept, _ = _keeping(_emptied("bagno1", "Bagno", packages=[{"assembly_id": "ASM-PARETI-BIANCHE"}]), kitchen)

    assert {i.sku for i in asked.quote.items} == {i.sku for i in kept.quote.items} == {"CUC-TOP-002"}


def test_team_lines_in_generale_are_not_doubled() -> None:
    """"Generale" with a spec of its own (quotes of before 30 Nov 2026) is recomputed like a
    room, but its team lines are already carried by `sections_to_carry`."""
    team = [_old("TEAM-GEN", DEFAULT_ROOM_ID, override=True), _old("TEAM-BAG", "bagno1", override=True)]
    built, _ = build_draft_keeping(
        PID, UID,
        [_unit("bagno1", "Bagno", _line("BAG-SAN-001", "1", origin="extra")),
         _unit(DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, _line("PIT-001", "10", origin="extra"))],
        ROOMS, to_quote=True, current=CurrentQuote(items=team, rooms=[], manual_work=[]), archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=True, team_lines=team,
    )

    assert sorted(i.sku for i in built.quote.items) == ["BAG-SAN-001", "PIT-001", "TEAM-BAG", "TEAM-GEN"]
    assert sum(r.room_subtotal for r in built.quote.rooms) == built.quote.financials.subtotal


# ── A chat without rooms: the team's lines (26 Dec 2026) ─────────────────────


def _team(sku: str, qty: float, price: float) -> QuoteItem:
    return _old(sku, None).model_copy(update={
        "qty": qty, "unit_price": price, "total": line_total(qty, price), "manual_override": True,
    })


def _flat(*items: QuoteItem, units: list[UnitBuild] | None = None):
    built, carried = build_draft_keeping(
        PID, UID, [_unit(None, None, _line("BAG-RIV-001", "10", "mq"))] if units is None else units, ROOMS,
        to_quote=False, current=CurrentQuote(items=list(items), rooms=[], manual_work=[]),
        archived_room_ids=set(), keep_archived=False, rest_of_home_quoted=False,
    )
    assert carried.empty
    return built


def test_without_rooms_the_team_line_replaces_the_computed_one_with_a_check() -> None:
    built = _flat(_team("BAG-RIV-001", 30, 80))
    assert [(i.sku, i.qty, i.unit_price, i.manual_override) for i in built.quote.items] == [
        ("BAG-RIV-001", 30, 80, True)
    ]
    assert built.quote.financials.subtotal == line_total(30, 80)
    assert [(w.message, w.room_id) for w in built.ai_warnings] == [(team_line_note("BAG-RIV-001"), None)]


def test_without_rooms_a_price_alone_needs_no_check() -> None:
    built = _flat(_team("BAG-RIV-001", 10, 80))
    assert built.quote.financials.subtotal == line_total(10, 80) and built.ai_warnings == []


def test_without_rooms_a_team_line_beside_a_computed_one_stays_beside_it() -> None:
    computed = _old("BAG-RIV-001", None)
    built = _flat(computed, _team("BAG-RIV-001", 2, 80))
    assert sorted((i.qty, i.manual_override) for i in built.quote.items) == [(2, True), (10, False)]


def test_without_rooms_and_without_units_no_line_is_kept() -> None:
    """A full chat clear starts again, as a cleared room does (D7)."""
    built = _flat(_team("BAG-RIV-001", 30, 80), units=[])
    assert built.quote.items == [] and built.ai_warnings == []


# ── Lines quoted by hand (L4, A2) ─────────────────────────────────────────────


def _by_hand_unit() -> Expansion:
    return Expansion(
        manual_work=[ManualWork("Porta scorrevole (da valutare)", "package", sku="INF-POR-002"),
                     ManualWork("Altro lavoro", "package")],
        warnings=[ExpansionWarning("admin_check", "da quotare a mano", ("INF-POR-002",))],
    )


@pytest.mark.parametrize("current", [
    CurrentQuote(items=[_old("INF-POR-002", "bagno1", override=True)], rooms=[], manual_work=[]),
    # Removed after the analysis: not the client asking for it again.
    CurrentQuote(
        items=[], rooms=[], manual_work=[], taken_out={("bagno1", "INF-POR-002"): utc_now() + timedelta(days=1)}
    ),
], ids=["a_team_line_has_no_hand_quoted_twin", "a_removed_line_does_not_come_back_by_hand"])
def test_a_work_by_hand_follows_what_the_team_did_to_its_code(current: CurrentQuote) -> None:
    left = without_removed(_by_hand_unit(), _spec("declared"), current, "bagno1")

    assert [w.work for w in left.manual_work] == ["Altro lavoro"]
    assert left.warnings == []


def _window_by_hand() -> Expansion:
    return Expansion(
        manual_work=[ManualWork("Finestra (da valutare)", "package", sku="INF-FIN-003")],
        warnings=[ExpansionWarning("admin_check", "da quotare a mano", ("INF-FIN-003",))],
    )


@pytest.mark.parametrize("current", [
    CurrentQuote(items=[_old("INF-FIN-001", "bagno1", override=True)], rooms=[], manual_work=[]),
    CurrentQuote(items=[], rooms=[], manual_work=[], taken_out={("bagno1", "INF-FIN-001"): utc_now()}),
], ids=["corrected", "removed"])
def test_a_work_by_hand_follows_the_team_on_the_code_it_replaces(current: CurrentQuote) -> None:
    left = without_removed(_window_by_hand(), _spec("declared"), current, "bagno1")

    assert left.manual_work == []
    [warning] = left.warnings
    assert warning.skus == ("INF-FIN-003",) and "INF-FIN-001" in warning.message


def test_a_removed_code_quoted_by_hand_and_proposed_again_is_told() -> None:
    taken_out = {("bagno1", "INF-POR-002"): utc_now() - timedelta(days=1)}
    current = CurrentQuote(items=[], rooms=[], manual_work=[], taken_out=taken_out)

    left = without_removed(_by_hand_unit(), _spec("declared"), current, "bagno1")

    assert [(w.kind, w.skus) for w in left.warnings] == [("taken_out_again", ("INF-POR-002",))]


def test_a_home_line_of_the_team_has_no_hand_quoted_twin_in_a_room() -> None:
    current = CurrentQuote(items=[_old("TERM-CAL-001", DEFAULT_ROOM_ID, override=True)], rooms=[], manual_work=[])
    boiler = Expansion(manual_work=[ManualWork("Caldaia (da valutare)", "price_book", sku="TERM-CAL-001")])

    assert without_removed(boiler, _spec("declared"), current, "bagno1").manual_work == []


def _window_spec(source: WindowSource) -> RoomInterventionSpec:
    row = StoredWindow(kind="finestra", count=2, width_m=1.2, height_m=1.4, opening="battente",
                       size_source=source, count_source=source)
    return RoomInterventionSpec.model_validate({
        "packages": [{"assembly_id": "ASM-INFISSI"}], "windows": [row.model_dump()],
        "library_version": "3.1.0", "generated_at": utc_now(),
    })


def test_the_card_recomputes_the_windows_from_the_stored_rows() -> None:
    library = load_library()
    assert library is not None

    expansion = expand_stored_spec(_window_spec("declared"), library, price_book_units())

    assert {line.sku: line.qty for line in expansion.lines}["INF-FIN-003"] == Decimal("3.36")


def test_the_range_of_the_windows_follows_where_their_size_comes_from() -> None:
    library = load_library()
    assert library is not None
    spread = {}
    for source in ("confirmed", "reserve"):
        spec = _window_spec(source)
        expansion = expand_stored_spec(spec, library, price_book_units())
        built = build_draft(PID, UID, [UnitBuild(section_id="bagno1", label="Bagno", expansion=expansion, spec=spec)],
                            ROOMS, to_quote=True)
        estimate = built.quote.estimate
        assert estimate is not None
        spread[source] = estimate.precision

    assert spread == {"confirmed": 90, "reserve": 70}  # the sill, quoted by hand, widens both


def test_disposal_in_a_room_without_new_windows_is_not_flagged() -> None:
    built = build_draft(PID, UID, [
        _unit("bagno1", "Bagno", _line("DEM-004", "1", origin="extra")),
        _unit("cucina1", "Cucina", _line("INF-FIN-003", "1.40")),
    ], ROOMS, to_quote=True)

    assert not any("smaltimento degli infissi" in w.message for w in built.ai_warnings)
