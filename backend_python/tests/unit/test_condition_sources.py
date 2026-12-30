"""A condition of a choice the card shows holds only with a source the code accepts."""
import pytest

from src.schemas.intervention_spec import RoomInterventionSpec, StoredPackage
from src.services.assembly_library import load_library
from src.services.condition_sources import with_sourced_conditions
from src.services.insight_engine import InsightAnalysis, response_schema_for

LIBRARY = load_library()
assert LIBRARY is not None

FLOOR = "ASM-PAVIMENTO"
WALLS = "ASM-PARETI-BIANCHE"
SAID = ["Rifai il pavimento del salotto, 20 mq", "Lo vorrei in parquet, per favore!"]


def _analysis(assembly_id: str, conditions: list[str], sources: list[dict] | None = None, requests=()) -> InsightAnalysis:
    return InsightAnalysis.model_validate({
        "summary": "x",
        "packages": [{"assembly_id": assembly_id, "conditions": conditions, "condition_sources": sources or []}],
        "client_requests": list(requests),
    })


def _sourced(analysis: InsightAnalysis, *, stored: RoomInterventionSpec | None = None, has_photo: bool = True):
    result = with_sourced_conditions(analysis, LIBRARY, said=SAID, stored=stored, has_photo=has_photo)
    package = result.packages[0]
    return package.conditions, {s.condition: s.source for s in package.condition_sources}


def _stored(assembly_id: str, conditions: list[str], from_photo: list[str] | None = None) -> RoomInterventionSpec:
    package = StoredPackage(assembly_id=assembly_id, conditions=conditions, from_photo=from_photo or [])
    return RoomInterventionSpec(packages=[package], library_version="1", generated_at="2026-12-30T00:00:00Z")


@pytest.mark.parametrize("condition", ["if_parquet", "if_sopra_esistente", "if_demolizione", "if_gres"])
def test_a_choice_nobody_said_is_left_out(condition):
    assert _sourced(_analysis(FLOOR, [condition])) == ([], {})


def test_the_clients_words_keep_it():
    source = {"condition": "if_parquet", "source": "client", "words": "lo vorrei in PARQUET"}
    assert _sourced(_analysis(FLOOR, ["if_parquet"], [source])) == (["if_parquet"], {"if_parquet": "client"})


@pytest.mark.parametrize("words", ["posate sopra quello esistente", "", "  ...  ", "parq"])
def test_words_the_client_never_wrote_do_not(words):
    source = {"condition": "if_sopra_esistente", "source": "client", "words": words}
    assert _sourced(_analysis(FLOOR, ["if_sopra_esistente"], [source])) == ([], {})


def test_a_checked_request_naming_it_keeps_it():
    request = {"intent": "do", "element": "pavimento", "words": "in parquet", "covered_by": ["if_parquet"]}
    conditions, sources = _sourced(_analysis(FLOOR, ["if_parquet"], requests=[request]))
    assert (conditions, sources) == (["if_parquet"], {"if_parquet": "client"})


def test_the_photo_tells_the_state_of_the_walls():
    source = {"condition": "if_rasatura_zl", "source": "photo"}
    assert _sourced(_analysis(WALLS, ["if_rasatura_zl"], [source])) == (["if_rasatura_zl"], {"if_rasatura_zl": "photo"})


def test_without_a_photo_nothing_comes_from_it():
    source = {"condition": "if_rasatura_zl", "source": "photo"}
    assert _sourced(_analysis(WALLS, ["if_rasatura_zl"], [source]), has_photo=False) == ([], {})


@pytest.mark.parametrize("condition", ["if_parquet", "if_sopra_esistente"])
def test_the_photo_cannot_tell_a_decision(condition):
    source = {"condition": condition, "source": "photo"}
    assert _sourced(_analysis(FLOOR, [condition], [source])) == ([], {})


def test_a_stored_condition_said_again_stays():
    stored = _stored(FLOOR, ["if_parquet"])
    assert _sourced(_analysis(FLOOR, ["if_parquet"]), stored=stored) == (["if_parquet"], {})


def test_a_stored_condition_from_the_photo_stays_marked():
    stored = _stored(WALLS, ["if_rasatura_zl"], from_photo=["if_rasatura_zl"])
    assert _sourced(_analysis(WALLS, ["if_rasatura_zl"]), stored=stored) == (
        ["if_rasatura_zl"], {"if_rasatura_zl": "photo"},
    )


def test_a_condition_outside_the_cards_choices_is_not_touched():
    assert _sourced(_analysis("ASM-CUCINA-FULL", ["if_cottura_gas", "if_parquet"])) == (["if_cottura_gas"], {})


def test_the_model_is_offered_only_the_choices_and_the_two_sources():
    schema = response_schema_for(LIBRARY, ["DEM-001"]).model_json_schema()
    source = schema["$defs"]["ConditionSourceSchema"]["properties"]
    assert source["source"]["enum"] == ["client", "photo"]
    assert {"if_parquet", "if_rasatura_zl", "if_pvc", "if_cambio_caldaia"} <= set(source["condition"]["enum"])
    assert "if_cottura_gas" not in source["condition"]["enum"]
