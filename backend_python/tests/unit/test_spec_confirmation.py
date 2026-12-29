"""Phase 140 step 3: what the client confirmed on the card survives a new analysis.

A confirmed measure or element choice changes only from the card: a different
value from the model becomes a proposal for the client and a check for the team.
"""
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from src.schemas.confirmation import ChoiceConfirmation, ConfirmationUpdate, MeasureConfirmation, MeasureState
from src.schemas.intervention_spec import (
    ADMIN_CHECKS_MAX,
    ClientRequest,
    PrezzarioLine,
    RoomInterventionSpec,
    StoredAdminCheck,
    StoredElementChoice,
    StoredExtraItem,
    StoredMeasure,
    StoredMeasureSource,
    StoredPackage,
    StoredPackageChoice,
)
from src.schemas.windows import StoredWindow
from src.services.insight_engine import ElementChoice, InsightAnalysis, SpecMeasure
from src.services.spec_confirmation import (
    analysis_from_spec,
    apply_confirmations,
    capped_checks,
    choice_checks,
    confirm,
    confirmations_only,
    expansion_inputs,
    has_unconfirmed_measures,
    measure_needs_answer,
    proposal_notes,
    same_confirmations,
    spec_measures,
    team_checks,
    unassigned_note,
    window_check_items,
    windows_note,
)

T0 = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)


def _spec(
    measures: list[StoredMeasure] | None = None, choices: list[StoredElementChoice] | None = None
) -> RoomInterventionSpec:
    return RoomInterventionSpec(
        measures=measures or [], element_choices=choices or [], library_version="2.1.0", generated_at=T0
    )


def _confirmed(name: str, value: float, proposed: float | None = None) -> StoredMeasure:
    return StoredMeasure(name=name, value=value, source="confirmed", proposed=proposed)


def test_without_a_stored_spec_the_fresh_one_is_kept() -> None:
    fresh = _spec([StoredMeasure(name="mq", value=6, source="declared")])
    assert apply_confirmations(fresh, None) == (fresh, [])


def test_confirmed_measure_wins_and_records_proposal() -> None:
    fresh = _spec([StoredMeasure(name="mq", value=6, source="declared")])
    merged, notes = apply_confirmations(fresh, _spec([_confirmed("mq", 8)]))

    assert merged.measures == [_confirmed("mq", 8, proposed=6)]
    assert len(notes) == 1
    assert "pavimento della stanza (m²)" in notes[0] and "8" in notes[0] and "6" in notes[0]


def test_unconfirmed_measure_takes_model_value() -> None:
    stored = _spec([StoredMeasure(name="mq", value=5, source="estimated")])
    fresh = _spec([StoredMeasure(name="mq", value=6, source="declared")])
    assert apply_confirmations(fresh, stored) == (fresh, [])


def test_model_agreeing_with_the_confirmed_value_clears_the_proposal() -> None:
    fresh = _spec([StoredMeasure(name="mq", value=8, source="declared")])
    merged, notes = apply_confirmations(fresh, _spec([_confirmed("mq", 8, proposed=6)]))
    assert merged.measures == [_confirmed("mq", 8)]
    assert notes == []


def test_a_brief_value_is_no_proposal() -> None:
    """The room brief is not a new analysis: it would re-propose the same value every turn."""
    fresh = _spec([StoredMeasure(name="mq", value=5, source="brief")])
    merged, notes = apply_confirmations(fresh, _spec([_confirmed("mq", 8)]))
    assert merged.measures == [_confirmed("mq", 8)]
    assert notes == []


@pytest.mark.parametrize("source", ["photo", "estimated", "calculated"])
def test_only_a_declared_value_proposes_a_change_to_a_confirmed_measure(source: StoredMeasureSource) -> None:
    """A photo reading, an estimate or a calculation is for the team: the client is not asked twice."""
    fresh = _spec([StoredMeasure(name="mq", value=32.8, source=source)])
    merged, notes = apply_confirmations(fresh, _spec([_confirmed("mq", 8)]))
    assert merged.measures == [_confirmed("mq", 8)]
    assert notes == []


def test_a_photo_value_keeps_an_earlier_unanswered_proposal() -> None:
    fresh = _spec([StoredMeasure(name="mq", value=32.8, source="photo")])
    merged, notes = apply_confirmations(fresh, _spec([_confirmed("mq", 8, proposed=6)]))
    assert merged.measures == [_confirmed("mq", 8, 6)]
    assert notes == []


