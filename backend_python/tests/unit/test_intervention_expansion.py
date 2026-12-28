"""Deterministic expansion of an intervention spec (Phase 140, step 1).

The model chooses packages, conditions and measures; the code computes every
line from the library formulas. Real bundled library and seed price book.
"""
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from src.schemas.assembly_library import FORMULA_VARIABLES, AssemblyLibrary, AssemblySku, ElementAction
from src.schemas.intervention_spec import (
    CLIENT_REQUESTS_MAX,
    ClientRequest,
    PrezzarioLine,
    RoomInterventionSpec,
    StoredExtraItem,
    StoredMeasure,
    StoredPackage,
)
from src.schemas.room import RoomBrief
from src.services import assembly_library, price_book
from src.services.insight_engine import (
    ElementChoice,
    InsightAnalysis,
    PackageChoice,
    SKUItemSuggestion,
    SpecMeasure,
    WindowSaid,
)
from src.services.intervention_expansion import (
    MEASURE_QUESTIONS,
    Expansion,
    KeptItem,
    MissingMeasure,
    calculated_notes,
    evaluate_formula,
    expand,
    resolve_measures,
    spec_from_analysis,
)
from src.services.quote_build import expand_stored_spec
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


def _analysis(
    *packages: tuple[str, list[str]],
    measures: list[SpecMeasure] | None = None,
    elements: dict[str, ElementAction] | None = None,
    extras: list[tuple[str, float]] | None = None,
    unmapped: list[str] | None = None,
) -> InsightAnalysis:
    return InsightAnalysis(
        summary="s",
        packages=[PackageChoice(assembly_id=a, conditions=c) for a, c in packages],
        measures=measures or [],
        element_choices=[ElementChoice(element=e, action=a) for e, a in (elements or {}).items()],
        suggestions=[SKUItemSuggestion(sku=s, qty=q, ai_reasoning=f"extra {s}") for s, q in (extras or [])],
        unmapped_work_requests=unmapped or [],
    )


def _kinds(expansion: Expansion) -> list[str]:
    return [w.kind for w in expansion.warnings]


def _manual(expansion: Expansion) -> list[tuple[str, str]]:
    return [(m.work, m.origin) for m in expansion.manual_work]


_BATH = ("ASM-BAGNO-FULL", [])
_REUSE_SANITARI = "Rimontaggio dei sanitari esistenti"


def _qty(expansion: Expansion) -> dict[str, Decimal]:
    return {line.sku: line.qty for line in expansion.lines}


def _run(library: AssemblyLibrary, units: dict[str, str], analysis: InsightAnalysis, **measures: str) -> Expansion:
    return expand(analysis, library, units, {k: Decimal(v) for k, v in measures.items()})


def _one_line_library(formula: str) -> AssemblyLibrary:
    return AssemblyLibrary.model_validate({
        "version": "t", "description": "t", "dependency_rules": [],
        "assemblies": [{
            "id": "ASM-T", "name": "Prova", "description": "t", "triggers": ["t"], "questions_required": [],
            "phases": [{"phase": "Lavori", "skus": [{"sku": "PIT-001", "unit": "mq", "qty_formula": formula, "note": "n"}]}],
        }],
    })


def test_evaluate_formula_in_decimal() -> None:
    assert evaluate_formula("mq * 2.2 * 1.05", {"mq": Decimal("6")}) == Decimal("13.860")
    assert evaluate_formula("n_porte * 2 - 1", {"n_porte": Decimal(3)}) == Decimal(5)
    with pytest.raises(MissingMeasure) as exc:
        evaluate_formula("mq * 2", {})
    assert exc.value.variable == "mq"


def test_full_bathroom_expands_every_line(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(("ASM-BAGNO-FULL", [])), mq="6")
    assert _qty(result) == {
        # No perimeter and no tile height given: a square room, tiles up to 2.10 m.
        "DEM-003": Decimal("20.58"), "DEM-002": Decimal("6"),
        "IMP-ID-001": Decimal("4"), "IMP-EL-001": Decimal("3"), "MUR-004": Decimal("20.58"),
        "PAV-004": Decimal("6"), "PAV-001": Decimal("6"), "BAG-RIV-001": Decimal("20.58"),
        "BAG-IMP-002": Decimal("1"), "BAG-PIATTO-001": Decimal("1"), "BAG-POSA-001": Decimal("1"),
        "SMAL-001": Decimal("0.69"),
    }
    assert result.manual_work == []
    assert result.missing_measures == []
    assert all(line.origin == "package" and line.assembly_id == "ASM-BAGNO-FULL" for line in result.lines)
    riv = next(line for line in result.lines if line.sku == "BAG-RIV-001")
    assert "ml_perimetro * h_rivestimento con h_rivestimento=2.1, ml_perimetro=9.8" in riv.reasoning


@pytest.mark.parametrize(("assembly", "condition", "sku", "qty", "measures"), [
    pytest.param("ASM-CUCINA-FULL", "if_cottura_gas", "CUC-GAS-001", "1", {"mq": "10", "ml_pensili": "4"}, id="line"),
    pytest.param("ASM-PARETI-BIANCHE", "if_piastrelle", "DEM-003", "30", {"mq_pareti": "30"}, id="phase"),
])
def test_conditional_line_or_phase_only_when_chosen(
    library: AssemblyLibrary, units: dict[str, str],
    assembly: str, condition: str, sku: str, qty: str, measures: dict[str, str],
) -> None:
    assert sku not in _qty(_run(library, units, _analysis((assembly, [])), **measures))
    assert _qty(_run(library, units, _analysis((assembly, [condition])), **measures))[sku] == Decimal(qty)


def test_default_alternative_is_used_and_flagged(library: AssemblyLibrary, units: dict[str, str]) -> None:
    unset = _run(library, units, _analysis(("ASM-PARETI-BIANCHE", [])), mq_pareti="30")
    assert _qty(unset)["MUR-005"] == Decimal("30")
    assert "MUR-008" not in _qty(unset)
    assert [w.kind for w in unset.warnings] == ["choice_defaulted"]
    chosen = _run(library, units, _analysis(("ASM-PARETI-BIANCHE", ["if_rasatura_zl"])), mq_pareti="30")
    assert _qty(chosen)["MUR-008"] == Decimal("30")
    assert "MUR-005" not in _qty(chosen)
    assert chosen.warnings == []
    no_measure = _run(library, units, _analysis(("ASM-PARETI-BIANCHE", [])))
    assert "MUR-005" not in _qty(no_measure)
    assert "choice_defaulted" not in _kinds(no_measure), "no warning for a line that is not there"
    assert no_measure.missing_measures == ["mq_pareti"]


def test_quantity_rounding(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(_BATH), mq="5.333")
    assert all(-line.qty.as_tuple().exponent <= 2 for line in result.lines)
    for formula in ("mq * 0.001", "1 - mq"):  # below a cent, negative
        assert _run(_one_line_library(formula), units, _analysis(("ASM-T", [])), mq="4").lines == []


