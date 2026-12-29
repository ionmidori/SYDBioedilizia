"""L5 PR 5: the choices of a package the client makes on the card, and the conditions
and requests they settle."""
from datetime import UTC, datetime

import pytest
from src.schemas.assembly_library import AssemblyLibrary
from src.schemas.intervention_spec import (
    ClientRequest,
    RoomInterventionSpec,
    StoredElementChoice,
    StoredMeasure,
    StoredPackage,
    StoredPackageChoice,
)
from src.services.assembly_library import load_library, referenced_skus
from src.services.client_requests import merge_requests
from src.services.insight_engine import InsightAnalysis
from src.services.package_choices import (
    choice_states,
    choice_texts,
    live_requests,
    package_choice_checks,
    settled_analysis,
    settled_choices,
    with_confirmed_choices,
)
from src.services.quote_build import expand_stored_spec

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
FLOOR, KITCHEN = "ASM-PAVIMENTO", "ASM-CUCINA-FULL"


@pytest.fixture(scope="module")
def library() -> AssemblyLibrary:
    loaded = load_library()
    assert loaded is not None
    return loaded


def _spec(*packages: tuple[str, list[str]], **fields: object) -> RoomInterventionSpec:
    return RoomInterventionSpec.model_validate({
        "packages": [StoredPackage(assembly_id=a, conditions=c) for a, c in packages],
        "measures": [StoredMeasure(name="mq", value=10, source="declared")],
        "library_version": "3.2.0",
        "generated_at": NOW,
        **fields,
    })


def _chosen(choice: str, option: str, assembly_id: str = FLOOR) -> StoredPackageChoice:
    return StoredPackageChoice(assembly_id=assembly_id, choice=choice, option=option)


def _request(intent: str, element: str, words: str, *covered_by: str) -> ClientRequest:
    return ClientRequest.model_validate(
        {"intent": intent, "element": element, "words": words, "covered_by": list(covered_by)}
    )


def _analysis(*packages: tuple[str, list[str]]) -> InsightAnalysis:
    return InsightAnalysis.model_validate(
        {"summary": "", "packages": [{"assembly_id": a, "conditions": c} for a, c in packages]}
    )


def _shown(spec: RoomInterventionSpec, library: AssemblyLibrary) -> dict[str, tuple[str, bool, bool]]:
    return {s.choice: (s.option, s.confirmed, s.defaulted) for s in choice_states(spec, library)}


def _warnings(spec: RoomInterventionSpec, library: AssemblyLibrary) -> set[str]:
    units = {sku: unit for sku, (unit, _) in referenced_skus(library).items() if unit}
    return {w.kind for w in expand_stored_spec(spec, library, units).warnings}


# ── What the card shows ──

def test_a_choice_nobody_made_shows_the_default(library: AssemblyLibrary) -> None:
    assert _shown(_spec((FLOOR, [])), library) == {
        "posa_pavimento": ("togliere", False, True),
        "materiale_pavimento": ("gres", False, True),
    }


def test_what_the_chat_said_is_not_a_default(library: AssemblyLibrary) -> None:
    assert _shown(_spec((FLOOR, ["if_sopra_esistente"])), library)["posa_pavimento"] == ("sopra", False, False)


def test_the_confirmed_option_is_shown(library: AssemblyLibrary) -> None:
    spec = _spec((FLOOR, ["if_sopra_esistente"]), package_choices=[_chosen("posa_pavimento", "togliere")])
    assert _shown(spec, library)["posa_pavimento"] == ("togliere", True, False)


def test_two_materials_are_left_to_the_team(library: AssemblyLibrary) -> None:
    assert list(_shown(_spec(("ASM-INFISSI", ["if_pvc", "if_legno"])), library)) == ["colore_infissi"]


def test_a_kept_kitchen_floor_offers_no_floor_choice(library: AssemblyLibrary) -> None:
    spec = _spec((KITCHEN, []), element_choices=[StoredElementChoice(element="pavimento", action="keep")])
    assert _shown(spec, library) == {}


def test_a_package_of_another_room_offers_nothing(library: AssemblyLibrary) -> None:
    spec = _spec((KITCHEN, []))
    assert choice_states(spec, library, "bagno") == []
    assert choice_states(spec, library, "cucina") != []


def test_the_same_choice_of_two_packages_is_told_apart(library: AssemblyLibrary) -> None:
    labels = [s.label for s in choice_states(_spec((FLOOR, []), (KITCHEN, [])), library)]
    assert "Posa del pavimento (Sostituzione Pavimento)" in labels
    assert "Posa del pavimento (Ristrutturazione Cucina Completa)" in labels
    assert len(set(labels)) == len(labels) == 4


# ── What a confirmed choice does ──

def test_a_confirmed_choice_replaces_only_its_group(library: AssemblyLibrary) -> None:
    packages = [StoredPackage(assembly_id=FLOOR, conditions=["if_sopra_esistente", "if_parquet"])]
    [settled] = with_confirmed_choices(packages, [_chosen("posa_pavimento", "togliere")], library)
    assert settled.conditions == ["if_demolizione", "if_parquet"]


def test_an_option_without_condition_removes_the_others(library: AssemblyLibrary) -> None:
    packages = [StoredPackage(assembly_id="ASM-RISCALDAMENTO", conditions=["if_cambio_caldaia", "if_radiatori"])]
    confirmed = [_chosen("caldaia", "resta", "ASM-RISCALDAMENTO")]
    [settled] = with_confirmed_choices(packages, confirmed, library)
    assert settled.conditions == ["if_radiatori"]