def test_confirmed_measure_kept_when_model_drops_it() -> None:
    fresh = _spec([StoredMeasure(name="mq_pareti", value=14, source="photo")])
    merged, notes = apply_confirmations(fresh, _spec([_confirmed("mq", 8, proposed=6)]))
    # The client has not answered the earlier proposal yet: it stays.
    assert merged.measures == [StoredMeasure(name="mq_pareti", value=14, source="photo"), _confirmed("mq", 8, 6)]
    assert notes == []


def test_confirmed_choice_wins() -> None:
    fresh = _spec(choices=[
        StoredElementChoice(element="sanitari", action="keep"),
        StoredElementChoice(element="piatto_doccia", action="reuse"),
    ])
    stored = _spec(choices=[
        StoredElementChoice(element="sanitari", action="replace", confirmed=True),
        StoredElementChoice(element="rubinetteria", action="keep"),  # not confirmed: the model decides
    ])
    merged, notes = apply_confirmations(fresh, stored)

    assert merged.element_choices == [
        StoredElementChoice(element="sanitari", action="replace", confirmed=True),
        StoredElementChoice(element="piatto_doccia", action="reuse"),
    ]
    assert notes == []  # the choices are checked against the analysis: choice_checks


def test_choice_checks_compare_the_model_explicit_choices() -> None:
    """The stored spec never keeps "replace": the analysis says what the model chose."""
    stored = _spec(choices=[
        StoredElementChoice(element="sanitari", action="keep", confirmed=True),
        StoredElementChoice(element="piatto_doccia", action="replace", confirmed=True),
        StoredElementChoice(element="rubinetteria", action="reuse", confirmed=True),
        StoredElementChoice(element="mobile_bagno", action="keep"),  # not confirmed
    ])
    analysis = InsightAnalysis(summary="Bagno", element_choices=[
        ElementChoice(element="sanitari", action="replace"),
        ElementChoice(element="piatto_doccia", action="keep"),
        ElementChoice(element="mobile_bagno", action="replace"),
    ])
    notes = choice_checks(analysis, stored)

    assert len(notes) == 2
    assert "sanitari" in notes[0] and "lascia in posa" in notes[0] and "sostituisci" in notes[0]
    assert "piatto_doccia" in notes[1]


def test_choice_checks_without_confirmations() -> None:
    analysis = InsightAnalysis(summary="Bagno", element_choices=[ElementChoice(element="sanitari", action="keep")])
    assert choice_checks(analysis, None) == []
    assert choice_checks(analysis, _spec(choices=[StoredElementChoice(element="sanitari", action="keep")])) == []


def test_the_rest_of_the_spec_comes_from_the_new_analysis() -> None:
    fresh = _spec().model_copy(update={"unmapped_work_requests": ["Vespaio"], "library_version": "2.2.0"})
    stored = _spec([_confirmed("mq", 8)]).model_copy(update={"unmapped_work_requests": ["Vecchio"]})
    merged, _ = apply_confirmations(fresh, stored)
    assert merged.unmapped_work_requests == ["Vespaio"] and merged.library_version == "2.2.0"


def test_expansion_inputs_use_the_confirmed_values() -> None:
    analysis = InsightAnalysis(
        summary="Bagno",
        measures=[SpecMeasure(name="mq", value=6, source="declared"), SpecMeasure(name="mq", value=9, source="photo")],
        element_choices=[ElementChoice(element="sanitari", action="keep")],
    )
    stored = _spec(
        [_confirmed("mq", 8), StoredMeasure(name="n_porte", value=2, source="estimated")],
        [StoredElementChoice(element="sanitari", action="replace", confirmed=True)],
    )
    for_expansion, measures = expansion_inputs(analysis, {"mq_pareti": Decimal(14)}, stored)

    assert measures == {"mq_pareti": Decimal(14), "mq": Decimal(8)}  # an unconfirmed stored value is not used
    # The model's values of a confirmed measure are not a conflict any more.
    assert for_expansion.measures == []
    assert [(c.element, c.action) for c in for_expansion.element_choices] == [("sanitari", "replace")]


def test_expansion_inputs_without_a_stored_spec_are_unchanged() -> None:
    analysis = InsightAnalysis(summary="Bagno", measures=[SpecMeasure(name="mq", value=6, source="declared")])
    measures = {"mq": Decimal(6)}
    assert expansion_inputs(analysis, measures, None) == (analysis, measures)