@pytest.mark.parametrize(("formula", "measures", "kind"), [
    pytest.param("mq * 1" + "0" * 60, {"mq": "10000"}, "qty_out_of_bounds", id="huge"),
    pytest.param("mq / (mq_pareti - mq_pareti)", {"mq": "4", "mq_pareti": "10"}, "admin_check", id="division-by-zero"),
])
def test_unusable_formula_result_is_flagged_not_raised(
    units: dict[str, str], formula: str, measures: dict[str, str], kind: str,
) -> None:
    result = _run(_one_line_library(formula), units, _analysis(("ASM-T", [])), **measures)
    assert result.lines == []
    assert kind in _kinds(result)


def test_unknown_package_or_condition_is_skipped_and_flagged(library: AssemblyLibrary, units: dict[str, str]) -> None:
    condition = _run(library, units, _analysis(("ASM-SOFFITTO", ["if_pvc"])), mq="12")
    assert "CS-001" not in _qty(condition)
    assert "unknown_condition" in _kinds(condition)
    package = _run(library, units, _analysis(("ASM-INVENTATO", [])), mq="6")
    assert package.lines == []
    assert "unknown_package" in _kinds(package)


def test_missing_measure_skips_the_line_and_asks(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(("ASM-BAGNO-FULL", [])))
    assert set(_qty(result)) == {"IMP-ID-001", "IMP-EL-001", "BAG-IMP-002", "BAG-PIATTO-001", "BAG-POSA-001"}
    assert result.missing_measures == ["mq"]
    assert result.questions == [MEASURE_QUESTIONS["mq"]]
    assert set(MEASURE_QUESTIONS) == FORMULA_VARIABLES, "every formula variable has a question"


def test_resolve_measures_prefers_spec_then_brief() -> None:
    analysis = InsightAnalysis(summary="s", measures=[
        SpecMeasure(name="mq", value=6, source="declared"),
        SpecMeasure(name="n_porte", value=0, source="estimated"),
    ])
    brief = RoomBrief(floor_mq=9, walls_mq=25)
    measures = resolve_measures(analysis, brief)
    assert measures == {"mq": Decimal("6"), "mq_pareti": Decimal("25")}
    assert resolve_measures(analysis, None) == {"mq": Decimal("6")}
    same = InsightAnalysis(summary="s", measures=[
        SpecMeasure(name="mq", value=6, source="declared"), SpecMeasure(name="mq", value=6, source="estimated"),
    ])
    assert resolve_measures(same, None) == {"mq": Decimal("6")}, "the same value twice is one measure"
    twice = InsightAnalysis(summary="s", measures=[
        SpecMeasure(name="mq", value=6, source="declared"), SpecMeasure(name="mq", value=9, source="estimated"),
    ])
    assert resolve_measures(twice, None) == {}, "two values of a measure (two rooms?) are not used"
    assert resolve_measures(twice, RoomBrief(floor_mq=9)) == {"mq": Decimal("9")}, "the room brief decides"


def test_measures_follow_the_order_of_the_sources() -> None:
    """client (declared, brief) > calculated from the dimensions > photo > estimate."""
    brief = RoomBrief(length_m=4, width_m=5, height_m=3)
    # The model only estimated the floor: the dimensions the client gave win.
    estimated = InsightAnalysis(summary="s", measures=[SpecMeasure(name="mq", value=33, source="estimated")])
    assert resolve_measures(estimated, brief)["mq"] == Decimal("20")
    photo = InsightAnalysis(summary="s", measures=[SpecMeasure(name="mq", value=33, source="photo")])
    assert resolve_measures(photo, brief)["mq"] == Decimal("20")
    # What the client declared stays above the calculation.
    declared = InsightAnalysis(summary="s", measures=[SpecMeasure(name="mq", value=18, source="declared")])
    assert resolve_measures(declared, brief)["mq"] == Decimal("18")
    # The floor the client wrote on the brief is above the calculation too.
    assert resolve_measures(estimated, RoomBrief(floor_mq=19, length_m=4, width_m=5))["mq"] == Decimal("19")


def test_dimensions_fill_only_the_missing_measures() -> None:
    analysis = InsightAnalysis(summary="s", measures=[SpecMeasure(name="mq_pareti", value=40, source="declared")])
    measures = resolve_measures(analysis, RoomBrief(length_m=4, width_m=5))
    assert measures == {
        "mq_pareti": Decimal("40"), "mq": Decimal("20"), "ml_perimetro": Decimal("18"),
    }


def test_the_height_of_the_brief_is_used_and_default_otherwise() -> None:
    analysis = InsightAnalysis(summary="s")
    assert resolve_measures(analysis, RoomBrief(length_m=4, width_m=5, height_m=3))["mq_pareti"] == Decimal("54")
    assert resolve_measures(analysis, RoomBrief(length_m=4, width_m=5))["mq_pareti"] == Decimal("48.60")


def test_one_dimension_alone_derives_nothing() -> None:
    assert resolve_measures(InsightAnalysis(summary="s"), RoomBrief(width_m=5)) == {}


def test_the_stored_spec_tells_calculated_from_brief_and_model_sources() -> None:
    analysis = InsightAnalysis(summary="s", measures=[SpecMeasure(name="n_porte", value=2, source="estimated")])
    brief = RoomBrief(walls_mq=30, length_m=4, width_m=5)
    measures = resolve_measures(analysis, brief)
    spec = spec_from_analysis(analysis, measures, library_version="1", now=datetime(2026, 11, 20, tzinfo=UTC), brief=brief)
    assert {m.name: m.source for m in spec.measures} == {
        "n_porte": "estimated", "mq_pareti": "brief", "mq": "calculated", "ml_perimetro": "calculated",
    }


def test_spec_measure_validation() -> None:
    analysis = InsightAnalysis.model_validate({
        "summary": "s",
        "measures": [{"name": "mq_bagno", "value": 6, "source": "declared"},
                     {"name": "mq", "value": 6, "source": "declared"}],
    })
    assert [m.name for m in analysis.measures] == ["mq"], "an unknown measure name is dropped, not an error"
    out_of_bounds = InsightAnalysis.model_validate_json(
        '{"summary": "s", "measures": [{"name": "mq_pareti", "value": 12000, "source": "declared"},'
        ' {"name": "mq", "value": -1, "source": "declared"}, {"name": "mq", "value": "tanti", "source": "declared"},'
        ' {"name": "mq", "value": 6, "source": "declared"}]}'
    )
    assert [(m.name, m.value) for m in out_of_bounds.measures] == [("mq", 6)], "dropped, the analysis is kept"
    for absurd in (1e60, float("inf")):
        with pytest.raises(ValidationError):
            SpecMeasure(name="mq", value=absurd, source="estimated")