def test_a_choice_of_a_package_not_there_changes_nothing(library: AssemblyLibrary) -> None:
    spec = _spec((FLOOR, []), package_choices=[_chosen("caldaia", "cambio", "ASM-RISCALDAMENTO")])
    assert settled_choices(spec, library) == spec


def test_settling_twice_changes_nothing(library: AssemblyLibrary) -> None:
    spec = _spec(
        (FLOOR, ["if_sopra_esistente"]),
        package_choices=[_chosen("posa_pavimento", "togliere"), _chosen("materiale_pavimento", "parquet")],
        client_requests=[_request("do", "pavimento", "posa sopra", "if_sopra_esistente", "PAV-002")],
    )
    once = settled_choices(spec, library)
    assert once.packages[0].conditions == ["if_demolizione", "if_parquet"]
    assert live_requests(once, library)[0].covered_by == ["PAV-002"]
    assert settled_choices(once, library) == once


@pytest.mark.parametrize("covered_by", ["if_cambio_caldaia", "TERM-CAL-002"])
def test_a_boiler_kept_on_the_card_is_no_lost_request(library: AssemblyLibrary, covered_by: str) -> None:
    request = _request("do", "riscaldamento", "cambiate la caldaia", covered_by)
    spec = _spec(("ASM-RISCALDAMENTO", []), client_requests=[request])
    assert "request_unplaced" in _warnings(spec, library)
    kept = spec.model_copy(update={"package_choices": [_chosen("caldaia", "resta", "ASM-RISCALDAMENTO")]})
    assert "request_unplaced" not in _warnings(settled_choices(kept, library), library)


def test_a_choice_on_the_card_replaces_the_one_said_in_chat(library: AssemblyLibrary) -> None:
    request = _request("do_not_touch", "pavimento", "non toglietelo, posate sopra", "if_sopra_esistente")
    spec = _spec(
        (FLOOR, ["if_sopra_esistente"]), client_requests=[request],
        package_choices=[_chosen("posa_pavimento", "togliere")],
    )
    settled = settled_choices(spec, library)
    assert live_requests(settled, library) == []
    assert "constraint_violated" not in _warnings(settled, library)


def test_a_line_another_package_still_uses_keeps_its_request(library: AssemblyLibrary) -> None:
    request = _request("do", "pavimento", "piastrelle in salotto", "PAV-001")
    spec = _spec(
        (KITCHEN, []), (FLOOR, []), client_requests=[request],
        package_choices=[_chosen("materiale_pavimento", "parquet", KITCHEN)],
    )
    assert settled_choices(spec, library).client_requests == [request]


def test_a_new_analysis_is_settled_like_the_spec(library: AssemblyLibrary) -> None:
    stored = _spec((FLOOR, []), package_choices=[_chosen("posa_pavimento", "togliere")])
    said = _request("do", "pavimento", "posate sopra", "if_sopra_esistente")
    analysis, requests = settled_analysis(_analysis((FLOOR, ["if_sopra_esistente"])), [said], stored, library)
    assert analysis.packages[0].conditions == ["if_demolizione"]
    assert requests == []


def test_a_new_analysis_without_choices_stays_as_it_is(library: AssemblyLibrary) -> None:
    analysis = _analysis((FLOOR, ["if_sopra_esistente"]))
    assert settled_analysis(analysis, [], None, library) == (analysis, [])


def test_a_work_said_again_after_the_card_lifts_no_limit(library: AssemblyLibrary) -> None:
    work = _request("do", "pavimento", "parquet", "PAV-002")
    limit = _request("only_part", "pavimento", "solo in soggiorno")
    spec = _spec(
        (FLOOR, ["if_parquet"]), client_requests=[limit, work],
        package_choices=[_chosen("materiale_pavimento", "gres")],
    )
    register = settled_choices(spec, library).client_requests
    assert limit in merge_requests(register, [work])


# ── What the team reads ──

def test_the_team_hears_when_the_chat_contradicts_the_card(library: AssemblyLibrary) -> None:
    stored = _spec((FLOOR, []), package_choices=[_chosen("posa_pavimento", "togliere")])
    [check] = package_choice_checks(_analysis((FLOOR, ["if_sopra_esistente"])), stored, library)
    assert check.message == (
        'Posa del pavimento: il cliente ha confermato "Togliere il vecchio", la nuova analisi indica '
        '"Posare sopra". Usata la scelta confermata'
    )
    assert check.element == "ASM-PAVIMENTO:posa_pavimento"


@pytest.mark.parametrize("conditions", [[], ["if_demolizione"], ["if_parquet"]])
def test_no_check_when_the_chat_does_not_contradict(library: AssemblyLibrary, conditions: list[str]) -> None:
    stored = _spec((FLOOR, []), package_choices=[_chosen("posa_pavimento", "togliere")])
    assert package_choice_checks(_analysis((FLOOR, conditions)), stored, library) == []


def test_the_team_reads_the_confirmed_choices(library: AssemblyLibrary) -> None:
    confirmed = [_chosen("posa_pavimento", "sopra"), _chosen("caldaia", "cambio", "ASM-RISCALDAMENTO")]
    assert choice_texts(confirmed, library) == ["Posa del pavimento: Posare sopra", "Caldaia: Da cambiare"]
    assert choice_texts([_chosen("sparita", "no")], library) == []
