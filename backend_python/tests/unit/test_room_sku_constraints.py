"""P0.3 of the agents audit (3 Dec 2026): what a room's quote may contain.

F-03: the photo gives net measures and the library adds the scrap once.
F-05: bathroom (BAG-*) and kitchen (CUC-*) items and packages never land in the
wrong room: the model's schema does not offer them, and the expansion moves any
that still arrive to the work quoted by hand, with a check for the team.
"""
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from src.repositories import spec_store
from src.schemas.assembly_library import Assembly, AssemblyLibrary
from src.schemas.intervention_spec import RoomInterventionSpec, StoredExtraItem, StoredMeasure
from src.schemas.room import RoomSchema
from src.services import assembly_library
from src.services.insight_engine import (
    InsightAnalysis,
    InsightEngine,
    PackageChoice,
    SKUItemSuggestion,
    response_schema_for,
)
from src.services.intervention_expansion import ManualWork, expand, resolve_measures
from src.services.pricing_service import PricingService
from src.services.quote_build import expand_stored_spec
from src.services.room_sku_domain import allowed_skus, assembly_allowed, sku_allowed, sku_domain
from src.vision.measure_room import RoomMeasurements
from tests.unit.new_price_book import new_book

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")


@pytest.fixture(scope="module")
def library() -> AssemblyLibrary:
    assembly_library.reset_library_cache()
    loaded = assembly_library.load_library()
    assert loaded is not None
    return loaded


@pytest.fixture(scope="module")
def units() -> dict[str, str]:
    return {str(i["sku"]): str(i["unit"]) for i in new_book()}


# ── F-03: scrap never twice ─────────────────────────────────────────────────────────


def test_net_photo_floor_is_quoted_without_scrap(library: AssemblyLibrary, units: dict[str, str]) -> None:
    photo = RoomMeasurements(
        room_type="altro", estimated_floor_mq=6.0, estimated_walls_mq=20.0,
        estimated_ceiling_mq=6.0, estimated_perimeter_ml=10.0,
    )
    analysis = InsightAnalysis(summary="s", packages=[PackageChoice(assembly_id="ASM-PAVIMENTO")])
    expansion = expand(analysis, library, units, resolve_measures(analysis, None, photo))
    qty = {line.sku: line.qty for line in expansion.lines}
    assert qty["DEM-002"] == Decimal("6.00")
    assert qty["PAV-004"] == Decimal("6.00")
    assert qty["PAV-001"] == Decimal("6.00")  # the price includes the waste


# ── F-05: room domains ───────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def seed_skus() -> list[str]:
    return [str(item["sku"]) for item in new_book()]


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


# ── Deferred minors of the P0.3 review ───────────────────────────────────────


def test_package_warning_says_where_it_went(library: AssemblyLibrary, units: dict[str, str]) -> None:
    analysis = InsightAnalysis(summary="s", packages=[PackageChoice(assembly_id="ASM-BAGNO-FULL")])
    expansion = expand(analysis, library, units, {"mq": Decimal("6")}, room_type="cucina")
    message = expansion.warnings[0].message
    assert "non inserito" not in message
    assert "spostato nei lavori da valutare" in message


def test_the_kitchen_prompt_lists_no_bathroom_item_or_package() -> None:
    engine = InsightEngine.__new__(InsightEngine)
    kitchen_book = engine._build_price_book_prompt("cucina")
    kitchen_packages = engine._build_assembly_prompt("cucina")
    assert "`BAG-" not in kitchen_book and "`CUC-GAS-001`" in kitchen_book
    assert "ASM-BAGNO-FULL" not in kitchen_packages and "ASM-CUCINA-FULL" in kitchen_packages
    assert "`BAG-RIV-001`" in engine._build_price_book_prompt()
    assert "ASM-BAGNO-FULL" in engine._build_assembly_prompt()


async def test_the_analysis_prompt_follows_the_room_type(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = InsightEngine.__new__(InsightEngine)
    seen: list[str | None] = []
    monkeypatch.setattr(engine, "_build_price_book_prompt", lambda room_type=None: seen.append(room_type) or "")
    monkeypatch.setattr(engine, "_build_assembly_prompt", lambda room_type=None: seen.append(room_type) or "")
    monkeypatch.setattr(PricingService, "ensure_fresh", AsyncMock())
    monkeypatch.setattr(engine, "_generate", AsyncMock(side_effect=RuntimeError("stop")))
    with pytest.raises(Exception):  # noqa: B017 - only the prompt building matters here
        await engine.analyze_project_for_quote([{"role": "user", "content": "x"}], room_type="cucina")
    assert seen == ["cucina", "cucina"]


def _old_stored_spec(**extra: object) -> dict[str, object]:
    """A spec as stored before P0.3: photo measures with +5%, no `photo_net`."""
    return {
        "measures": [
            {"name": "mq", "value": 6.7, "source": "photo"},
            {"name": "mq_pareti", "value": 21.0, "source": "declared"},
        ],
        "packages": [{"assembly_id": "ASM-PAVIMENTO", "conditions": []}],
        "library_version": "2.1.0", "generated_at": "2026-11-20T00:00:00Z", **extra,
    }


def test_an_old_stored_spec_gets_the_scrap_once() -> None:
    spec = RoomInterventionSpec.from_stored(_old_stored_spec())
    measures = {m.name: m.value for m in spec.measures}
    assert measures == {"mq": 6.38, "mq_pareti": 21.0}  # only the photo measure: the client's is net
    assert spec.photo_net is True
    check = next(c for c in spec.admin_checks if c.measure == "mq")
    assert "6,70" in check.message and "6,38" in check.message


def test_a_new_stored_spec_is_read_as_it_is() -> None:
    spec = RoomInterventionSpec.from_stored(_old_stored_spec(photo_net=True))
    assert {m.name: m.value for m in spec.measures}["mq"] == 6.7
    assert spec.admin_checks == []
    written = spec.model_dump(mode="json")
    assert written["photo_net"] is True
    assert RoomInterventionSpec.from_stored(written) == spec


def test_a_room_reads_its_old_spec_net() -> None:
    now = datetime(2026, 12, 3, tzinfo=UTC)
    room = RoomSchema.model_validate({
        "room_id": "c1", "label": "Cucina", "room_type": "cucina", "created_at": now, "updated_at": now,
        "intervention_spec": _old_stored_spec(),
    })
    assert room.intervention_spec is not None
    assert {m.name: m.value for m in room.intervention_spec.measures}["mq"] == 6.38


def test_the_spec_store_reads_old_specs_net() -> None:
    spec = spec_store._valid("c1", _old_stored_spec())
    assert spec is not None and {m.name: m.value for m in spec.measures}["mq"] == 6.38


def test_a_spec_built_in_code_is_not_converted() -> None:
    spec = RoomInterventionSpec(
        measures=[StoredMeasure(name="mq", value=6.4, source="photo")],
        library_version="2.1.0", generated_at=datetime(2026, 12, 3, tzinfo=UTC),
    )
    assert spec.measures[0].value == 6.4 and spec.photo_net is True


def test_a_package_for_the_bathroom_is_not_offered_in_a_bedroom() -> None:
    """A package may name its rooms (L4): one with no BAG- line would fit anywhere."""
    light = Assembly(
        id="ASM-T", name="Bagno leggero", description="t", triggers=["t"], questions_required=[], phases=[],
        room_types=["bagno", "altro"],
    )
    assert [assembly_allowed(light, room) for room in ("camera", "bagno", None)] == [False, True, True]