def test_quantity_over_bound_is_dropped(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(("ASM-BAGNO-FULL", [])), mq="9000", ml_perimetro="9000")
    assert "BAG-RIV-001" not in _qty(result)
    assert any(w.kind == "qty_out_of_bounds" and w.skus == ("BAG-RIV-001",) for w in result.warnings)


def test_package_chosen_twice_is_expanded_once_with_both_conditions(
    library: AssemblyLibrary, units: dict[str, str]
) -> None:
    analysis = _analysis(("ASM-CUCINA-FULL", []), ("ASM-CUCINA-FULL", ["if_cottura_gas"]))
    result = _run(library, units, analysis, mq="10", ml_pensili="4")
    skus = [line.sku for line in result.lines]
    assert len(skus) == len(set(skus))
    assert "CUC-GAS-001" in skus
    # Two kitchens in one unit would be quoted as one: the technician checks.
    assert any(w.kind == "admin_check" and "più volte" in w.message for w in result.warnings)


# ── Elements, extras, dependency rules, live price book (Task 3) ─────────────


def test_reuse_sanitari_keeps_removal_and_drops_supply(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(_BATH, elements={"sanitari": "reuse"}), mq="6")
    assert "DEM-009" in _qty(result)
    assert "BAG-POSA-001" not in _qty(result)
    assert (_REUSE_SANITARI, "reuse") in _manual(result)
    assert "element_kept_but_demolished" not in _kinds(result)


def test_keep_sanitari_while_demolishing_becomes_reuse_with_warning(
    library: AssemblyLibrary, units: dict[str, str]
) -> None:
    result = _run(library, units, _analysis(_BATH, elements={"sanitari": "keep"}), mq="6")
    assert "DEM-009" in _qty(result), "they must come off before floor and walls are demolished"
    assert "BAG-POSA-001" not in _qty(result)
    assert (_REUSE_SANITARI, "reuse") in _manual(result)
    warning = next(w for w in result.warnings if w.kind == "element_kept_but_demolished")
    assert warning.skus == ("DEM-002", "DEM-003")
    assert "Sanitari" in warning.message and "DEM-002" in warning.message
    assert "smontaggio e rimontaggio" in warning.message


def test_keep_sanitari_in_light_bathroom_drops_both(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(("ASM-BAGNO-LIGHT", []), elements={"sanitari": "keep"}))
    assert set(_qty(result)) == set()
    assert result.warnings == []
    assert _manual(result) == [("Posa della rubinetteria", "package")]


@pytest.mark.parametrize(("choices", "gone_skus", "gone_work"), [
    pytest.param(
        {"pavimento": "keep", "rivestimento_pareti": "keep", "sanitari": "keep"},
        {"DEM-002", "PAV-004", "PAV-001", "DEM-003", "MUR-004", "BAG-RIV-001", "DEM-006", "BAG-SAN-001"},
        set(), id="floor-walls-sanitari",
    ),
    pytest.param(
        {"rubinetteria": "keep", "rivestimento_pareti": "keep"},
        {"DEM-003", "MUR-004", "BAG-RIV-001"}, {"Rubinetteria (fornitura)"}, id="rubinetteria",
    ),
])
def test_kept_elements_drop_their_lines(
    library: AssemblyLibrary, units: dict[str, str],
    choices: dict[str, ElementAction], gone_skus: set[str], gone_work: set[str],
) -> None:
    result = _run(library, units, _analysis(_BATH, elements=choices), mq="6")
    assert not gone_skus & set(_qty(result))
    assert not gone_work & {work for work, _ in _manual(result)}
    assert "element_kept_but_demolished" not in _kinds(result)


def test_reuse_without_reuse_work_is_keep_with_warning(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(_BATH, elements={"pavimento": "reuse"}), mq="6")
    assert not {"DEM-002", "PAV-004", "PAV-001"} & set(_qty(result))
    assert "reuse_not_possible" in _kinds(result)


def test_extra_line_uses_the_model_quantity_within_bounds(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(extras=[("PIT-001", 30.456)]))
    line = result.lines[0]
    assert (line.sku, line.qty, line.origin, line.reasoning) == ("PIT-001", Decimal("30.46"), "extra", "extra PIT-001")
    edge = _run(library, units, _analysis(extras=[("PIT-001", 9999), ("NON-ESISTE-1", 2)]))
    assert [line.sku for line in edge.lines] == ["PIT-001"], "unknown SKU left out"
    for huge in (10001, 1e60):
        over = _run(library, units, _analysis(extras=[("PIT-001", huge)]))
        assert over.lines == []
        assert "qty_out_of_bounds" in _kinds(over)


def test_extra_duplicate_of_a_package_line_is_dropped(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(_BATH, extras=[("PAV-001", 40), ("PIT-001", 20)]), mq="6")
    pav = [line for line in result.lines if line.sku == "PAV-001"]
    assert [(line.qty, line.origin) for line in pav] == [(Decimal("6"), "package")]
    assert _qty(result)["PIT-001"] == Decimal("20")


def test_rule_adds_disposal_for_an_extra_floor_removal(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(extras=[("DEM-002", 20)]), mq="20")
    smal = next(line for line in result.lines if line.sku == "SMAL-001")
    assert (smal.qty, smal.origin) == (Decimal("1.14"), "rule")
    no_measure = _run(library, units, _analysis(extras=[("DEM-002", 20)]))
    assert "SMAL-001" not in _qty(no_measure)
    assert no_measure.missing_measures == ["mq"]


def test_rule_excludes_screed_with_underfloor_heating(library: AssemblyLibrary, units: dict[str, str]) -> None:
    analysis = _analysis(_BATH, ("ASM-RISCALDAMENTO", ["if_pavimento_radiante"]))
    result = _run(library, units, analysis, mq="6")
    assert "PAV-004" not in _qty(result)
    assert "TERM-PAV-001" in _qty(result)


def test_load_bearing_wall_flags_admin(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(("ASM-ABBATTIMENTO-PARETI", ["if_portante"])), mq_parete="8")
    assert _qty(result)["MUR-003"] == Decimal("1")
    assert _kinds(result) == ["admin_check"]
    assert _run(library, units, _analysis(("ASM-ABBATTIMENTO-PARETI", [])), mq_parete="8").warnings == []


def test_live_price_book_missing_or_unit_changed_becomes_manual_work(
    library: AssemblyLibrary, units: dict[str, str]
) -> None:
    live = {**units, "MUR-004": "cad"}
    del live["SMAL-001"]
    result = _run(library, live, _analysis(_BATH), mq="6")
    assert not {"MUR-004", "SMAL-001"} & set(_qty(result))
    assert "BAG-RIV-001" in _qty(result)
    mismatches = [w for w in result.warnings if w.kind == "price_book_mismatch"]
    assert sorted(w.skus for w in mismatches) == [("MUR-004",), ("SMAL-001",)]
    manual = [work for work, origin in _manual(result) if origin == "price_book"]
    assert len(manual) == 2
    assert any("MUR-004" in work for work in manual) and any("SMAL-001" in work for work in manual)
    rule_line = _run(library, live, _analysis(extras=[("DEM-002", 20)]), mq="20")
    work = next(work for work, origin in _manual(rule_line) if origin == "price_book")
    assert "SMAL-001" in work
    assert not work.startswith("Se si rimuove"), "a rule line is named by its work, not by the rule text"


