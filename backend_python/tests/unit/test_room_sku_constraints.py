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
from src.services.insight_engine import InsightAnalysis, PackageChoice, response_schema_for
from src.services.intervention_expansion import expand, resolve_measures
from src.services.room_sku_domain import allowed_skus, assembly_allowed, sku_allowed, sku_domain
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


# ── F-05: room domains ───────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def seed_skus() -> list[str]:
    return [str(item["sku"]) for item in price_book.seed_items()]


def _enums(schema: type[InsightAnalysis]) -> tuple[list[str], list[str]]:
    props = schema.model_json_schema()["$defs"]
    return props["SKUItemSuggestionSchema"]["properties"]["sku"]["enum"], \
        props["PackageChoiceSchema"]["properties"]["assembly_id"]["enum"]


@pytest.mark.parametrize(("sku", "room_type", "allowed"), [
    ("BAG-RIV-001", "bagno", True),
    ("BAG-RIV-001", "altro", True),
    ("BAG-RIV-001", "cucina", False),
    ("BAG-RIV-001", "corridoio", False),
    ("BAG-RIV-001", None, True),
    ("CUC-GAS-001", "soggiorno", True),
    ("CUC-GAS-001", "camera", False),
    ("CUC-GAS-001", "bagno", False),
    ("PAV-001", "corridoio", True),
])
def test_sku_allowed(sku: str, room_type: str | None, allowed: bool) -> None:
    assert sku_allowed(sku, room_type) is allowed


def test_sku_domain() -> None:
    assert sku_domain("BAG-RIV-001") == "bagno"
    assert sku_domain("CUC-GAS-001") == "cucina"
    assert sku_domain("PAV-001") is None


def test_kitchen_schema_has_no_bathroom_sku(library: AssemblyLibrary, seed_skus: list[str]) -> None:
    skus, packages = _enums(response_schema_for(library, seed_skus, room_type="cucina"))
    assert not [s for s in skus if s.startswith("BAG-")]
    assert "CUC-GAS-001" in skus
    assert "ASM-BAGNO-FULL" not in packages and "ASM-BAGNO-LIGHT" not in packages
    assert "ASM-CUCINA-FULL" in packages and "ASM-PAVIMENTO" in packages


def test_bathroom_schema_has_no_kitchen_package(library: AssemblyLibrary, seed_skus: list[str]) -> None:
    skus, packages = _enums(response_schema_for(library, seed_skus, room_type="bagno"))
    assert not [s for s in skus if s.startswith("CUC-")]
    assert "ASM-CUCINA-FULL" not in packages
    assert "BAG-RIV-001" in skus and "ASM-BAGNO-FULL" in packages


def test_no_room_type_keeps_everything(library: AssemblyLibrary, seed_skus: list[str]) -> None:
    skus, packages = _enums(response_schema_for(library, seed_skus))
    assert skus == sorted(seed_skus)
    assert packages == [a.id for a in library.assemblies]


def test_allowed_skus_are_sorted() -> None:
    assert allowed_skus(["PAV-001", "BAG-RIV-001", "CUC-GAS-001"], "camera") == ("PAV-001",)


def test_a_package_is_allowed_only_when_all_its_items_are(library: AssemblyLibrary) -> None:
    by_id = {a.id: a for a in library.assemblies}
    assert not assembly_allowed(by_id["ASM-BAGNO-FULL"], "cucina")
    assert assembly_allowed(by_id["ASM-BAGNO-FULL"], "altro")
    assert assembly_allowed(by_id["ASM-CUCINA-FULL"], "soggiorno")
    assert not assembly_allowed(by_id["ASM-CUCINA-FULL"], "corridoio")
    assert assembly_allowed(by_id["ASM-PAVIMENTO"], "corridoio")
