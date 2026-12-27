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
