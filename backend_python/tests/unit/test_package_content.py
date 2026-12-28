"""What the packages of the bundled library quote (card L4), with the bundled price book and rules."""
from collections.abc import Iterator
from decimal import Decimal

import pytest
from src.schemas.assembly_library import ElementAction
from src.schemas.intervention_spec import StoredMeasure, StoredPackage
from src.schemas.windows import WindowKind, WindowOpening
from src.services import price_book
from src.services.assembly_library import load_library
from src.services.insight_engine import WindowSaid
from src.services.intervention_expansion import Expansion, expand
from src.services.pricing_service import PricingService
from src.services.quote_build import UnitBuild, build_draft, build_draft_keeping, price_book_units
from src.services.quote_carry_over import CurrentQuote
from tests.unit.test_intervention_expansion import _analysis
from tests.unit.test_quote_build import PID, ROOMS, UID, _line, _unit
from tests.unit.test_quote_carry_over_specs import _spec

_BATH, _LIGHT_BATH = "ASM-BAGNO-FULL", "ASM-BAGNO-LIGHT"
# The technician's example: a 2 x 3 m bathroom tiled up to 2.10 m.
_BATH_MEASURES = {"mq": "6", "ml_perimetro": "10", "h_rivestimento": "2.1"}
_SANITARI_REMOUNT = "Rimontaggio dei sanitari esistenti"
_NEW_TUB_WORK = "Posa di vasca, sanitari e rubinetteria"
_FLOOR, _KITCHEN = "ASM-PAVIMENTO", "ASM-CUCINA-FULL"
_FLOOR_MEASURES = {"mq": "14", "ml_perimetro": "15"}
_KITCHEN_MEASURES = {"mq": "14", "ml_pensili": "5"}
_UNSURE_ABOUT_DEMOLITION = "non si sa se il pavimento va demolito: prevista la demolizione"
_MATERIALS = {"if_gres": "PAV-001", "if_parquet": "PAV-002", "if_resina": "PAV-005", "if_grandi_formati": "PAV-003"}


@pytest.fixture(autouse=True)
def _bundled_price_book() -> Iterator[None]:
    PricingService.reset_price_book_cache()
    PricingService.apply_price_book(price_book.seed_items(), version=1)
    yield
    PricingService.reset_price_book_cache()


def _expanded(
    assembly: str, *conditions: str, elements: dict[str, ElementAction] | None = None,
    extras: list[tuple[str, float]] | None = None, room_type: str = "bagno", **measures: str,
) -> Expansion:
    library = load_library()
    assert library is not None
    analysis = _analysis((assembly, list(conditions)), elements=elements, extras=extras)
    given = {name: Decimal(value) for name, value in (measures or _BATH_MEASURES).items()}
    return expand(analysis, library, price_book_units(), given, room_type=room_type)


def _skus(expansion: Expansion) -> set[str]:
    return {line.sku for line in expansion.lines}


def _works(expansion: Expansion) -> list[str]:
    return [work.work for work in expansion.manual_work]


def _checks(expansion: Expansion) -> list[str]:
    return [w.message for w in expansion.warnings if w.kind == "admin_check"]


@pytest.mark.parametrize("room", ["bagno1", None], ids=["with_rooms", "without_rooms"])
def test_the_technician_s_bathroom_costs_5310(room: str | None) -> None:
    unit = UnitBuild(room, "Bagno" if room else None, _expanded(_BATH), None)
    quote = build_draft(PID, UID, [unit], ROOMS if room else [], to_quote=bool(room)).quote

    assert {i.sku: (i.qty, i.total) for i in quote.items} == {
        sku: (qty, Decimal(total)) for sku, qty, total in (
            ("DEM-003", 21, "525"), ("DEM-002", 6, "150"), ("IMP-ID-001", 4, "1120"), ("IMP-EL-001", 3, "165"),
            ("MUR-004", 21, "420"), ("PAV-004", 6, "210"), ("PAV-001", 6, "300"), ("BAG-RIV-001", 21, "1050"),
            ("BAG-IMP-002", 1, "90"), ("BAG-PIATTO-001", 1, "250"), ("BAG-POSA-001", 1, "650"),
            ("SMAL-001", 1, "380"),
        )
    }
    assert len(quote.items) == 12
    assert quote.financials.subtotal == Decimal("5310.00")


