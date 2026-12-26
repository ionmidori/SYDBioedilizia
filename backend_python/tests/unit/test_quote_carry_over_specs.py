"""Deterministic TDD tests for pre-aggregation carry-over from SpecStore (P0.2 / F-01).

Covers the 4 accounting invariants from Section 5 of the audit plan plus admin
manual_override preservation and quote_tools wiring:
- Case A: Bagno (SMAL-001 0.69 + TERM-CAL-001 1) + Cucina re-analysis (SMAL-001 0.86)
  -> SMAL-001 = 2 containers (1.55 rounded once), TERM-CAL-001 preserved (qty=1).
- Case B: Cucina re-analysis removing demolitions -> SMAL-001 drops to 1 container
  (only Bagno's 0.69); removing all demolitions drops stale Generale SMAL-001.
- Case C: Carried Bagno (30 mq PAV-001) + new Soggiorno (25 mq PAV-001)
  -> NO automatic volume discount: both rooms keep the price-book unit price
  (discounts are reserved for the future admin discount system).
- Case D: Carried Bagno (estimated, ~€8,000) + new Ingresso (declared, ~€600)
  -> PriceEstimate precision reflects the dominant estimated weight, never scaled 14x.
"""
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from src.core.money import to_cents
from src.schemas.intervention_spec import (
    ClientRequest,
    RoomInterventionSpec,
    StoredExtraItem,
    StoredMeasure,
    StoredMeasureSource,
    StoredPackage,
)
from src.schemas.quote import QuoteItem
from src.schemas.room import DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, RoomSchema
from src.services.assembly_library import load_library
from src.services.insight_engine import InsightAnalysis
from src.services.intervention_expansion import ExpandedLine, Expansion, LineOrigin, expand
from src.services.pricing_service import PricingService
from src.services.quote_build import UnitBuild, build_draft, build_draft_keeping, price_book_units
from src.services.quote_carry_over import CurrentQuote
from src.services.spec_confirmation import analysis_from_spec, spec_measures
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from tests.unit.test_room_quote import _file, _project, _quote

PID = "project-carry-over-specs-1"
UID = "uid-carry-1"


def _room(room_id: str, label: str, room_type: str) -> RoomSchema:
    now = utc_now()
    return RoomSchema(room_id=room_id, label=label, room_type=room_type, created_at=now, updated_at=now)


ROOMS = [
    _room(DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, "altro"),
    _room("bagno1", "Bagno", "bagno"),
    _room("cucina1", "Cucina", "cucina"),
    _room("soggiorno1", "Soggiorno", "soggiorno"),
    _room("ingresso1", "Ingresso", "altro"),
]


def _line(sku: str, qty: str, *measures: str, origin: LineOrigin = "package") -> ExpandedLine:
    return ExpandedLine(sku=sku, qty=Decimal(qty), reasoning=f"serve {sku}", origin=origin, measures=measures)


def _unit(
    section_id: str,
    label: str,
    *lines: ExpandedLine,
    spec: RoomInterventionSpec | None = None,
) -> UnitBuild:
    return UnitBuild(section_id=section_id, label=label, expansion=Expansion(lines=list(lines)), spec=spec)


def _spec(
    *,
    measures: list[StoredMeasure] | None = None,
    packages: list[StoredPackage] | None = None,
    extra_items: list[StoredExtraItem] | None = None,
) -> RoomInterventionSpec:
    return RoomInterventionSpec(
        measures=measures or [],
        packages=packages or [],
        extra_items=extra_items or [],
        library_version="2.1.0",
        generated_at=utc_now(),
    )


def _current_from(built_quote_draft) -> CurrentQuote:
    return CurrentQuote(
        items=list(built_quote_draft.quote.items),
        rooms=list(built_quote_draft.quote.rooms),
        manual_work=list(built_quote_draft.manual_work),
    )


def _book_price(sku: str) -> float:
    for item in PricingService.load_price_book():
        if str(item["sku"]) == sku:
            return float(item["unit_price"])
    raise KeyError(sku)