def test_confirmations_only_keeps_what_the_client_confirmed() -> None:
    chat = _spec(
        [_confirmed("mq", 8, proposed=6), StoredMeasure(name="mq_pareti", value=14, source="photo")],
        [StoredElementChoice(element="sanitari", action="keep", confirmed=True),
         StoredElementChoice(element="piatto_doccia", action="reuse")],
    ).model_copy(update={"unmapped_work_requests": ["Vespaio"], "missing_measures": ["n_porte"], "prezzario_lines": [
        PrezzarioLine(work="Vespaio", codice="A.1", unit="mq", unit_price=Decimal("20"), qty=6, score=0.9),
    ]})

    kept = confirmations_only(chat)
    assert kept is not None
    assert kept.measures == [_confirmed("mq", 8, proposed=6)]
    assert kept.element_choices == [StoredElementChoice(element="sanitari", action="keep", confirmed=True)]
    assert kept.unmapped_work_requests == [] and kept.missing_measures == []
    assert kept.prezzario_lines == [], "the chat's priced works are the new analysis's to find again"


def test_confirmations_only_without_confirmations() -> None:
    assert confirmations_only(None) is None
    assert confirmations_only(_spec([StoredMeasure(name="mq", value=6, source="declared")])) is None


def test_a_confirmed_measure_is_never_missing_nor_in_conflict() -> None:
    """A confirmation made during the analysis: the fresh spec still lists the measure as missing."""
    fresh = _spec().model_copy(update={"missing_measures": ["mq", "n_porte"], "conflicts": {"mq": [6.0, 9.0]}})
    merged, _ = apply_confirmations(fresh, _spec([_confirmed("mq", 8)]))
    assert merged.missing_measures == ["n_porte"] and merged.conflicts == {}


def test_conflicting_new_values_for_a_confirmed_measure_are_a_team_check() -> None:
    """The model gives several values for a confirmed measure: no proposal (which one?),
    but the team reads them."""
    fresh = _spec().model_copy(update={"conflicts": {"mq": [6.0, 9.5]}})
    merged, notes = apply_confirmations(fresh, _spec([_confirmed("mq", 8)]))
    assert merged.measures == [_confirmed("mq", 8)]
    assert len(notes) == 1
    assert "pavimento della stanza (m²)" in notes[0] and "8" in notes[0] and "6" in notes[0] and "9.5" in notes[0]


def test_unassigned_note_lists_what_the_client_confirmed() -> None:
    chat = _spec([_confirmed("mq", 8)], [StoredElementChoice(element="sanitari", action="keep", confirmed=True)])
    note = unassigned_note(chat)
    assert "non assegnate" in note
    assert "pavimento della stanza (m²) 8" in note and "sanitari: lascia in posa" in note


# ── The card: a section confirmed by the client ───────────────────────────────


def test_confirm_marks_measures_and_choices_as_the_client_s() -> None:
    stored = _spec(
        [StoredMeasure(name="mq", value=6, source="declared"), _confirmed("mq_pareti", 14, proposed=15)],
        [StoredElementChoice(element="sanitari", action="keep")],
    ).model_copy(update={"missing_measures": ["n_porte"], "conflicts": {"n_porte": [1.0, 2.0]}})
    update = ConfirmationUpdate(
        measures=[MeasureConfirmation(name="mq_pareti", value=15), MeasureConfirmation(name="n_porte", value=2)],
        element_choices=[ChoiceConfirmation(element="sanitari", action="reuse"),
                         ChoiceConfirmation(element="rubinetteria", action="replace")],
    )
    confirmed = confirm(stored, update)

    assert confirmed.measures == [
        StoredMeasure(name="mq", value=6, source="declared"),  # not on the card this time: unchanged
        _confirmed("mq_pareti", 15),  # the proposal accepted: no proposal left
        _confirmed("n_porte", 2),
    ]
    assert confirmed.element_choices == [
        StoredElementChoice(element="sanitari", action="reuse", confirmed=True),
        StoredElementChoice(element="rubinetteria", action="replace", confirmed=True),
    ]
    assert confirmed.missing_measures == [] and confirmed.conflicts == {}