def test_a_kept_shower_box_sends_the_fitting_by_hand() -> None:
    # Floor and walls stay too: the box really stays in place, and no tray is laid under it.
    kept: dict[str, ElementAction] = {"box_doccia": "keep", "pavimento": "keep", "rivestimento_pareti": "keep"}
    expansion = _expanded(_BATH, elements=kept)

    assert not {"BAG-POSA-001", "BAG-PIATTO-001"} & _skus(expansion)
    assert "Posa di Sanitari e Rubinetteria (da valutare)" in _works(expansion)


def test_a_reused_shower_box_keeps_the_new_tray() -> None:
    """The box comes off and goes back on a new tray: only the fitting goes by hand."""
    expansion = _expanded(_BATH, elements={"box_doccia": "reuse"})

    assert "BAG-PIATTO-001" in _skus(expansion) and "BAG-POSA-001" not in _skus(expansion)
    assert "Smontaggio e rimontaggio del box doccia esistente" in _works(expansion)


def test_the_tub_is_removed_only_when_asked() -> None:
    assert "DEM-007" not in _skus(_expanded(_BATH))
    assert "DEM-007" in _skus(_expanded(_BATH, "if_rimozione_vasca"))


@pytest.mark.parametrize(("action", "removed", "fitted", "remounted"), [
    ("replace", False, True, False), ("reuse", True, False, True), ("keep", False, False, False),
])
def test_the_sanitari_are_dismounted_only_to_put_them_back(
    action: ElementAction, removed: bool, fitted: bool, remounted: bool
) -> None:
    expansion = _expanded(_BATH, elements={"sanitari": action})

    # "keep" with floor and walls demolished is a reuse: they cannot stay in place.
    removed, remounted = removed or action == "keep", remounted or action == "keep"
    assert ("DEM-009" in _skus(expansion)) is removed
    assert ("BAG-POSA-001" in _skus(expansion)) is fitted
    assert (_SANITARI_REMOUNT in _works(expansion)) is remounted


def test_the_light_bathroom_goes_by_hand() -> None:
    expansion = _expanded(_LIGHT_BATH)

    assert expansion.lines == [] and expansion.missing_measures == []
    assert _works(expansion) == ["Rimozione, posa e allacci dei sanitari", "Posa della rubinetteria"]


@pytest.mark.parametrize(("element", "gone"), [
    ("sanitari", "Rimozione, posa e allacci dei sanitari"), ("rubinetteria", "Posa della rubinetteria"),
])
def test_a_kept_element_leaves_the_light_bathroom(element: str, gone: str) -> None:
    assert gone not in _works(_expanded(_LIGHT_BATH, elements={element: "keep"}))


@pytest.mark.parametrize(("room_type", "quoted"), [("bagno", True), ("altro", True), ("camera", False)])
def test_the_light_bathroom_is_for_bathrooms_only(room_type: str, quoted: bool) -> None:
    assert ("Posa della rubinetteria" in _works(_expanded(_LIGHT_BATH, room_type=room_type))) is quoted


def test_a_new_tub_sends_the_fitting_by_hand() -> None:
    expansion = _expanded(_BATH, "if_vasca_nuova")

    assert not {"BAG-POSA-001", "BAG-PIATTO-001"} & _skus(expansion)
    assert _NEW_TUB_WORK in _works(expansion)
    assert any("vasca" in check for check in _checks(expansion))
    assert _NEW_TUB_WORK not in _works(_expanded(_BATH))


def _floor(*conditions: str) -> Expansion:
    return _expanded(_FLOOR, *conditions, room_type="altro", **_FLOOR_MEASURES)


def _kitchen(*conditions: str) -> Expansion:
    return _expanded(_KITCHEN, *conditions, room_type="cucina", **_KITCHEN_MEASURES)


def _qty(expansion: Expansion) -> dict[str, Decimal]:
    return {line.sku: line.qty for line in expansion.lines}


def test_an_unknown_floor_is_demolished_and_flagged() -> None:
    expansion = _floor()

    assert _qty(expansion) == {
        "DEM-002": Decimal(14), "PAV-004": Decimal(14), "PAV-001": Decimal(14), "PAV-006": Decimal(15),
        "SMAL-001": Decimal("0.80"),
    }
    assert expansion.manual_work == []
    assert _UNSURE_ABOUT_DEMOLITION in [w.message for w in expansion.warnings]
    assert _UNSURE_ABOUT_DEMOLITION not in [w.message for w in _floor("if_demolizione").warnings]