def test_case_a_smal_fractions_summed_and_singleton_preserved() -> None:
    """Case A: Bagno (SMAL-001 0.69 + TERM-CAL-001 1) carried + Cucina (SMAL-001 0.86) new
    -> SMAL-001 = 2 containers (1.55 rounded once), TERM-CAL-001 preserved (qty=1)."""
    bagno_spec = _spec(
        extra_items=[
            StoredExtraItem(sku="BAG-SAN-001", qty=1),
            StoredExtraItem(sku="SMAL-001", qty=0.69),
            StoredExtraItem(sku="TERM-CAL-001", qty=1),
        ],
    )
    turn1 = build_draft(
        PID, UID,
        [_unit(
            "bagno1", "Bagno",
            _line("BAG-SAN-001", "1", origin="extra"),
            _line("SMAL-001", "0.69", origin="extra"),
            _line("TERM-CAL-001", "1", origin="extra"),
            spec=bagno_spec,
        )],
        ROOMS, to_quote=True,
    )
    current = _current_from(turn1)

    cucina_unit = _unit(
        "cucina1", "Cucina",
        _line("CUC-TOP-002", "3", origin="extra"),
        _line("SMAL-001", "0.86", origin="extra"),
    )
    built, carried = build_draft_keeping(
        PID, UID, [cucina_unit], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=False,
        stored_specs={"bagno1": bagno_spec},
    )

    smal = [i for i in built.quote.items if i.sku == "SMAL-001"]
    caldaia = [i for i in built.quote.items if i.sku == "TERM-CAL-001"]
    assert [(i.room_id, i.qty) for i in smal] == [(DEFAULT_ROOM_ID, 2.0)]
    assert [(i.room_id, i.qty) for i in caldaia] == [(DEFAULT_ROOM_ID, 1.0)]
    assert any(i.sku == "BAG-SAN-001" and i.room_id == "bagno1" for i in built.quote.items)
    assert any(i.sku == "CUC-TOP-002" and i.room_id == "cucina1" for i in built.quote.items)
    assert [r.room_id for r in built.quote.rooms] == ["bagno1", "cucina1", DEFAULT_ROOM_ID]
    assert [r.room_id for r in carried.rooms] == ["bagno1"]
    assert [i.sku for i in carried.items] == ["BAG-SAN-001"]
    assert built.quote.financials.subtotal == sum((i.total for i in built.quote.items), Decimal(0))


def test_case_a_carried_room_with_only_project_wide_skus_preserved() -> None:
    """Even if Bagno only produced project-wide SKUs (so current only had 'generale'),
    re-expanding its stored spec preserves both SMAL-001 share and TERM-CAL-001."""
    bagno_spec = _spec(
        extra_items=[
            StoredExtraItem(sku="SMAL-001", qty=0.69),
            StoredExtraItem(sku="TERM-CAL-001", qty=1),
        ],
    )
    turn1 = build_draft(
        PID, UID,
        [_unit(
            "bagno1", "Bagno",
            _line("SMAL-001", "0.69", origin="extra"),
            _line("TERM-CAL-001", "1", origin="extra"),
            spec=bagno_spec,
        )],
        ROOMS, to_quote=True,
    )
    current = _current_from(turn1)

    cucina_unit = _unit(
        "cucina1", "Cucina",
        _line("CUC-TOP-002", "3", origin="extra"),
        _line("SMAL-001", "0.86", origin="extra"),
    )
    built, _ = build_draft_keeping(
        PID, UID, [cucina_unit], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=False,
        stored_specs={"bagno1": bagno_spec},
    )

    assert [(i.room_id, i.qty) for i in built.quote.items if i.sku == "SMAL-001"] == [(DEFAULT_ROOM_ID, 2.0)]
    assert [(i.room_id, i.qty) for i in built.quote.items if i.sku == "TERM-CAL-001"] == [(DEFAULT_ROOM_ID, 1.0)]