def test_unmapped_requests_become_manual_work(library: AssemblyLibrary, units: dict[str, str]) -> None:
    requests = ["Vespaio aerato sotto il pavimento", "  ", "Vespaio aerato sotto il pavimento"]
    result = _run(library, units, _analysis(unmapped=requests))
    assert _manual(result) == [("Vespaio aerato sotto il pavimento", "client_request")]


_VESPAIO = "Vespaio aerato sotto il pavimento"
_PRZ = PrezzarioLine(work=f"{_VESPAIO} (da valutare)", codice="A 3.01.15.f.", unit="mq",
                     unit_price=Decimal("25.62"), qty=12, score=0.9)


def test_a_prezzario_line_prices_its_request(library: AssemblyLibrary, units: dict[str, str]) -> None:
    """The work stops being manual: it becomes a priced line with the client's words."""
    analysis = _analysis(unmapped=[_VESPAIO, "Nicchia in cartongesso"])
    result = expand(analysis, library, units, {}, prezzario=[_PRZ])

    assert _manual(result) == [("Nicchia in cartongesso", "client_request")]
    [line] = result.lines
    assert (line.sku, line.qty, line.origin, line.unit, line.unit_price) == (
        "PRZ A 3.01.15.f.", Decimal("12"), "prezzario", "mq", Decimal("25.62"),
    )
    assert line.description == _VESPAIO, "the client's words, without the tag"
    assert line.price_source == _PRZ.price_source


