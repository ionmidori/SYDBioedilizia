"""A condition of a choice the card shows holds only with a source the code accepts."""
from decimal import Decimal

import pytest
from src.schemas.intervention_spec import RoomInterventionSpec, StoredPackage, StoredPackageChoice
from src.services.assembly_library import load_library
from src.services.condition_sources import with_sourced_conditions
from src.services.insight_engine import InsightAnalysis, response_schema_for
from src.services.intervention_expansion import expand, spec_from_analysis
from src.services.package_choices import choice_states, settled_choices
from src.services.quote_build import price_book_units
from src.services.spec_confirmation import analysis_from_spec
from src.utils.datetime_utils import utc_now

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
    result, _ = with_sourced_conditions(analysis, LIBRARY, said=SAID, stored=stored, has_photo=has_photo)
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


# ── The mark of the photo: stored, told to the team, shown on the card ────────

_NOTE = "Stato delle pareti: «Da rasare tutte» ricavato dalla foto, non detto dal cliente"
_WALL_MEASURES = {"mq_pareti": Decimal(48)}


def _seen() -> InsightAnalysis:
    return _analysis(WALLS, ["if_rasatura_zl"], [{"condition": "if_rasatura_zl", "source": "photo"}])


def _spec(analysis: InsightAnalysis) -> RoomInterventionSpec:
    return spec_from_analysis(analysis, _WALL_MEASURES, library_version=LIBRARY.version, now=utc_now())


def _notes(analysis: InsightAnalysis) -> list[str]:
    expansion = expand(analysis, LIBRARY, price_book_units(), _WALL_MEASURES)
    return [w.message for w in expansion.warnings if "dalla foto" in w.message]


def _walls_state(spec: RoomInterventionSpec) -> tuple[str, bool, bool, bool]:
    [state] = choice_states(spec, LIBRARY)
    return state.option, state.confirmed, state.defaulted, state.from_photo


def test_the_spec_keeps_what_came_from_the_photo():
    assert _spec(_seen()).packages[0].from_photo == ["if_rasatura_zl"]
    said = _analysis(WALLS, ["if_rasatura_zl"], [{"condition": "if_rasatura_zl", "source": "client", "words": "x"}])
    assert _spec(said).packages[0].from_photo == []
    assert "from_photo" not in _spec(said).packages[0].model_dump()


def test_the_team_and_the_card_are_told_it_came_from_the_photo():
    assert _notes(_seen()) == [_NOTE]
    assert _walls_state(_spec(_seen())) == ("rasatura", False, False, True)


def test_a_recalculation_from_the_spec_keeps_both():
    again = analysis_from_spec(_spec(_seen()), "")
    assert _notes(again) == [_NOTE]


@pytest.mark.parametrize(("option", "condition"), [("rasatura", ["if_rasatura_zl"]), ("pittura", ["if_solo_pittura"])])
def test_the_clients_choice_on_the_card_answers_the_photo(option, condition):
    chosen = StoredPackageChoice(assembly_id=WALLS, choice="stato_pareti", option=option)
    spec = settled_choices(_spec(_seen()).model_copy(update={"package_choices": [chosen]}), LIBRARY)

    assert (spec.packages[0].conditions, spec.packages[0].from_photo) == (condition, [])
    assert _notes(analysis_from_spec(spec, "")) == []
    assert _walls_state(spec) == (option, True, False, False)


# ── What was stored holds, and nothing dropped goes unsaid ───────────────────


def _checks(analysis: InsightAnalysis, stored: RoomInterventionSpec | None = None) -> tuple[list[str], list[str]]:
    result, notes = with_sourced_conditions(analysis, LIBRARY, said=SAID, stored=stored, has_photo=True)
    return result.packages[0].conditions, notes


def test_a_stored_choice_holds_over_another_one_without_a_source():
    stored = _stored(FLOOR, ["if_parquet"])
    assert _checks(_analysis(FLOOR, ["if_resina"]), stored) == (["if_parquet"], [
        "Materiale del pavimento: la nuova analisi indica «Resina» senza le parole del cliente: non applicato, "
        "resta «Parquet». Verificare con il cliente",
    ])


def test_every_stored_choice_holds_when_the_model_gives_nothing_it_can_answer_for():
    stored = _stored(FLOOR, ["if_sopra_esistente", "if_parquet"])
    conditions, notes = _checks(_analysis(FLOOR, ["if_resina"]), stored)
    assert sorted(conditions) == ["if_parquet", "if_sopra_esistente"]
    assert len(notes) == 1


def test_a_stored_choice_from_the_photo_holds_with_its_mark():
    stored = _stored(WALLS, ["if_rasatura_zl"], from_photo=["if_rasatura_zl"])
    assert _sourced(_analysis(WALLS, ["if_solo_pittura"]), stored=stored) == (
        ["if_rasatura_zl"], {"if_rasatura_zl": "photo"},
    )


def test_a_change_the_client_said_replaces_the_stored_choice():
    source = {"condition": "if_parquet", "source": "client", "words": "in parquet"}
    stored = _stored(FLOOR, ["if_resina"])
    assert _checks(_analysis(FLOOR, ["if_parquet"], [source]), stored) == (["if_parquet"], [])


@pytest.mark.parametrize(("assembly", "condition", "told"), [
    ("ASM-RISCALDAMENTO", "if_cambio_caldaia", "Caldaia: la nuova analisi indica «Da cambiare»"),
    ("ASM-INFISSI", "if_colore_non_standard", "Colore degli infissi: la nuova analisi indica «Altro colore»"),
])
def test_a_dropped_choice_no_default_line_can_report_is_told_to_the_team(assembly, condition, told):
    conditions, [note] = _checks(_analysis(assembly, [condition]))
    assert conditions == [] and note.startswith(told) and "resta" not in note


def test_a_dropped_choice_the_default_line_reports_adds_no_check():
    assert _checks(_analysis(FLOOR, ["if_parquet"])) == ([], [])


def test_what_was_said_is_not_turned_into_the_photos_word():
    source = {"condition": "if_rasatura_zl", "source": "photo"}
    stored = _stored(WALLS, ["if_rasatura_zl"])
    assert _sourced(_analysis(WALLS, ["if_rasatura_zl"], [source]), stored=stored) == (["if_rasatura_zl"], {})