def test_analysis_from_spec_reads_what_expand_needs() -> None:
    spec = _spec(
        [StoredMeasure(name="mq", value=6, source="declared")],
        [StoredElementChoice(element="sanitari", action="keep", confirmed=True)],
    ).model_copy(update={
        "packages": [StoredPackage(assembly_id="ASM-BAGNO-FULL", conditions=["if_doccia"])],
        "extra_items": [StoredExtraItem(sku="SC-002", qty=1)],
        "unmapped_work_requests": ["Vespaio aerato"],
    })
    analysis = analysis_from_spec(spec, "Bagno")

    assert analysis.summary == "Bagno"
    assert [(p.assembly_id, p.conditions) for p in analysis.packages] == [("ASM-BAGNO-FULL", ["if_doccia"])]
    assert [(c.element, c.action) for c in analysis.element_choices] == [("sanitari", "keep")]
    assert [(s.sku, s.qty) for s in analysis.suggestions] == [("SC-002", 1)]
    assert analysis.unmapped_work_requests == ["Vespaio aerato"]
    assert analysis.measures == []  # expand reads them from spec_measures
    assert spec_measures(spec) == {"mq": Decimal(6)}


def test_same_confirmations_compares_only_what_the_client_confirmed() -> None:
    a = _spec([_confirmed("mq", 8, proposed=6), StoredMeasure(name="n_porte", value=1, source="photo")])
    b = _spec([_confirmed("mq", 8)])
    assert same_confirmations(a, b)
    assert same_confirmations(None, _spec([StoredMeasure(name="mq", value=6, source="declared")]))
    assert not same_confirmations(b, _spec([_confirmed("mq", 9)]))
    assert not same_confirmations(None, _spec(choices=[StoredElementChoice(element="s", action="keep", confirmed=True)]))


@pytest.mark.parametrize(("source", "needs_answer"), [
    # What the client said, the room brief and the code's calculation are accepted as they are (U3).
    ("confirmed", False), ("declared", False), ("brief", False), ("calculated", False),
    # A photo reading or the model's estimate, without a figure from the client: the client confirms it.
    ("photo", True), ("estimated", True),
])
def test_a_measure_needs_an_answer_only_when_nobody_gave_it(source: StoredMeasureSource, needs_answer: bool) -> None:
    assert measure_needs_answer(StoredMeasure(name="mq", value=6, source=source), {}) is needs_answer


def test_a_missing_measure_needs_an_answer() -> None:
    missing = MeasureState(name="mq", label="pavimento", value=None, source=None)
    assert measure_needs_answer(missing, {})


def test_a_measure_in_conflict_needs_an_answer() -> None:
    assert measure_needs_answer(StoredMeasure(name="mq", value=6, source="declared"), {"mq": [6.0, 8.0]})
    assert not measure_needs_answer(StoredMeasure(name="mq", value=6, source="declared"), {"mq_pareti": [6.0, 8.0]})


def test_an_unanswered_proposal_needs_an_answer() -> None:
    assert measure_needs_answer(_confirmed("mq", 8, proposed=6), {})


def test_unconfirmed_measures_are_only_the_ones_to_answer() -> None:
    declared = StoredMeasure(name="mq", value=6, source="declared")
    photo = StoredMeasure(name="mq_pareti", value=20, source="photo")
    assert not has_unconfirmed_measures(_spec([declared]))
    assert has_unconfirmed_measures(_spec([_confirmed("mq", 6), photo]))
    assert not has_unconfirmed_measures(_spec([_confirmed("mq", 6)]))
    assert not has_unconfirmed_measures(_spec())
    assert has_unconfirmed_measures(_spec([declared]).model_copy(update={"conflicts": {"mq": [6.0, 8.0]}}))
    assert has_unconfirmed_measures(_spec([declared]).model_copy(update={"missing_measures": ["mq_pareti"]}))


def test_a_proposal_the_client_has_not_answered_is_unconfirmed() -> None:
    assert has_unconfirmed_measures(_spec([_confirmed("mq", 8, proposed=6)]))


def test_a_proposal_note_without_a_unit_shows_the_bare_count():
    spec = RoomInterventionSpec.model_validate({
        "library_version": "2.1.0", "generated_at": datetime(2026, 11, 13, tzinfo=UTC),
        "measures": [{"name": "n_porte", "value": 2, "source": "confirmed", "proposed": 3}],
    })
    assert proposal_notes(spec) == [
        "numero di porte interne da sostituire: calcolato su 2, il valore confermato da te. "
        "Il nuovo valore 3 è nella scheda qui sotto: confermalo lì per usarlo."
    ]


# Test chat of 18/11: "Bagno pavimento 10 / 13 m²" in three turns in a row, one per
# call of the quote tool while the proposal waited on the card.

def test_a_proposal_already_reported_is_not_repeated() -> None:
    before = _spec([_confirmed("mq", 10, proposed=13)])
    assert proposal_notes(_spec([_confirmed("mq", 10, proposed=13)]), before) == []