def test_a_repeated_request_is_priced_once(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = expand(_analysis(unmapped=[_VESPAIO, _VESPAIO.upper()]), library, units, {}, prezzario=[_PRZ])
    assert [line.origin for line in result.lines] == ["prezzario"]
    assert result.manual_work == []


def test_a_prezzario_line_of_no_request_is_not_added(library: AssemblyLibrary, units: dict[str, str]) -> None:
    """A stored line whose request is gone (the client dropped it) prices nothing."""
    result = expand(_analysis(unmapped=["Nicchia in cartongesso"]), library, units, {}, prezzario=[_PRZ])
    assert result.lines == []
    assert _manual(result) == [("Nicchia in cartongesso", "client_request")]


def test_the_spec_keeps_the_prezzario_lines() -> None:
    analysis = _analysis(unmapped=[_VESPAIO])
    spec = spec_from_analysis(
        analysis, {}, library_version="v", now=datetime(2026, 12, 4, tzinfo=UTC), prezzario=[_PRZ],
    )
    assert spec.prezzario_lines == [_PRZ]
    assert "prezzario_lines" not in spec_from_analysis(
        analysis, {}, library_version="v", now=datetime(2026, 12, 4, tzinfo=UTC),
    ).model_dump(), "an empty list is not written: a rolled-back backend still reads the spec"


# ── Rules and choices: edge cases ────────────────────────────────────────────


def _rules_library(rules: list[dict[str, object]]) -> AssemblyLibrary:
    return AssemblyLibrary.model_validate({
        "version": "t", "description": "t", "dependency_rules": rules,
        "assemblies": [{
            "id": "ASM-T", "name": "Prova", "description": "t", "triggers": ["t"], "questions_required": [],
            "phases": [{"phase": "Lavori", "skus": [
                {"sku": "PIT-001", "unit": "mq", "qty_formula": "mq", "note": "Pittura"},
                {"sku": "DEM-002", "unit": "mq", "qty_formula": "mq", "note": "Rimozione pavimento"},
            ]}],
        }],
    })


def test_extra_cannot_bring_back_a_line_an_element_choice_removed(
    library: AssemblyLibrary, units: dict[str, str]
) -> None:
    in_place: dict[str, ElementAction] = {"sanitari": "keep", "pavimento": "keep", "rivestimento_pareti": "keep"}
    kept = _analysis(_BATH, elements=in_place, extras=[("BAG-POSA-001", 1), ("DEM-009", 1)])
    assert not {"BAG-POSA-001", "DEM-009"} & set(_qty(_run(library, units, kept, mq="6")))
    reused = _analysis(_BATH, elements={"sanitari": "reuse"}, extras=[("BAG-POSA-001", 1)])
    assert "BAG-POSA-001" not in _qty(_run(library, units, reused, mq="6"))


def test_kept_element_conflicting_with_another_package_is_reused(
    library: AssemblyLibrary, units: dict[str, str]
) -> None:
    choices: dict[str, ElementAction] = {"pavimento": "keep", "rivestimento_pareti": "keep", "sanitari": "keep"}
    result = _run(library, units, _analysis(_BATH, ("ASM-PAVIMENTO", []), elements=choices), mq="6")
    assert "DEM-009" in _qty(result)
    warning = next(w for w in result.warnings if w.kind == "element_kept_but_demolished")
    assert warning.skus == ("DEM-002",)
    assert "smontaggio e rimontaggio" in warning.message


def test_an_excluded_line_does_not_trigger_other_rules(units: dict[str, str]) -> None:
    lib = _rules_library([
        {"rule": "la pittura esclude la rimozione", "triggers_sku": ["PIT-001"], "excludes_sku": ["DEM-002"]},
        {"rule": "rimozione: smaltimento", "triggers_sku": ["DEM-002"], "requires_sku": ["SMAL-001"],
         "requires_qty_formula": "1"},
    ])
    result = _run(lib, units, _analysis(("ASM-T", [])), mq="10")
    assert set(_qty(result)) == {"PIT-001"}


def test_a_line_added_by_a_rule_triggers_an_earlier_rule(units: dict[str, str]) -> None:
    lib = _rules_library([
        {"rule": "smaltimento da verificare", "triggers_sku": ["SMAL-001"], "requires_admin_flag": True,
         "admin_note": "Verifica il container"},
        {"rule": "rimozione: smaltimento", "triggers_sku": ["DEM-002"], "requires_sku": ["SMAL-001"],
         "requires_qty_formula": "1"},
    ])
    result = _run(lib, units, _analysis(("ASM-T", [])), mq="10")
    assert "SMAL-001" in _qty(result)
    assert [(w.kind, w.message) for w in result.warnings] == [("admin_check", "Verifica il container")]


# ── Several rooms in one unit (a chat with no room): never folded silently ────


def test_two_values_of_a_measure_are_asked_not_guessed(library: AssemblyLibrary, units: dict[str, str]) -> None:
    analysis = _analysis(_BATH, ("ASM-CUCINA-FULL", []), measures=[
        SpecMeasure(name="mq", value=5, source="declared"), SpecMeasure(name="mq", value=12, source="declared"),
        SpecMeasure(name="ml_pensili", value=4, source="declared"),
    ])
    result = expand(analysis, library, units, resolve_measures(analysis, None))
    assert "PAV-001" not in _qty(result), "no quantity from either value"
    assert result.missing_measures == ["mq"]
    assert result.questions[0] != MEASURE_QUESTIONS["mq"]
    assert "5" in result.questions[0] and "12" in result.questions[0] and "stanza" in result.questions[0]
    assert any(w.kind == "admin_check" and "mq" in w.message for w in result.warnings)
    # The card shows the values as quick picks; only the question about the rooms stays in words.
    assert result.conflict_questions == result.questions


def test_a_plain_missing_measure_is_no_conflict_question(library: AssemblyLibrary, units: dict[str, str]) -> None:
    result = _run(library, units, _analysis(("ASM-BAGNO-FULL", [])))
    assert result.questions == [MEASURE_QUESTIONS["mq"]]
    assert result.conflict_questions == []


def test_a_choice_on_an_element_of_several_packages_is_flagged(
    library: AssemblyLibrary, units: dict[str, str]
) -> None:
    analysis = _analysis(_BATH, ("ASM-CUCINA-FULL", []), elements={"pavimento": "keep"})
    result = _run(library, units, analysis, mq="6", ml_pensili="4")
    warning = next(w for w in result.warnings if w.kind == "admin_check" and "Pavimento" in w.message)
    assert "Ristrutturazione Bagno Completa" in warning.message and "Ristrutturazione Cucina Completa" in warning.message
    single = _run(library, units, _analysis(_BATH, elements={"pavimento": "keep"}),
                  mq="6", ml_perimetro="10", h_rivestimento="2.1")
    assert "admin_check" not in _kinds(single), "one package: the choice is unambiguous"


def test_line_records_formula_measures(library: AssemblyLibrary, units: dict[str, str]) -> None:
    """Phase 140 step 3: each line says which measures its formula used (price range)."""
    result = _run(library, units, _analysis(("ASM-BAGNO-FULL", [])), mq="6")
    by_sku = {line.sku: line for line in result.lines}
    assert by_sku["BAG-RIV-001"].measures == ("h_rivestimento", "ml_perimetro")
    assert by_sku["IMP-ID-001"].measures == ()
    rule = _run(library, units, _analysis(extras=[("DEM-002", 20)]), mq="20")
    smal = next(line for line in rule.lines if line.sku == "SMAL-001")
    extra = next(line for line in rule.lines if line.sku == "DEM-002")
    assert (smal.origin, smal.measures) == ("rule", ("mq",))
    assert (extra.origin, extra.measures) == ("extra", ())


# ── P0.3: the photo's measures reach the resolver as data (F-03) ─────────────

_PHOTO = RoomMeasurements(
    room_type="altro", estimated_floor_mq=6.0, estimated_walls_mq=20.0,
    estimated_ceiling_mq=6.0, estimated_perimeter_ml=10.0, estimated_height_m=2.4,
)


def test_resolve_measures_reads_the_photo() -> None:
    assert resolve_measures(InsightAnalysis(summary="s"), None, _PHOTO) == {
        "mq": Decimal("6.0"), "mq_pareti": Decimal("24.00"), "ml_perimetro": Decimal("10.0"),
    }


@pytest.mark.parametrize(("height", "walls"), [(2.4, "24.00"), (2.7, "27.00"), (0.0, "27.00")])
def test_photo_walls_are_gross(height: float, walls: str) -> None:
    """The photo's own area has doors and windows taken out: the walls are perimeter × height."""
    photo = _PHOTO.model_copy(update={"estimated_height_m": height})
    assert resolve_measures(InsightAnalysis(summary="s"), None, photo)["mq_pareti"] == Decimal(walls)


def test_photo_walls_without_a_perimeter_stay_as_read() -> None:
    photo = _PHOTO.model_copy(update={"estimated_perimeter_ml": 0.0})
    assert resolve_measures(InsightAnalysis(summary="s"), None, photo)["mq_pareti"] == Decimal("20.0")


def test_estimated_walls_are_computed_by_the_code() -> None:
    def measures(*given: tuple[str, float, str]) -> dict[str, Decimal]:
        analysis = InsightAnalysis(summary="s", measures=[SpecMeasure(name=n, value=v, source=s) for n, v, s in given])
        return resolve_measures(analysis, None)

    guess = ("mq_pareti", 40.0, "estimated")
    assert measures(("mq", 16, "declared"), guess)["mq_pareti"] == Decimal("43.20")
    assert measures(("mq", 14, "estimated"), guess)["mq_pareti"] == Decimal("40.42")
    assert measures(guess)["mq_pareti"] == Decimal("40"), "no floor area to compute from"
    assert "mq_pareti" not in measures(("mq", 16, "declared")), "none given: asked, as before"
    assert measures(("mq", 16, "declared"), ("mq_pareti", 40, "declared"))["mq_pareti"] == Decimal("40")


def test_a_3_by_5_room_has_43_2_mq_of_walls() -> None:
    brief = RoomBrief(length_m=3, width_m=5)
    assert resolve_measures(InsightAnalysis(summary="s"), brief)["mq_pareti"] == Decimal("43.20")


def test_photo_beats_the_models_photo_copy_but_not_the_client() -> None:
    def floor(source: str, value: float, brief: RoomBrief | None = None, photo_mq: float = 6.0) -> Decimal:
        analysis = InsightAnalysis(summary="s", measures=[SpecMeasure(name="mq", value=value, source=source)])
        return resolve_measures(analysis, brief, _PHOTO.model_copy(update={"estimated_floor_mq": photo_mq}))["mq"]

    assert floor("photo", 6.7) == Decimal("6.0"), "the code's photo value, not the model's copy"
    assert floor("declared", 8) == Decimal("8")
    assert floor("photo", 6.7, RoomBrief(floor_mq=7)) == Decimal("7")
    assert floor("estimated", 6, photo_mq=6.5) == Decimal("6.5")


def test_a_photo_without_a_measure_offers_nothing_for_it() -> None:
    photo = _PHOTO.model_copy(update={"estimated_walls_mq": 0.0, "estimated_perimeter_ml": 0.0})
    assert resolve_measures(InsightAnalysis(summary="s"), None, photo) == {"mq": Decimal("6.0")}


def test_photo_height_used_when_brief_has_no_height() -> None:
    analysis = InsightAnalysis(summary="s")
    brief = RoomBrief(length_m=4, width_m=5)
    assert resolve_measures(analysis, brief, _PHOTO)["mq_pareti"] == Decimal("43.20")
    notes = calculated_notes(analysis, brief, photo=_PHOTO)
    assert any("stimata dalla foto 2,40 m" in n for n in notes)
    assert not any("assunta" in n for n in notes)
    # The client's height still wins over the photo's.
    assert resolve_measures(analysis, RoomBrief(length_m=4, width_m=5, height_m=3), _PHOTO)["mq_pareti"] == Decimal("54")


def test_spec_from_analysis_keeps_photo_source() -> None:
    analysis = InsightAnalysis(summary="s")
    measures = resolve_measures(analysis, None, _PHOTO)
    spec = spec_from_analysis(
        analysis, measures, library_version="v", now=datetime(2026, 12, 3, tzinfo=UTC), photo=_PHOTO,
    )
    assert {m.name: m.source for m in spec.measures} == {"mq": "photo", "mq_pareti": "photo", "ml_perimetro": "photo"}


def test_photo_does_not_settle_conflicting_client_values(library: AssemblyLibrary, units: dict[str, str]) -> None:
    """Review finding: "bagno 5 mq, cucina 12 mq" with a bathroom photo must still ask which
    value is which room, not price the floor with the photo's 5 m²."""
    analysis = _analysis(("ASM-PAVIMENTO", []), measures=[
        SpecMeasure(name="mq", value=5, source="declared"), SpecMeasure(name="mq", value=12, source="declared"),
    ])
    photo = _PHOTO.model_copy(update={"estimated_floor_mq": 5.0})
    measures = resolve_measures(analysis, None, photo)
    assert "mq" not in measures
    assert measures["mq_pareti"] == Decimal("24.00"), "a measure the model did not contradict still comes from the photo"
    assert expand(analysis, library, units, measures).missing_measures == ["mq"]


def test_a_default_photo_height_is_not_called_measured() -> None:
    """The vision model falls back to 2.70 m when it cannot see the ceiling: not a measure."""
    analysis = InsightAnalysis(summary="s")
    photo = _PHOTO.model_copy(update={"estimated_height_m": 2.7})
    notes = calculated_notes(analysis, RoomBrief(length_m=4, width_m=5), photo=photo)
    assert any("assunta 2,70 m" in n for n in notes)
    assert not any("stimata dalla foto" in n for n in notes)


def test_the_spec_keeps_what_the_client_asked() -> None:
    drains = ClientRequest(intent="do_not_touch", element="scarichi", words="non spostare gli scarichi")
    works = [ClientRequest(intent="do", words=f"lavoro {n}") for n in range(CLIENT_REQUESTS_MAX)]
    analysis = InsightAnalysis(summary="s", client_requests=[*works, drains, drains])
    spec = spec_from_analysis(analysis, {}, library_version="1", now=datetime(2026, 12, 26, tzinfo=UTC))
    # Over the bound the works are cut, never the limit the model wrote last.
    assert spec.client_requests == [drains, *works[:-1]]


# ── Fallback measures (L4, A1) ────────────────────────────────────────────────


_TILES = "ml_perimetro * h_rivestimento"
_SQUARE_ROOM = "Perimetro della stanza non indicato: calcolato dai mq come stanza quadrata (9,8 m)"
_TILE_HEIGHT = "Altezza delle piastrelle non indicata: assunta 2,10 m"


def _checks(expansion: Expansion) -> list[str]:
    return [w.message for w in expansion.warnings if w.kind == "admin_check"]


def test_only_the_floor_area_gives_a_square_room_and_a_warning(units: dict[str, str]) -> None:
    result = _run(_one_line_library(_TILES), units, _analysis(("ASM-T", [])), mq="6")
    assert _qty(result) == {"PIT-001": Decimal("20.58")}
    assert sorted(_checks(result)) == sorted([_SQUARE_ROOM, _TILE_HEIGHT])
    assert result.missing_measures == []


def test_an_unknown_tile_height_is_2_10_and_warns(units: dict[str, str]) -> None:
    library, analysis = _one_line_library(_TILES), _analysis(("ASM-T", []))
    unknown = _run(library, units, analysis, ml_perimetro="10")
    assert _qty(unknown) == {"PIT-001": Decimal("21")}
    assert _checks(unknown) == [_TILE_HEIGHT]
    given = _run(library, units, analysis, ml_perimetro="10", h_rivestimento="1.2")
    assert _qty(given) == {"PIT-001": Decimal("12")}
    assert _checks(given) == []


def test_a_spec_stored_before_l4_still_computes(units: dict[str, str]) -> None:
    spec = RoomInterventionSpec(
        measures=[StoredMeasure(name="mq", value=6, source="declared")],
        packages=[StoredPackage(assembly_id="ASM-T")],
        library_version="2.1.0",
        generated_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    result = expand_stored_spec(spec, _one_line_library(_TILES), units)
    assert _qty(result) == {"PIT-001": Decimal("20.58")}
    assert {_SQUARE_ROOM, _TILE_HEIGHT} <= set(_checks(result))


@pytest.mark.parametrize(("formula", "book"), [
    ("mq", None),  # no line uses a fallback
    (_TILES, {}),  # the only line that uses them leaves the draft
])
def test_an_unused_fallback_says_nothing(units: dict[str, str], formula: str, book: dict[str, str] | None) -> None:
    result = _run(_one_line_library(formula), units if book is None else book, _analysis(("ASM-T", [])), mq="6")
    assert _checks(result) == []


def test_without_the_floor_area_the_client_is_asked_only_for_it(units: dict[str, str]) -> None:
    result = _run(_one_line_library(_TILES), units, _analysis(("ASM-T", [])))
    assert result.lines == []
    assert result.missing_measures == ["mq"]


# ── Package rules (L4, A2) ────────────────────────────────────────────────────


_POSA_SANITARI = "Posa di Sanitari (da valutare)"
_VASCA = "Posa della vasca"
_VASCA_NOTE = "Vasca nuova: verificare scarico e rivestimento"
_GRES_NOTE = "Materiale del pavimento non indicato: previsto il gres"
_FAKE_UNITS = dict.fromkeys(("DEM", "POSA", "PIATTO", "SMONTA", "GRES", "PARQUET", "HAND", "EXTRA"), "cad")


def _item(sku: str, **extra: object) -> dict[str, object]:
    return {"sku": sku, "unit": "cad", "qty_formula": "1", "note": f"voce {sku}", **extra}


def _element(element: str, label: str, **lines: object) -> dict[str, object]:
    return {"element": element, "label": label, **lines}


def _package_library(*rules: dict[str, object]) -> AssemblyLibrary:
    return AssemblyLibrary.model_validate({
        "version": "t", "description": "t", "dependency_rules": list(rules),
        "assemblies": [{
            "id": "ASM-T", "name": "Prova", "description": "t", "triggers": ["t"], "questions_required": [],
            "phases": [
                {"phase": "Lavori", "skus": [
                    _item("DEM", unless=["if_sopra"]),
                    _item("POSA", unless=["if_vasca"]),
                    _item("PIATTO"),
                    _item("SMONTA"),
                ]},
                {"phase": "Materiale", "skus": [
                    _item("GRES", conditional="if_gres", default_choice=True, default_warning=_GRES_NOTE,
                          unless=["if_sopra"]),
                    _item("PARQUET", conditional="if_parquet"),
                ]},
            ],
            "manual_items": [{"work": _VASCA, "note": "t", "conditional": "if_vasca", "admin_note": _VASCA_NOTE}],
            "elements": [
                _element("sanitari", "Sanitari", supply_skus=["POSA"], reuse_skus=["SMONTA"],
                         reuse_work="Rimontaggio"),
                _element("box_doccia", "Box doccia", supply_skus=["POSA"], remove_skus=["PIATTO"]),
            ],
        }],
    })


def _expand_package_rules(
    *conditions: str,
    elements: dict[str, ElementAction] | None = None,
    extras: list[tuple[str, float]] | None = None,
    library: AssemblyLibrary | None = None,
) -> Expansion:
    analysis = _analysis(("ASM-T", list(conditions)), elements=elements, extras=extras)
    return _run(library or _package_library(), _FAKE_UNITS, analysis)


def test_a_condition_takes_a_line_out() -> None:
    assert {"DEM", "GRES"} <= set(_qty(_expand_package_rules()))
    over = _expand_package_rules("if_sopra")
    assert not {"DEM", "GRES"} & set(_qty(over)), "not even as the default choice"
    assert "unknown_condition" not in _kinds(over)


def test_a_default_choice_says_its_own_warning() -> None:
    defaulted = [w.message for w in _expand_package_rules().warnings if w.kind == "choice_defaulted"]
    assert defaulted == [_GRES_NOTE]


def test_a_conditional_work_enters_only_when_needed() -> None:
    plain = _expand_package_rules()
    assert (_manual(plain), _checks(plain)) == ([], [])
    tub = _expand_package_rules("if_vasca")
    assert _manual(tub) == [(_VASCA, "package")]
    assert _checks(tub) == [_VASCA_NOTE]


def test_a_kept_element_sends_the_shared_fitting_by_hand() -> None:
    assert _manual(_expand_package_rules()) == []
    kept = _expand_package_rules(elements={"box_doccia": "keep"})
    assert not {"POSA", "PIATTO"} & set(_qty(kept))
    assert _manual(kept) == [(_POSA_SANITARI, "package")]
    # The line was not in the draft: nothing to fit by hand.
    with_the_tub = _expand_package_rules("if_vasca", elements={"box_doccia": "keep"})
    assert _POSA_SANITARI not in [m.work for m in with_the_tub.manual_work]
    # Both kept: nothing new to fit.
    assert _manual(_expand_package_rules(elements={"box_doccia": "keep", "sanitari": "keep"})) == []


@pytest.mark.parametrize(("action", "reuse_line"), [("replace", False), ("reuse", True), ("keep", False)])
def test_a_reuse_line_is_only_for_reused_elements(action: ElementAction, reuse_line: bool) -> None:
    assert ("SMONTA" in _qty(_expand_package_rules(elements={"sanitari": action}))) is reuse_line


def test_a_by_hand_code_is_never_priced() -> None:
    library = _package_library(
        {"rule": "solo a mano", "triggers_sku": ["HAND", "PIATTO"], "by_hand": True},
        {"rule": "non deve scattare", "triggers_sku": ["HAND"], "requires_sku": ["EXTRA"], "requires_qty_formula": "1"},
    )
    analysis = _analysis(("ASM-T", []), extras=[("HAND", 2)])
    analysis = analysis.model_copy(update={"suggestions": [
        *analysis.suggestions, KeptItem(sku="HAND", qty=1, ai_reasoning="nel preventivo"),
    ]})
    result = _run(library, _FAKE_UNITS, analysis)

    assert not {"HAND", "PIATTO", "EXTRA"} & set(_qty(result))
    assert [(m.work, m.origin, m.sku) for m in result.manual_work] == [
        ("voce PIATTO (PIATTO) (da valutare)", "package", "PIATTO"),
        ("Voce di listino (HAND) (da valutare)", "client_request", "HAND"),
    ]
    assert [w.skus for w in result.warnings if w.kind == "admin_check"] == [("PIATTO",), ("HAND",)]


@pytest.mark.parametrize("broken", [
    {"default_warning": "x"},  # no default choice to warn about
    {"conditional": "if_x", "default_warning": "x"},
])
def test_a_warning_without_a_default_choice_is_refused(broken: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AssemblySku.model_validate(_item("DEM", **broken))


def test_a_reuse_line_must_be_a_line_of_the_package() -> None:
    data = _package_library().model_dump()
    data["assemblies"][0]["elements"][0]["reuse_skus"] = ["ALTRA"]
    with pytest.raises(ValidationError, match="ALTRA"):
        AssemblyLibrary.model_validate(data)


# ── Stored drafts (L4, A4) ────────────────────────────────────────────────────


_UPDATED = "Prezzi e pacchetti aggiornati: ricontrollare caldaia, infissi, cappa e vecchia cucina"
_PARTITION = "Costruzione tramezzi in cartongesso (lastra singola, senza isolamento)"


def _stored(library_version: str, **spec: object) -> RoomInterventionSpec:
    return RoomInterventionSpec(
        library_version=library_version, generated_at=datetime(2026, 12, 1, tzinfo=UTC), **spec
    )


@pytest.mark.parametrize("kept", [False, True], ids=["a single line", "a kept line"])
def test_a_stored_item_out_of_the_price_book_goes_by_hand(units: dict[str, str], kept: bool) -> None:
    library = _one_line_library("mq")
    book = {sku: unit for sku, unit in units.items() if sku != "MUR-001"}
    spec = _stored("t", extra_items=[StoredExtraItem(sku="MUR-001", qty=4, kept=kept)])

    result = expand_stored_spec(spec, library, book)

    assert result.lines == []
    assert [(m.work, m.origin, m.sku) for m in result.manual_work] == [
        (f"{_PARTITION} (MUR-001) (da valutare)", "price_book", "MUR-001")
    ]
    # A code the model made up in a new analysis is still dropped.
    assert _run(library, book, _analysis(extras=[("MUR-001", 4)])).manual_work == []


def test_a_stored_item_that_was_never_replaced_is_named_by_its_package(units: dict[str, str]) -> None:
    spec = _stored("t", extra_items=[StoredExtraItem(sku="PIT-001", qty=4), StoredExtraItem(sku="ZZZ", qty=1)])
    result = expand_stored_spec(spec, _one_line_library("mq"), {})

    assert [m.work for m in result.manual_work] == ["n (PIT-001) (da valutare)", "Voce di listino (ZZZ) (da valutare)"]


@pytest.mark.parametrize(("stored", "current", "flagged"), [
    ("2.1.0", "3.0.0", [_UPDATED]),
    ("3.0.0", "3.1.0", []),
    ("2.1.0", "2.2.0", []),
    ("", "3.0.0", []),
    ("2.1.0", "", []),
])
def test_a_room_of_an_older_library_is_flagged_once(
    units: dict[str, str], stored: str, current: str, flagged: list[str]
) -> None:
    library = _one_line_library("mq").model_copy(update={"version": current})
    spec = _stored(
        stored, measures=[StoredMeasure(name="mq", value=6, source="declared")],
        packages=[StoredPackage(assembly_id="ASM-T")],
    )
    assert _checks(expand_stored_spec(spec, library, units)) == flagged


def _floors_library(*assemblies: tuple[str, str, str], rules: tuple[dict[str, object], ...] = ()) -> AssemblyLibrary:
    """Packages of one line each: (package id, SKU, note), a quantity of `mq`."""
    return AssemblyLibrary.model_validate({
        "version": "t", "description": "t", "dependency_rules": list(rules),
        "assemblies": [{
            "id": pid, "name": pid, "description": "t", "triggers": ["t"], "questions_required": [],
            "phases": [{"phase": "Lavori", "skus": [{"sku": sku, "unit": "mq", "qty_formula": "mq", "note": note}]}],
        } for pid, sku, note in assemblies],
    })


@pytest.mark.parametrize(("kept", "by_hand"), [(False, []), (True, ["BAG-SAN-001"])], ids=["covered", "kept"])
def test_a_stored_item_the_package_has_under_its_new_code_is_not_quoted_twice(
    units: dict[str, str], kept: bool, by_hand: list[str]
) -> None:
    library = _floors_library(("ASM-T", "BAG-POSA-001", "n"))
    book = {**{sku: unit for sku, unit in units.items() if sku != "BAG-SAN-001"}, "BAG-POSA-001": "mq"}
    spec = _stored(
        "t", measures=[StoredMeasure(name="mq", value=1, source="declared")],
        packages=[StoredPackage(assembly_id="ASM-T")],
        extra_items=[StoredExtraItem(sku="BAG-SAN-001", qty=1, kept=kept)],
    )

    result = expand_stored_spec(spec, library, book)

    assert _qty(result) == {"BAG-POSA-001": Decimal("1.00")}
    assert [m.sku for m in result.manual_work] == by_hand


def test_a_line_out_of_the_price_book_tells_the_team_how_much(units: dict[str, str]) -> None:
    book = {sku: unit for sku, unit in units.items() if sku != "MUR-001"}
    spec = _stored("t", extra_items=[StoredExtraItem(sku="MUR-001", qty=4.5)])

    result = expand_stored_spec(spec, _one_line_library("mq"), book)

    assert _checks(result) == ["MUR-001: non più a listino, quantità 4,5: da quotare a mano"]


def test_a_code_quoted_by_hand_is_one_work_with_its_whole_quantity(units: dict[str, str]) -> None:
    library = _floors_library(
        ("ASM-A", "PIT-001", "nota A"), ("ASM-B", "PIT-001", "nota B"),
        rules=({"rule": "mano", "triggers_sku": ["PIT-001"], "by_hand": True},),
    )

    result = _run(library, units, _analysis(("ASM-A", []), ("ASM-B", [])), mq="6")

    assert result.lines == []
    assert [m.work for m in result.manual_work] == ["nota A (PIT-001) (da valutare)"]
    assert _checks(result) == ["PIT-001: da quotare a mano, il prezzo di listino non si applica (quantità 12)"]


def test_two_values_of_a_perimeter_are_asked_not_estimated(units: dict[str, str]) -> None:
    library = _one_line_library("ml_perimetro")
    two = [SpecMeasure(name="ml_perimetro", value=value, source="declared") for value in (12, 18)]

    result = _run(library, units, _analysis(("ASM-T", []), measures=two), mq="16")

    spec = _stored(
        "t", measures=[StoredMeasure(name="mq", value=16, source="declared")],
        packages=[StoredPackage(assembly_id="ASM-T")], conflicts={"ml_perimetro": [12.0, 18.0]},
    )
    for found in (result, expand_stored_spec(spec, library, units)):
        assert (found.lines, found.missing_measures) == ([], ["ml_perimetro"])
        assert not any("Perimetro" in note for note in _checks(found))


def test_two_perimeters_without_the_floor_area_ask_which_perimeter(units: dict[str, str]) -> None:
    """Asking for the floor area would not unblock the line: nothing is estimated from it here."""
    two = [SpecMeasure(name="ml_perimetro", value=value, source="declared") for value in (12, 18)]

    result = _run(_one_line_library("ml_perimetro"), units, _analysis(("ASM-T", []), measures=two))

    assert (result.lines, result.missing_measures) == ([], ["ml_perimetro"])


# ── Review of L4 ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("old_kitchen", ["if_cucina_da_buttare", "if_cucina_da_rimontare"])
def test_the_old_kitchen_does_not_keep_the_floor(library, units, old_kitchen):
    analysis = _analysis(("ASM-CUCINA-FULL", [old_kitchen]))

    expansion = _run(library, units, analysis, mq="12", ml_pensili="4")

    assert "DEM-002" in {line.sku for line in expansion.lines}


def test_the_zl_skim_coat_takes_the_filler(library, units):
    analysis = _analysis(("ASM-PARETI-BIANCHE", ["if_stucco", "if_rasatura_zl"]))

    expansion = _run(library, units, analysis, mq_pareti="37")

    assert {line.sku for line in expansion.lines} == {"MUR-008", "PIT-001"}


def test_a_kept_floor_has_no_warning_on_the_floor(library, units):
    analysis = _analysis(("ASM-CUCINA-FULL", []), elements={"pavimento": "keep"})

    expansion = _run(library, units, analysis, mq="12", ml_pensili="4")

    assert not [w for w in expansion.warnings if w.kind == "choice_defaulted"]


@pytest.mark.parametrize(("sku", "mq"), [("INF-FIN-003", "1.40"), ("INF-PFI-001", "2.40")])
def test_a_single_window_line_becomes_the_package(
    library: AssemblyLibrary, units: dict[str, str], sku: str, mq: str
) -> None:
    """The model's quantity never becomes a price: the code computes the windows, and a
    French window asked on its own stays a French window."""
    expansion = _run(library, units, _analysis(extras=[(sku, 9)]))

    assert {s: q for s, q in _qty(expansion).items() if s in ("INF-FIN-003", "INF-PFI-001")} == {sku: Decimal(mq)}
    assert {line.assembly_id for line in expansion.lines} == {"ASM-INFISSI"}


def test_a_french_window_asked_on_its_own_joins_the_windows_described(
    library: AssemblyLibrary, units: dict[str, str]
) -> None:
    described = WindowSaid(kind="finestra", count=2, width_m=None, height_m=None, opening=None)
    analysis = _analysis(extras=[("INF-PFI-001", 1)]).model_copy(update={"windows": [described]})

    qty = _qty(_run(library, units, analysis))

    assert (qty["INF-FIN-003"], qty["INF-PFI-001"]) == (Decimal("2.80"), Decimal("2.40"))
