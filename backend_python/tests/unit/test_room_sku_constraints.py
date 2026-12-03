"""P0.3 of the agents audit (3 Dec 2026): what a room's quote may contain.

F-03: the photo gives net measures and the library adds the scrap once.
F-05: bathroom (BAG-*) and kitchen (CUC-*) items and packages never land in the
wrong room: the model's schema does not offer them, and the expansion moves any
that still arrive to the work quoted by hand, with a check for the team.
"""
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from src.schemas.assembly_library import AssemblyLibrary
from src.schemas.intervention_spec import RoomInterventionSpec, StoredExtraItem
from src.services import assembly_library, price_book
from src.services.insight_engine import InsightAnalysis, PackageChoice, SKUItemSuggestion, response_schema_for
from src.services.intervention_expansion import ManualWork, expand, resolve_measures
from src.services.quote_build import expand_stored_spec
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


# ── F-05: the expansion's guard ──────────────────────────────────────────────


def _extra(sku: str, qty: float, why: str) -> InsightAnalysis:
    return InsightAnalysis(summary="s", suggestions=[SKUItemSuggestion(sku=sku, qty=qty, ai_reasoning=why)])


def test_bathroom_tile_in_kitchen_becomes_manual_work(library: AssemblyLibrary, units: dict[str, str]) -> None:
    expansion = expand(_extra("BAG-RIV-001", 3.0, "Paraschizzi in ceramica"), library, units, {}, room_type="cucina")
    assert "BAG-RIV-001" not in {line.sku for line in expansion.lines}
    assert expansion.manual_work == [ManualWork("Paraschizzi in ceramica (da valutare)", "client_request")]
    checks = [w for w in expansion.warnings if w.kind == "admin_check"]
    assert [w.skus for w in checks] == [("BAG-RIV-001",)]
    assert "cucina" in checks[0].message and "bagno" in checks[0].message


def test_bathroom_package_in_kitchen_is_not_expanded(library: AssemblyLibrary, units: dict[str, str]) -> None:
    analysis = InsightAnalysis(summary="s", packages=[PackageChoice(assembly_id="ASM-BAGNO-FULL")])
    expansion = expand(analysis, library, units, {"mq": Decimal("6")}, room_type="cucina")
    assert expansion.lines == []
    assert [m.origin for m in expansion.manual_work] == ["package"]
    assert [w.kind for w in expansion.warnings] == ["admin_check"]


@pytest.mark.parametrize("room_type", [None, "bagno", "altro"])
def test_same_lines_where_the_items_belong(
    library: AssemblyLibrary, units: dict[str, str], room_type: str | None
) -> None:
    analysis = InsightAnalysis(
        summary="s", packages=[PackageChoice(assembly_id="ASM-BAGNO-FULL")],
        suggestions=[SKUItemSuggestion(sku="BAG-IMP-001", qty=4, ai_reasoning="impermeabilizzazione")],
    )
    measures = {"mq": Decimal("6")}
    expected = expand(analysis, library, units, measures)
    assert expand(analysis, library, units, measures, room_type=room_type) == expected
    assert {"BAG-RIV-001", "BAG-IMP-001"} <= {line.sku for line in expected.lines}


def test_kitchen_sku_allowed_in_living_room(library: AssemblyLibrary, units: dict[str, str]) -> None:
    expansion = expand(_extra("CUC-GAS-001", 1, "piano a gas"), library, units, {}, room_type="soggiorno")
    assert [line.sku for line in expansion.lines] == ["CUC-GAS-001"]
    assert expansion.manual_work == []


def test_stored_spec_with_wrong_sku_is_fixed_on_reexpansion(library: AssemblyLibrary, units: dict[str, str]) -> None:
    spec = RoomInterventionSpec(
        extra_items=[StoredExtraItem(sku="BAG-RIV-001", qty=3)],
        library_version=library.version, generated_at=datetime(2026, 12, 3, tzinfo=UTC),
    )
    expansion = expand_stored_spec(spec, library, units, room_type="cucina")
    assert "BAG-RIV-001" not in {line.sku for line in expansion.lines}
    assert [m.origin for m in expansion.manual_work] == ["client_request"]
    assert expand_stored_spec(spec, library, units).lines, "without a room type nothing changes"


def test_stored_wrong_room_items_each_get_their_own_manual_line(
    library: AssemblyLibrary, units: dict[str, str]
) -> None:
    """Review finding: a stored spec has no model reasoning: each item still says what it is."""
    spec = RoomInterventionSpec(
        extra_items=[StoredExtraItem(sku="BAG-RIV-001", qty=3), StoredExtraItem(sku="BAG-MOB-001", qty=1)],
        library_version=library.version, generated_at=datetime(2026, 12, 3, tzinfo=UTC),
    )
    works = [m.work for m in expand_stored_spec(spec, library, units, room_type="cucina").manual_work]
    assert len(works) == 2
    assert "BAG-RIV-001" in works[0] and "BAG-MOB-001" in works[1]
    assert all("ultima analisi" not in w for w in works)