def test_a_new_proposal_is_reported() -> None:
    notes = proposal_notes(_spec([_confirmed("mq", 10, proposed=13)]), _spec([_confirmed("mq", 10)]))
    assert len(notes) == 1 and "13 m²" in notes[0]


def test_a_changed_proposal_is_reported_again() -> None:
    notes = proposal_notes(_spec([_confirmed("mq", 10, proposed=15)]), _spec([_confirmed("mq", 10, proposed=13)]))
    assert len(notes) == 1 and "15 m²" in notes[0]


def test_a_proposal_on_another_confirmed_value_is_reported() -> None:
    """The client confirmed 12 on the card, the model still says 13: news for the client."""
    notes = proposal_notes(_spec([_confirmed("mq", 12, proposed=13)]), _spec([_confirmed("mq", 10, proposed=13)]))
    assert len(notes) == 1 and "12 m²" in notes[0]


def test_without_a_stored_spec_every_proposal_is_reported() -> None:
    assert len(proposal_notes(_spec([_confirmed("mq", 10, proposed=13)]), None)) == 1


# ── The team's checks the card keeps (no analysis when it recomputes) ────────

def _checked(*checks: StoredAdminCheck, conflicts: dict[str, list[float]] | None = None) -> RoomInterventionSpec:
    return _spec([StoredMeasure(name="mq", value=6, source="declared")]).model_copy(
        update={"admin_checks": list(checks), "conflicts": conflicts or {}}
    )


def test_confirming_a_measure_drops_its_checks_and_keeps_the_others() -> None:
    spec = _checked(
        StoredAdminCheck(message="mq: più valori", measure="mq"),
        StoredAdminCheck(message="sanitari: confermato Lascia", element="sanitari"),
        StoredAdminCheck(message="Bagno scelto più volte"),
    )
    confirmed = confirm(spec, ConfirmationUpdate(measures=[MeasureConfirmation(name="mq", value=8)]))
    assert [c.message for c in confirmed.admin_checks] == ["sanitari: confermato Lascia", "Bagno scelto più volte"]

    rechosen = confirm(spec, ConfirmationUpdate(element_choices=[ChoiceConfirmation(element="sanitari", action="keep")]))
    assert [c.message for c in rechosen.admin_checks] == ["mq: più valori", "Bagno scelto più volte"]


def test_team_checks_rebuild_open_conflicts_and_read_the_stored_ones() -> None:
    spec = _checked(StoredAdminCheck(message="Bagno scelto più volte"), conflicts={"mq_pareti": [20.0, 25.5]})
    checks = team_checks(spec)
    assert checks == [
        "Valori diversi per mq_pareti (20 e 25.5): forse stanze diverse, misura non usata",
        "Bagno scelto più volte",
    ]
    # Confirmed: the conflict is settled, its check gone.
    settled = confirm(spec, ConfirmationUpdate(measures=[MeasureConfirmation(name="mq_pareti", value=22)]))
    assert team_checks(settled) == ["Bagno scelto più volte"]


def test_an_old_spec_without_admin_checks_reads() -> None:
    old = {"library_version": "2.1.0", "generated_at": T0.isoformat()}
    assert RoomInterventionSpec.model_validate(old).admin_checks == []


def test_confirmations_only_leaves_the_checks_behind() -> None:
    spec = _checked(StoredAdminCheck(message="x"))
    spec = spec.model_copy(update={"measures": [StoredMeasure(name="mq", value=8, source="confirmed")]})
    moved = confirmations_only(spec)
    assert moved is not None and moved.admin_checks == []


def test_confirmations_only_leaves_the_requests_behind() -> None:
    chat = _spec([_confirmed("mq", 8)]).model_copy(update={"client_requests": [
        ClientRequest(intent="do_not_touch", element="scarichi", words="non spostare gli scarichi"),
    ]})
    moved = confirmations_only(chat)
    assert moved is not None and moved.client_requests == []


def test_stored_checks_are_capped() -> None:
    checks = capped_checks([StoredAdminCheck(message=f"c{i}") for i in range(30)] + [StoredAdminCheck(message="c1")])
    assert len(checks) == ADMIN_CHECKS_MAX and len({c.message for c in checks}) == ADMIN_CHECKS_MAX