def test_case_b_removing_demolitions_lowers_smal_containers() -> None:
    """Case B: Turn 1 had Bagno (0.69) + Cucina (0.86) = 2 containers.
    Turn 2 re-analyses Cucina without demolitions -> SMAL-001 drops to 1 container."""
    bagno_spec = _spec(
        extra_items=[
            StoredExtraItem(sku="BAG-SAN-001", qty=1),
            StoredExtraItem(sku="SMAL-001", qty=0.69),
            StoredExtraItem(sku="TERM-CAL-001", qty=1),
        ],
    )
    turn1 = build_draft(
        PID, UID,
        [
            _unit(
                "bagno1", "Bagno",
                _line("BAG-SAN-001", "1", origin="extra"),
                _line("SMAL-001", "0.69", origin="extra"),
                _line("TERM-CAL-001", "1", origin="extra"),
                spec=bagno_spec,
            ),
            _unit(
                "cucina1", "Cucina",
                _line("CUC-TOP-002", "3", origin="extra"),
                _line("SMAL-001", "0.86", origin="extra"),
            ),
        ],
        ROOMS, to_quote=True,
    )
    assert [(i.room_id, i.qty) for i in turn1.quote.items if i.sku == "SMAL-001"] == [(DEFAULT_ROOM_ID, 2.0)]
    current = _current_from(turn1)

    cucina_no_demo = _unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))
    built, _ = build_draft_keeping(
        PID, UID, [cucina_no_demo], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=False,
        stored_specs={"bagno1": bagno_spec},
    )

    assert [(i.room_id, i.qty) for i in built.quote.items if i.sku == "SMAL-001"] == [(DEFAULT_ROOM_ID, 1.0)]
    assert [(i.room_id, i.qty) for i in built.quote.items if i.sku == "TERM-CAL-001"] == [(DEFAULT_ROOM_ID, 1.0)]


def test_case_b_removing_all_demolitions_drops_stale_generale_smal() -> None:
    """When no room produces SMAL-001 anymore and all rooms are accounted for via specs,
    the stale AI SMAL-001 in Generale is removed."""
    bagno_spec = _spec(extra_items=[StoredExtraItem(sku="BAG-SAN-001", qty=1)])
    turn1 = build_draft(
        PID, UID,
        [
            _unit("bagno1", "Bagno", _line("BAG-SAN-001", "1", origin="extra"), spec=bagno_spec),
            _unit(
                "cucina1", "Cucina",
                _line("CUC-TOP-002", "3", origin="extra"),
                _line("SMAL-001", "0.5", origin="extra"),
            ),
        ],
        ROOMS, to_quote=True,
    )
    assert any(i.sku == "SMAL-001" for i in turn1.quote.items)
    current = _current_from(turn1)

    cucina_no_demo = _unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))
    built, _ = build_draft_keeping(
        PID, UID, [cucina_no_demo], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=False,
        stored_specs={"bagno1": bagno_spec},
    )

    assert [i for i in built.quote.items if i.sku == "SMAL-001"] == []
    assert DEFAULT_ROOM_ID not in [r.room_id for r in built.quote.rooms]


def test_case_c_no_automatic_volume_discount_across_carried_and_new_rooms() -> None:
    """Case C: Bagno (30 mq PAV-001) carried + Soggiorno (25 mq PAV-001) new
    -> NO automatic volume discount: both rooms keep the base price-book unit price."""
    base_price = _book_price("PAV-001")

    bagno_spec = _spec(extra_items=[StoredExtraItem(sku="PAV-001", qty=30)])
    turn1 = build_draft(
        PID, UID,
        [_unit("bagno1", "Bagno", _line("PAV-001", "30", origin="extra"), spec=bagno_spec)],
        ROOMS, to_quote=True,
    )
    assert turn1.quote.items[0].unit_price == base_price
    current = _current_from(turn1)

    soggiorno_unit = _unit("soggiorno1", "Soggiorno", _line("PAV-001", "25", origin="extra"))
    built, _ = build_draft_keeping(
        PID, UID, [soggiorno_unit], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=False,
        stored_specs={"bagno1": bagno_spec},
    )

    pav_by_room = {i.room_id: i.unit_price for i in built.quote.items if i.sku == "PAV-001"}
    assert pav_by_room == {"bagno1": base_price, "soggiorno1": base_price}