def test_laying_over_the_floor_has_no_demolition() -> None:
    expansion = _floor("if_sopra_esistente")

    assert _skus(expansion) == {"PAV-001", "PAV-006"}
    assert _UNSURE_ABOUT_DEMOLITION not in [w.message for w in expansion.warnings]


def _new_floor(expansion: Expansion) -> set[str]:
    """The materials of the new floor, priced or quoted by hand (the large tiles)."""
    return set(_MATERIALS.values()) & (_skus(expansion) | {work.sku for work in expansion.manual_work if work.sku})


@pytest.mark.parametrize(("condition", "sku"), _MATERIALS.items())
def test_each_floor_material_has_its_own_line(condition: str, sku: str) -> None:
    assert _new_floor(_floor(condition)) == {sku}
    assert _new_floor(_kitchen(condition)) == {sku}


def test_parquet_has_no_separate_skirting() -> None:
    assert "PAV-006" not in _skus(_floor("if_parquet"))
    assert "PAV-006" in _skus(_floor("if_resina"))


def test_the_kitchen_extras_need_a_request() -> None:
    extras = {
        "if_induzione": "CUC-EL-001", "if_cappa": "CUC-EL-002", "if_cucina_da_buttare": "DEM-008",
        "if_cucina_da_rimontare": "DEM-010", "if_cottura_gas": "CUC-GAS-001",
    }
    plain = _qty(_kitchen())

    assert not set(extras.values()) & set(plain)
    assert (plain["CUC-ID-001"], plain["CUC-RIV-001"]) == (Decimal(1), Decimal(3))
    assert not {"IMP-ID-001", "PAV-006"} & set(plain)
    assert _kitchen().manual_work == []
    for condition, sku in extras.items():
        assert _qty(_kitchen(condition))[sku] == Decimal(1)


def test_the_kitchen_floor_has_the_same_choices() -> None:
    demolished, laid_over = _kitchen(), _kitchen("if_sopra_esistente")

    assert {"DEM-002", "PAV-004", "PAV-001", "SMAL-001"} <= _skus(demolished)
    assert _qty(demolished)["SMAL-001"] == Decimal("1.20")
    assert _UNSURE_ABOUT_DEMOLITION in [w.message for w in demolished.warnings]
    assert not {"DEM-002", "PAV-004", "SMAL-001"} & _skus(laid_over)
    assert "PAV-001" in _skus(laid_over)


@pytest.mark.parametrize("action", ["keep", "reuse"])
@pytest.mark.parametrize("condition", _MATERIALS)
def test_a_kept_kitchen_floor_has_no_new_floor(condition: str, action: ElementAction) -> None:
    expansion = _expanded(
        _KITCHEN, condition, elements={"pavimento": action}, room_type="cucina", **_KITCHEN_MEASURES
    )

    assert _new_floor(expansion) == set()


def test_no_package_line_has_waste() -> None:
    """The prices include the waste: the quantities are the real surfaces."""
    library = load_library()
    assert library is not None
    formulas = [item.qty_formula for a in library.assemblies for phase in a.phases for item in phase.skus]
    formulas += [rule.requires_qty_formula or "" for rule in library.dependency_rules]

    assert [f for f in formulas if "1.05" in f or "2.2" in f] == []


_WALLS, _HEATING, _INSULATION = "ASM-PARETI-BIANCHE", "ASM-RISCALDAMENTO", "ASM-ISOLAMENTO-TERMICO"
_DOORS, _WINDOWS, _ELECTRICS = "ASM-PORTE-INTERNE", "ASM-INFISSI", "ASM-IMPIANTO-ELETTRICO"
_UNSURE_ABOUT_WALLS = "il cliente non è sicuro dello stato delle pareti: prevista la rasatura con solo stucco"
_UNSURE_ABOUT_INSULATION = "il cliente non ha detto se l'isolamento è interno o esterno: previsto il cappotto esterno"


def _messages(expansion: Expansion) -> list[str]:
    return [w.message for w in expansion.warnings]


def _walls(*conditions: str) -> Expansion:
    return _expanded(_WALLS, *conditions, room_type="camera", mq_pareti="40")


def test_unknown_walls_get_the_filler_and_a_warning() -> None:
    expansion = _walls()

    assert _qty(expansion) == {"MUR-005": Decimal(40), "PIT-001": Decimal(40)}
    assert expansion.manual_work == []
    assert _UNSURE_ABOUT_WALLS in _messages(expansion)