def test_confirming_the_same_value_again_answers_no_check() -> None:
    """The card sends every value of the section: an unchanged one is no answer."""
    spec = _spec(
        [StoredMeasure(name="mq", value=8, source="confirmed")],
        [StoredElementChoice(element="sanitari", action="keep", confirmed=True)],
    ).model_copy(update={"admin_checks": [
        StoredAdminCheck(message="mq: più valori", measure="mq"),
        StoredAdminCheck(message="sanitari: la nuova analisi indica Sostituisci", element="sanitari"),
    ]})
    same = ConfirmationUpdate(
        measures=[MeasureConfirmation(name="mq", value=8)],
        element_choices=[ChoiceConfirmation(element="sanitari", action="keep")],
    )
    assert confirm(spec, same).admin_checks == spec.admin_checks

    changed = ConfirmationUpdate(
        measures=[MeasureConfirmation(name="mq", value=9)],
        element_choices=[ChoiceConfirmation(element="sanitari", action="replace")],
    )
    assert confirm(spec, changed).admin_checks == []


def test_a_long_note_is_cut_never_an_error() -> None:
    assert len(StoredAdminCheck(message="x" * 900).message) == 500
    fresh = _spec([StoredMeasure(name="mq", value=6, source="declared")]).model_copy(
        update={"conflicts": {"mq": [float(v) for v in range(1, 200)]}}
    )
    stored = _spec([StoredMeasure(name="mq", value=8, source="confirmed")])
    merged = apply_confirmations(fresh, stored)[0]
    assert len(merged.admin_checks) == 1 and len(merged.admin_checks[0].message) == 500
    RoomInterventionSpec.model_validate(merged.model_dump())  # reads again


def test_a_spec_without_checks_is_stored_without_the_field() -> None:
    """A backend rolled back past admin_checks (extra="forbid") still reads it."""
    assert "admin_checks" not in _spec().model_dump()
    assert _checked(StoredAdminCheck(message="x")).model_dump()["admin_checks"] == [
        {"message": "x", "measure": None, "element": None}
    ]


def _windows_of(*sources: str) -> RoomInterventionSpec:
    return _spec().model_copy(update={"windows": [
        StoredWindow.model_validate({"kind": "finestra", "count": i + 1, "size_source": source, "count_source": source})
        for i, source in enumerate(sources)
    ]})


def test_the_confirmed_windows_stay_over_a_new_analysis() -> None:
    merged = apply_confirmations(_windows_of("declared"), _windows_of("confirmed"))[0]
    assert [w.size_source for w in merged.windows] == ["confirmed"]
    kept = apply_confirmations(_windows_of("declared"), _windows_of("photo", "reserve"))[0]
    assert [w.size_source for w in kept.windows] == ["declared"]


def test_confirmed_windows_count_among_the_confirmations() -> None:
    confirmed = _windows_of("confirmed")
    assert not same_confirmations(confirmed, _windows_of("declared"))
    assert same_confirmations(_windows_of("photo"), _windows_of("declared"))
    only = confirmations_only(_windows_of("declared", "confirmed"))
    assert only is not None and [w.size_source for w in only.windows] == ["declared", "confirmed"]
    assert confirmations_only(_windows_of("declared")) is None


def test_one_confirmed_row_keeps_the_whole_group_over_a_new_analysis() -> None:
    stored = _windows_of("declared", "confirmed", "reserve")
    merged = apply_confirmations(_windows_of("declared"), stored)[0]
    assert merged.windows == stored.windows
    only = confirmations_only(stored)
    assert only is not None and only.windows == stored.windows


def _window(kind: str = "finestra", count: int = 1, width: float | None = None, height: float | None = None,
            size: str = "reserve", number: str = "declared", opening: str | None = None) -> StoredWindow:
    return StoredWindow.model_validate({
        "kind": kind, "count": count, "width_m": width, "height_m": height, "opening": opening,
        "size_source": size, "count_source": number,
    })


def _from_the_card(*rows: StoredWindow, **change: object) -> ConfirmationUpdate:
    """The rows as the card sends them back: no sources. `change` edits the first one."""
    sent = [row.model_dump(exclude={"size_source", "count_source"}) for row in rows]
    sent[0].update(change)
    return ConfirmationUpdate.model_validate({"windows": sent})


def _with_windows(*rows: StoredWindow) -> RoomInterventionSpec:
    return _spec().model_copy(update={"windows": list(rows)})


def test_an_untouched_reserve_or_photo_size_is_not_confirmed() -> None:
    """Its warning to the technician and the width of the price range must stay."""
    photo = _window(width=1.2, height=1.4, size="photo", number="photo")
    reserve = _window(kind="porta_finestra", size="reserve", number="reserve")

    rows = confirm(_with_windows(photo, reserve), _from_the_card(photo, reserve, count=3)).windows

    assert [(r.size_source, r.count_source, r.count) for r in rows] == [
        ("photo", "confirmed", 3), ("reserve", "confirmed", 1),
    ]


