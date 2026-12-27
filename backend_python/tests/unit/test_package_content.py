"""What the packages of the bundled library quote (card L4), with the bundled price book and rules."""
from collections.abc import Iterator
from decimal import Decimal

import pytest
from src.schemas.assembly_library import ElementAction
from src.services import price_book
from src.services.assembly_library import load_library
from src.services.intervention_expansion import Expansion, expand
from src.services.pricing_service import PricingService
from src.services.quote_build import UnitBuild, build_draft, price_book_units
from tests.unit.test_intervention_expansion import _analysis
from tests.unit.test_quote_build import PID, ROOMS, UID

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
    room_type: str = "bagno", **measures: str,
) -> Expansion:
    library = load_library()
    assert library is not None
    analysis = _analysis((assembly, list(conditions)), elements=elements)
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


@pytest.mark.parametrize(("condition", "sku"), _MATERIALS.items())
def test_each_floor_material_has_its_own_line(condition: str, sku: str) -> None:
    assert set(_MATERIALS.values()) & _skus(_floor(condition)) == {sku}
    assert set(_MATERIALS.values()) & _skus(_kitchen(condition)) == {sku}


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

    assert not set(_MATERIALS.values()) & _skus(expansion)


def test_no_package_line_has_waste() -> None:
    """The prices include the waste: the quantities are the real surfaces."""
    library = load_library()
    assert library is not None
    formulas = [item.qty_formula for a in library.assemblies for phase in a.phases for item in phase.skus]
    formulas += [rule.requires_qty_formula or "" for rule in library.dependency_rules]

    assert [f for f in formulas if "1.05" in f or "2.2" in f] == []