@pytest.mark.parametrize(("conditions", "skus"), [
    (("if_stucco",), {"MUR-005", "PIT-001"}),
    (("if_rasatura_zl",), {"MUR-008", "PIT-001"}),
    (("if_solo_pittura",), {"PIT-001"}),
    (("if_intonaco_ammalorato", "if_stucco"), {"MUR-004", "MUR-005", "PIT-001"}),
])
def test_the_walls_are_prepared_as_the_client_says(conditions: tuple[str, ...], skus: set[str]) -> None:
    expansion = _walls(*conditions)

    assert _skus(expansion) == skus
    assert _UNSURE_ABOUT_WALLS not in _messages(expansion)


def test_fallen_plaster_alone_keeps_the_filler_and_the_warning() -> None:
    expansion = _walls("if_intonaco_ammalorato")

    assert _skus(expansion) == {"MUR-004", "MUR-005", "PIT-001"}
    assert _UNSURE_ABOUT_WALLS in _messages(expansion)


def _heating(*conditions: str) -> Expansion:
    return _expanded(_HEATING, *conditions, room_type="altro", mq="40", n_radiatori="5")


def test_new_radiators_do_not_bring_a_boiler() -> None:
    assert _qty(_heating("if_radiatori")) == {"TERM-RAD-002": Decimal(5)}
    assert _qty(_heating("if_cambio_caldaia")) == {"TERM-CAL-002": Decimal(1), "TERM-CAL-003": Decimal(1)}
    assert _heating().lines == []


def test_unspecified_insulation_is_external_and_warns() -> None:
    unsaid = _expanded(_INSULATION, room_type="altro", mq_pareti="30")
    inside = _expanded(_INSULATION, "if_interno", room_type="altro", mq_pareti="30")
    outside = _expanded(_INSULATION, "if_esterno", room_type="altro", mq_pareti="30")

    assert _qty(unsaid) == _qty(outside) == {"ISO-TERM-001": Decimal(30)}
    assert _qty(inside) == {"ISO-TERM-002": Decimal(30)}
    assert _UNSURE_ABOUT_INSULATION in _messages(unsaid)
    assert _UNSURE_ABOUT_INSULATION not in _messages(outside) + _messages(inside)
    assert unsaid.manual_work == inside.manual_work == []


def _doors(*conditions: str) -> Expansion:
    return _expanded(_DOORS, *conditions, room_type="altro", n_porte="2")


def test_the_doors_are_fitted_without_the_door() -> None:
    assert _qty(_doors())["INF-POR-004"] == Decimal(2)
    assert "INF-POR-001" not in _skus(_doors())
    assert "DEM-005" in _skus(_doors())


@pytest.mark.parametrize("sku", ["BAG-SAN-002", "INF-POR-002", "PAV-003", "MUR-002", "CS-002"])
def test_a_supply_nobody_confirmed_goes_by_hand(sku: str) -> None:
    expansion = _expanded(_WALLS, "if_solo_pittura", extras=[(sku, 2)], room_type="altro", mq_pareti="40")

    assert sku not in _skus(expansion)
    assert [work.sku for work in expansion.manual_work] == [sku]
    assert any(sku in check for check in _checks(expansion))


def test_wall_hung_toilet_and_sliding_doors_go_by_hand() -> None:
    sliding = _expanded(_DOORS, "if_scorrevole", extras=[("BAG-SAN-002", 1)], n_porte="2")

    assert not {"INF-POR-002", "BAG-SAN-002"} & _skus(sliding)
    assert {"INF-POR-002", "BAG-SAN-002"} == {work.sku for work in sliding.manual_work}


@pytest.mark.parametrize("corrected", [False, True], ids=["computed", "corrected_by_the_technician"])
def test_a_sliding_door_already_in_a_draft_goes_by_hand(corrected: bool) -> None:
    """Priced by the old library; a change in another room computes this one again."""
    spec = _spec(
        measures=[StoredMeasure(name="n_porte", value=2, source="declared")],
        packages=[StoredPackage(assembly_id=_DOORS, conditions=["if_scorrevole"])],
    )
    door = PricingService.create_quote_from_skus(
        PID, UID, [{"sku": "INF-POR-002", "qty": 2, "room_id": "bagno1"}]
    ).items[0]
    current = CurrentQuote(items=[door.model_copy(update={"manual_override": corrected})], rooms=[], manual_work=[])

    built, _ = build_draft_keeping(
        PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(), keep_archived=False,
        rest_of_home_quoted=False, stored_specs={"bagno1": spec},
    )

    priced = [(i.qty, i.manual_override) for i in built.quote.items if i.sku == "INF-POR-002"]
    by_hand = [work.work for work in built.manual_work if "INF-POR-002" in work.work]
    assert priced == ([(2, True)] if corrected else [])
    assert len(by_hand) == (0 if corrected else 1)