@pytest.mark.parametrize(("change", "size_source"), [
    pytest.param({"width_m": 1.0}, "confirmed", id="a-new-side"),
    pytest.param({"width_m": None, "height_m": None}, "reserve", id="sides-erased"),
    pytest.param({"opening": "scorrevole"}, "declared", id="only-the-opening"),
    pytest.param({"kind": "porta_finestra"}, "declared", id="only-the-kind"),
])
def test_a_size_is_the_client_s_only_when_they_change_it(change: dict[str, object], size_source: str) -> None:
    stored = _window(count=2, width=1.2, height=1.4, size="declared")

    [row] = confirm(_with_windows(stored), _from_the_card(stored, **change)).windows

    assert (row.size_source, row.count_source) == (size_source, "confirmed")


def test_the_sources_follow_the_row_not_its_place() -> None:
    """A row taken out on the card: the ones left keep their own source."""
    first = _window(width=1.2, height=1.4, size="declared")
    second = _window(width=0.8, height=1.0, size="photo")

    [row] = confirm(_with_windows(first, second), _from_the_card(second)).windows

    assert (row.width_m, row.size_source) == (0.8, "photo")


def test_saved_windows_drop_the_check_of_a_chat_that_said_otherwise() -> None:
    stored = _window(count=2, size="reserve")
    spec = _with_windows(stored).model_copy(update={"admin_checks": [
        StoredAdminCheck(message="la chat dice altro", measure="n_finestre"),
        StoredAdminCheck(message="altra nota"),
    ]})

    checks = confirm(spec, _from_the_card(stored, count=3)).admin_checks

    assert [c.message for c in checks] == ["altra nota"]


def test_a_confirmation_without_windows_leaves_them() -> None:
    stored = _window(width=1.2, height=1.4, size="photo", number="photo")
    update = ConfirmationUpdate(measures=[MeasureConfirmation(name="mq", value=6)])

    assert confirm(_with_windows(stored), update).windows == [stored]


_CARD = _with_windows(
    _window(count=2, width=1.2, height=1.4, size="confirmed", number="confirmed", opening="battente"),
    _window(count=1, width=0.8, height=1.0, size="confirmed", number="confirmed", opening="battente"),
)


def _says(*windows: dict[str, object]) -> InsightAnalysis:
    return InsightAnalysis.model_validate({"summary": "", "windows": list(windows)})


@pytest.mark.parametrize("said", [
    pytest.param({}, id="nothing-about-them"),
    pytest.param({"count": 2}, id="one-group-s-number"),
    pytest.param({"count": 3}, id="all-of-them"),
    pytest.param({"width_m": 0.8, "height_m": 1.0, "opening": "battente"}, id="one-row-s-size"),
])
def test_a_chat_that_agrees_with_the_card_is_no_news(said: dict[str, object]) -> None:
    assert window_check_items(_says({"kind": "finestra", **said}), _CARD) == []


@pytest.mark.parametrize("said", [
    pytest.param({"kind": "finestra", "count": 4}, id="another-number"),
    pytest.param({"kind": "finestra", "width_m": 1.0, "height_m": 1.0}, id="another-size"),
    pytest.param({"kind": "finestra", "opening": "scorrevole"}, id="another-opening"),
    pytest.param({"kind": "porta_finestra"}, id="a-kind-not-on-the-card"),
])
def test_a_chat_that_contradicts_the_card_is_a_check(said: dict[str, object]) -> None:
    [check] = window_check_items(_says(said), _CARD)

    assert check.measure == "n_finestre" and "Usata la scheda" in check.message


_WINDOWS_HOLD = "Finestre: valgono quelle che hai confermato nella scheda qui sotto. Per cambiarle, correggile lì."
_FOUR = {"kind": "finestra", "count": 4}


def test_the_client_reads_that_the_card_windows_hold() -> None:
    assert windows_note(_says(_FOUR), _CARD, None) == [_WINDOWS_HOLD]
    assert windows_note(_says(_FOUR), _CARD, _CARD) == [_WINDOWS_HOLD]


def test_the_same_disagreement_is_told_once() -> None:
    before = _CARD.model_copy(update={"admin_checks": window_check_items(_says(_FOUR), _CARD)})

    assert windows_note(_says(_FOUR), _CARD, before) == []
    assert windows_note(_says({"kind": "finestra", "count": 5}), _CARD, before) == [_WINDOWS_HOLD]