def test_case_d_price_estimate_reflects_carried_room_uncertainty() -> None:
    """Case D: Bagno estimated (~€8,000) carried + Ingresso declared (~€600) new
    -> precision reflects the dominant estimated weight, matching a full-home build."""
    def _spec_with_source(mq: float, source: StoredMeasureSource) -> RoomInterventionSpec:
        return _spec(
            measures=[StoredMeasure(name="mq", value=mq, source=source)],
            packages=[StoredPackage(assembly_id="ASM-PAVIMENTO", conditions=["if_rimozione_vecchio"])],
        )

    bagno_spec = _spec_with_source(80.0, "estimated")  # ~€8k+ with ±25% uncertainty
    ingresso_spec = _spec_with_source(6.0, "declared")  # ~€600 with ±10% uncertainty

    # Reference: building both rooms together in one shot.
    library = load_library()
    assert library is not None
    book_units = price_book_units()
    bagno_exp = expand(analysis_from_spec(bagno_spec, ""), library, book_units, spec_measures(bagno_spec))
    ingresso_exp = expand(analysis_from_spec(ingresso_spec, ""), library, book_units, spec_measures(ingresso_spec))

    bagno_unit = UnitBuild(section_id="bagno1", label="Bagno", expansion=bagno_exp, spec=bagno_spec)
    ingresso_unit = UnitBuild(section_id="ingresso1", label="Ingresso", expansion=ingresso_exp, spec=ingresso_spec)

    reference = build_draft(PID, UID, [bagno_unit, ingresso_unit], ROOMS, to_quote=True)
    turn1 = build_draft(PID, UID, [bagno_unit], ROOMS, to_quote=True)
    current = _current_from(turn1)

    carried_built, _ = build_draft_keeping(
        PID, UID, [ingresso_unit], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=False,
        stored_specs={"bagno1": bagno_spec},
    )

    assert reference.quote.estimate is not None
    assert carried_built.quote.estimate is not None
    assert carried_built.quote.estimate.precision == reference.quote.estimate.precision
    assert carried_built.quote.estimate.low == reference.quote.estimate.low
    assert carried_built.quote.estimate.high == reference.quote.estimate.high
    # Dominant estimated weight (~75), definitely not 90 from Ingresso's declared scaled up.
    assert carried_built.quote.estimate.precision <= 80


def test_manual_override_on_carried_room_and_generale_preserved() -> None:
    """Admin manual_override lines in a carried room (edited price or added SKU) and in
    Generale survive pre-aggregation spec carry-over untouched."""
    base_price = _book_price("PAV-001")

    bagno_spec = _spec(extra_items=[StoredExtraItem(sku="PAV-001", qty=30)])
    admin_pav = QuoteItem(
        sku="PAV-001", description="Posa parquet speciale admin", unit="mq",
        qty=30, unit_price=120.0, total=Decimal("3600.00"),
        room_id="bagno1", manual_override=True,
    )
    admin_custom = QuoteItem(
        sku="ADMIN-001", description="Voce extra admin bagno", unit="cad",
        qty=1, unit_price=450.0, total=Decimal("450.00"),
        room_id="bagno1", manual_override=True,
    )
    admin_gen = QuoteItem(
        sku="ADMIN-GEN", description="Voce extra admin generale", unit="cad",
        qty=1, unit_price=300.0, total=Decimal("300.00"),
        room_id=DEFAULT_ROOM_ID, manual_override=True,
    )
    current = CurrentQuote(
        items=[admin_pav, admin_custom, admin_gen],
        rooms=[],
        manual_work=[],
    )

    soggiorno_unit = _unit("soggiorno1", "Soggiorno", _line("PAV-001", "25", origin="extra"))
    built, _ = build_draft_keeping(
        PID, UID, [soggiorno_unit], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(),
        keep_archived=False, rest_of_home_quoted=False,
        stored_specs={"bagno1": bagno_spec},
    )

    bagno_pav = next(i for i in built.quote.items if i.room_id == "bagno1" and i.sku == "PAV-001")
    soggiorno_pav = next(i for i in built.quote.items if i.room_id == "soggiorno1" and i.sku == "PAV-001")
    assert (bagno_pav.unit_price, bagno_pav.total, bagno_pav.manual_override) == (120.0, Decimal("3600.00"), True)
    assert soggiorno_pav.unit_price == base_price
    assert any(i.sku == "ADMIN-001" and i.room_id == "bagno1" and i.manual_override for i in built.quote.items)
    assert any(i.sku == "ADMIN-GEN" and i.room_id == DEFAULT_ROOM_ID and i.manual_override for i in built.quote.items)
    assert built.quote.financials.subtotal == sum((to_cents(i.total) for i in built.quote.items), Decimal(0))