_CASEMENT = "Finestre in PVC a battente"
_COLOUR = "if_colore_non_standard"
_COLOUR_WARNING = "Infissi in colore non standard: il prezzo può salire fino al 30%, da verificare"
_PENDING = "prezzo in attesa dal tecnico"
_SILL = "Davanzale"


def _work(material: str) -> str:
    return f"Infissi {material} forniti e montati, con smaltimento dei vecchi (mq da misurare)"


def _window(
    count: int | None = 2, width: float | None = 1.20, height: float | None = 1.40,
    kind: WindowKind = "finestra", opening: WindowOpening | None = "battente",
) -> WindowSaid:
    return WindowSaid(kind=kind, count=count, width_m=width, height_m=height, opening=opening)


_FRENCH = _window(1, None, None, kind="porta_finestra")
_SLIDING = _window(opening="scorrevole")


def _windows(*conditions: str, rows: tuple[WindowSaid, ...] = (_window(),)) -> Expansion:
    library = load_library()
    assert library is not None
    analysis = _analysis((_WINDOWS, list(conditions))).model_copy(update={"windows": list(rows)})
    return expand(analysis, library, price_book_units(), {}, room_type="altro")


@pytest.mark.parametrize("conditions", [(), ("if_pvc",)], ids=["unsaid", "pvc"])
def test_new_windows_are_priced_by_the_square_metre(conditions: tuple[str, ...]) -> None:
    expansion = _windows(*conditions)

    assert _qty(expansion) == {
        "INF-FIN-003": Decimal("3.36"), "INF-CTR-001": Decimal(2), "MUR-004": Decimal("1.00"),
        "PIT-001": Decimal("3.00"),
    }
    assert _works(expansion) == [_SILL]
    defaulted = [w.message for w in expansion.warnings if w.kind == "choice_defaulted"]
    assert defaulted == ([] if conditions else ["Materiale degli infissi non indicato: previsto PVC"])
    assert not any("400 €/mq" in check for check in _checks(expansion))


@pytest.mark.parametrize(("condition", "material", "prices"), [
    ("if_alluminio", "alluminio", "914-933"), ("if_legno", "legno", "1264-1568"),
])
def test_aluminium_and_wood_wait_for_their_price(condition: str, material: str, prices: str) -> None:
    expansion = _windows(condition)

    assert "INF-FIN-003" not in _skus(expansion)
    assert _works(expansion) == [_work(f"in {material}"), _SILL]
    [note] = [check for check in _checks(expansion) if _PENDING in check]
    assert note == (
        f"Finestre a battente in {material}, 3,36 mq: {_PENDING}. Riferimento Prezzario Lazio 2023: "
        f"{prices} €/mq, controtelaio e smontaggio esclusi, minimo 1,50 mq"
    )


def test_sliding_pvc_windows_wait_for_their_price() -> None:
    expansion = _windows(rows=(_SLIDING,))

    assert "INF-FIN-003" not in _skus(expansion)
    assert _works(expansion) == [_work("scorrevoli in PVC"), _SILL]
    [note] = [check for check in _checks(expansion) if _PENDING in check]
    assert note.startswith(f"Finestre scorrevoli in PVC, 3,36 mq: {_PENDING}. Riferimento")
    assert "659-944 €/mq" in note
    assert [w.message for w in expansion.warnings if w.kind == "choice_defaulted"] == [
        "Materiale degli infissi non indicato: previsto PVC"
    ]


def test_french_windows_have_their_own_line() -> None:
    expansion = _windows("if_pvc", rows=(_window(), _FRENCH))

    qty = _qty(expansion)
    assert (qty["INF-FIN-003"], qty["INF-PFI-001"]) == (Decimal("3.36"), Decimal("2.40"))
    assert [line.sku for line in expansion.lines].count("INF-PFI-001") == 1


def test_no_french_windows_no_line() -> None:
    expansion = _windows()

    assert "INF-PFI-001" not in _skus(expansion)
    assert not any("INF-PFI-001" in w.message or "orte-finestre" in w.message for w in expansion.warnings)


