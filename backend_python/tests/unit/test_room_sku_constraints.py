"""P0.3 of the agents audit (3 Dec 2026): what a room's quote may contain.

F-03: the photo gives net measures and the library adds the scrap once.
F-05: bathroom (BAG-*) and kitchen (CUC-*) items and packages never land in the
wrong room: the model's schema does not offer them, and the expansion moves any
that still arrive to the work quoted by hand, with a check for the team.
"""
from decimal import Decimal

import pytest
from src.schemas.assembly_library import AssemblyLibrary
from src.services import assembly_library, price_book
from src.services.insight_engine import InsightAnalysis, PackageChoice
from src.services.intervention_expansion import expand, resolve_measures
from src.vision.measure_room import RoomMeasurements


@pytest.fixture(scope="module")
def library() -> AssemblyLibrary:
    assembly_library.reset_library_cache()
    loaded = assembly_library.load_library()
    assert loaded is not None
    return loaded


@pytest.fixture(scope="module")
def units() -> dict[str, str]:
    return {str(i["sku"]): str(i["unit"]) for i in price_book.seed_items()}


# ── F-03: scrap once ─────────────────────────────────────────────────────────


def test_net_photo_floor_gets_scrap_once(library: AssemblyLibrary, units: dict[str, str]) -> None:
    photo = RoomMeasurements(
        room_type="altro", estimated_floor_mq=6.0, estimated_walls_mq=20.0,
        estimated_ceiling_mq=6.0, estimated_perimeter_ml=10.0,
    )
    analysis = InsightAnalysis(summary="s", packages=[PackageChoice(assembly_id="ASM-PAVIMENTO")])
    expansion = expand(analysis, library, units, resolve_measures(analysis, None, photo))
    qty = {line.sku: line.qty for line in expansion.lines}
    assert qty["DEM-002"] == Decimal("6.00")
    assert qty["PAV-004"] == Decimal("6.00")
    assert qty["PAV-001"] == Decimal("6.30")