async def test_quote_tools_passes_stored_specs_for_pre_aggregation_carry_over() -> None:
    """suggest_quote_items wires stored_specs into build_draft_keeping so untouched rooms
    with specs merge SMAL-001 and preserve singletons in Generale."""
    bagno_spec = _spec(
        extra_items=[
            StoredExtraItem(sku="BAG-SAN-001", qty=1),
            StoredExtraItem(sku="SMAL-001", qty=0.69),
            StoredExtraItem(sku="TERM-CAL-001", qty=1),
        ],
    )
    turn1 = build_draft(
        PID, UID,
        [_unit(
            "bagno1", "Bagno",
            _line("BAG-SAN-001", "1", origin="extra"),
            _line("SMAL-001", "0.69", origin="extra"),
            _line("TERM-CAL-001", "1", origin="extra"),
            spec=bagno_spec,
        )],
        ROOMS[:3], to_quote=True,
    )
    current = _current_from(turn1)

    cucina_analysis = InsightAnalysis.model_validate({
        "summary": "Top cucina e demolizioni",
        "completeness_score": 0.9,
        "suggestions": [
            {"sku": "CUC-TOP-002", "qty": 3, "ai_reasoning": "Top"},
            {"sku": "SMAL-001", "qty": 0.86, "ai_reasoning": "Macerie cucina"},
        ],
    })
    with _project(
        rooms=ROOMS[:3],
        files=[_file("f_cucina", "cucina1")],
        history=[{"role": "user", "content": "In cucina un top in quarzo con demolizioni", "room_id": "cucina1"}],
        analyses={"Cucina": cucina_analysis},
        specs={"bagno1": bagno_spec},
    ) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=None)):
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert [(i.room_id, i.qty) for i in quote.items if i.sku == "SMAL-001"] == [(DEFAULT_ROOM_ID, 2.0)]
    assert [(i.room_id, i.qty) for i in quote.items if i.sku == "TERM-CAL-001"] == [(DEFAULT_ROOM_ID, 1.0)]


def test_a_carried_room_keeps_its_warnings() -> None:
    """A room nobody analysed is computed again from its spec: checked again too."""
    drains = ClientRequest(intent="do_not_touch", element="scarichi", words="gli scarichi restano")
    bagno = _spec(extra_items=[StoredExtraItem(sku="IMP-ID-003", qty=1)]).model_copy(
        update={"client_requests": [drains]}
    )
    first = build_draft(
        PID, UID, [_unit("bagno1", "Bagno", _line("IMP-ID-003", "1", origin="extra"), spec=bagno)], ROOMS, to_quote=True,
    )
    built, carried = build_draft_keeping(
        PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))], ROOMS,
        to_quote=True, current=_current_from(first), archived_room_ids=set(), keep_archived=False,
        rest_of_home_quoted=False, stored_specs={"bagno1": bagno},
    )
    for warnings in (built.ai_warnings, carried.warnings):
        [warning] = [w for w in warnings if w.kind == "constraint_violated"]
        assert (warning.room_id, warning.skus) == ("bagno1", ["IMP-ID-003"])


def test_a_carried_room_leaves_out_the_drain_the_client_rules_out() -> None:
    """Computed again next to another room's works: the drain its quote does not have stays out."""
    drains = ClientRequest(intent="keep", element="scarichi", words="gli scarichi restano")
    bagno = _spec(extra_items=[StoredExtraItem(sku="IMP-ID-003", qty=1), StoredExtraItem(sku="IMP-ID-004", qty=1)])
    bagno = bagno.model_copy(update={"client_requests": [drains]})
    first = build_draft(
        PID, UID, [_unit("bagno1", "Bagno", _line("IMP-ID-004", "1", origin="extra"), spec=bagno)], ROOMS, to_quote=True,
    )
    built, _ = build_draft_keeping(
        PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))], ROOMS,
        to_quote=True, current=_current_from(first), archived_room_ids=set(), keep_archived=False,
        rest_of_home_quoted=False, stored_specs={"bagno1": bagno},
    )
    assert [i.sku for i in built.quote.items if i.room_id == "bagno1"] == ["IMP-ID-004"]
    assert [w.kind for w in built.ai_warnings if w.room_id == "bagno1"] == ["constraint_applied"]