def test_only_the_casement_windows_are_priced() -> None:
    door = _window(1, None, None, kind="porta_finestra", opening="scorrevole")

    expansion = _windows("if_pvc", rows=(_window(), door))

    assert _qty(expansion)["INF-FIN-003"] == Decimal("3.36")
    assert "INF-PFI-001" not in _skus(expansion)
    assert _works(expansion) == [_work("scorrevoli in PVC"), _SILL]
    [note] = [check for check in _checks(expansion) if _PENDING in check]
    assert note.startswith("Porte-finestre scorrevoli in PVC, 2,40 mq:")


def test_sliding_wood_windows_are_one_manual_work() -> None:
    expansion = _windows("if_legno", rows=(_SLIDING,))

    assert _works(expansion) == [_work("in legno"), _SILL]
    assert [check for check in _checks(expansion) if _PENDING in check] == [
        f"Finestre scorrevoli in legno, 3,36 mq: {_PENDING}"
    ]


def test_the_reserve_of_a_sliding_window_keeps_its_opening() -> None:
    expansion = _windows(rows=(_window(1, None, None, opening="scorrevole"),))

    assert "INF-FIN-003" not in _skus(expansion)
    assert any("Finestre scorrevoli in PVC, 1,40 mq" in check for check in _checks(expansion))
    assert "Finestre: misura non indicata, usata la riserva di 1,40 mq l'una" in _checks(expansion)


def test_priced_casement_windows_have_no_reference() -> None:
    assert not any("Riferimento" in check for check in _checks(_windows("if_pvc", rows=(_window(), _FRENCH))))


def test_mixed_materials_are_quoted_by_hand() -> None:
    expansion = _windows("if_pvc", "if_legno", rows=(_window(), _SLIDING))

    assert not {"INF-FIN-003", "INF-PFI-001"} & _skus(expansion)
    assert _works(expansion) == [_work("in PVC e legno"), _SILL]
    assert "Infissi in PVC e legno, 6,72 mq in tutto: dividere per materiale" in _checks(expansion)
    assert not any("Riferimento" in check for check in _checks(expansion))


def test_the_model_cannot_set_the_conditions_of_the_code() -> None:
    expansion = _windows("if_infissi_scorrevoli", "if_infissi_pvc_legno")

    assert _works(expansion) == [_SILL]
    assert "INF-FIN-003" in _skus(expansion)


def test_a_special_colour_is_flagged_and_keeps_the_quantities() -> None:
    plain = _windows("if_pvc", rows=(_window(), _FRENCH))
    special = _windows("if_pvc", _COLOUR, rows=(_window(), _FRENCH))

    assert _qty(special) == _qty(plain)
    raised = {line.sku for line in special.lines if line.range_high_extra}
    assert raised == {"INF-FIN-003", "INF-PFI-001"}
    assert {line.range_high_extra for line in special.lines} == {Decimal(0), Decimal("0.30")}
    assert _COLOUR_WARNING in _checks(special)
    assert _COLOUR_WARNING not in _checks(plain)
    assert not any(line.range_high_extra for line in plain.lines)


def test_a_special_colour_on_wood_windows_is_only_a_warning() -> None:
    expansion = _windows("if_legno", _COLOUR)

    assert _COLOUR_WARNING in _checks(expansion)
    assert not any(line.range_high_extra for line in expansion.lines)
    assert _works(expansion) == [_work("in legno"), _SILL]


def test_the_light_points_of_a_new_system_are_to_check() -> None:
    expansion = _expanded(_ELECTRICS, room_type="altro", mq="80")

    assert _qty(expansion) == {"IMP-EL-001": Decimal(12)}
    assert any("0,15" in check for check in _checks(expansion))


@pytest.mark.parametrize("sku", [
    "BAG-MOB-001", "CLIM-001", "CUC-EL-001", "DEM-005", "DEM-007", "ISO-TERM-002", "PAV-002", "SC-001", "SC-002",
    "TERM-PAV-001",
])
def test_every_uncertain_price_is_flagged(sku: str) -> None:
    expansion = _expanded(_WALLS, "if_solo_pittura", extras=[(sku, 1)], room_type="altro", mq_pareti="40")

    assert _qty(expansion)[sku] == Decimal(1)
    assert [w.skus for w in expansion.warnings if w.kind == "admin_check"] == [(sku,)]