def test_no_note_when_the_chat_agrees_or_nothing_was_confirmed() -> None:
    assert windows_note(_says({"kind": "finestra", "count": 2}), _CARD, None) == []
    assert windows_note(_says(), _CARD, None) == []
    assert windows_note(_says(_FOUR), _with_windows(_window(count=2)), None) == []


def test_unconfirmed_windows_follow_the_chat_without_a_check() -> None:
    assert window_check_items(_says({"kind": "finestra", "count": 4}), _with_windows(_window(count=2))) == []
    assert window_check_items(_says({"kind": "finestra", "count": 4}), None) == []


def test_the_unassigned_note_names_the_windows() -> None:
    chat = _with_windows(
        _window(count=2, width=1.2, height=1.4, size="confirmed", number="confirmed"),
        _window(kind="porta_finestra", number="confirmed"),
    )

    assert "2 finestre 1,20 × 1,40 m; 1 porta-finestra" in unassigned_note(chat)


def test_a_photo_size_stays_the_photo_s_when_only_the_kind_changes() -> None:
    photo = _window(width=0.9, height=2.2, size="photo", number="photo")

    [row] = confirm(_with_windows(photo), _from_the_card(photo, kind="porta_finestra")).windows

    assert row.size_source == "photo"


def test_the_untouched_row_keeps_its_source_when_another_is_given_its_size() -> None:
    typed = _window(width=1.0, height=1.0, size="declared")
    photo = _window(count=4, width=1.2, height=1.4, size="photo")

    rows = confirm(_with_windows(typed, photo), _from_the_card(typed, photo, width_m=1.2, height_m=1.4)).windows

    assert [r.size_source for r in rows] == ["confirmed", "photo"]


def test_equal_groups_of_the_chat_that_the_card_has_in_one_row_are_no_news() -> None:
    card = _with_windows(_window(count=2, width=1.2, height=1.4, size="confirmed", number="confirmed"))
    one = {"kind": "finestra", "count": 1, "width_m": 1.2, "height_m": 1.4}

    assert window_check_items(_says(one, one), card) == []


# ── The choices of a package (L5, PR 5) ──────────────────────────────────────

def _laying(option: str) -> StoredPackageChoice:
    return StoredPackageChoice(assembly_id="ASM-PAVIMENTO", choice="posa_pavimento", option=option)


def _with_floor(*chosen: StoredPackageChoice, package: str = "ASM-PAVIMENTO") -> RoomInterventionSpec:
    return _spec().model_copy(update={
        "packages": [StoredPackage(assembly_id=package)], "package_choices": list(chosen),
    })


def test_a_confirmed_choice_survives_a_new_analysis() -> None:
    """Even while the analysis leaves the package out: it comes back as confirmed."""
    without, notes = apply_confirmations(_with_floor(package="ASM-BAGNO-FULL"), _with_floor(_laying("sopra")))
    assert without.package_choices == [_laying("sopra")] and notes == []

    back, _ = apply_confirmations(_with_floor(), without)
    assert back.package_choices == [_laying("sopra")]


def test_package_choices_count_among_the_confirmations() -> None:
    chat = _with_floor(_laying("sopra"))

    kept = confirmations_only(chat)
    assert kept is not None and kept.package_choices == [_laying("sopra")] and kept.packages == []
    assert same_confirmations(chat, kept)
    assert not same_confirmations(None, chat)
    assert not same_confirmations(chat, _with_floor(_laying("togliere")))
    assert "Posa del pavimento: Posare sopra" in unassigned_note(chat, ["Posa del pavimento: Posare sopra"])


def test_a_package_choice_answers_its_check_only_when_it_changes() -> None:
    check = StoredAdminCheck(message="la nuova analisi indica altro", element="ASM-PAVIMENTO:posa_pavimento")
    spec = _with_floor(_laying("sopra")).model_copy(update={"admin_checks": [check]})

    def chosen(option: str) -> ConfirmationUpdate:
        return ConfirmationUpdate.model_validate({"package_choices": [_laying(option).model_dump()]})

    assert confirm(spec, chosen("sopra")).admin_checks == [check]
    changed = confirm(spec, chosen("togliere"))
    assert changed.admin_checks == [] and changed.package_choices == [_laying("togliere")]
    first = confirm(spec.model_copy(update={"package_choices": []}), chosen("sopra"))
    assert first.admin_checks == [] and first.package_choices == [_laying("sopra")]
