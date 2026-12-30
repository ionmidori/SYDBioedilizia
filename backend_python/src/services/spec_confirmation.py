"""What the client confirmed on the card, against a new analysis (Phase 140, step 3).

A measure, an element choice or a package choice the client confirmed changes only from the card.
A new analysis that gives another value leaves it in place: the new value is
kept as a proposal the card shows to the client, and the team gets a check
(`admin_check`). What the card confirms (`confirm`) is expanded again by code,
without the model (`analysis_from_spec`). Pure: no I/O.
"""
import re
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Protocol

from src.core.money import to_decimal
from src.schemas.assembly_library import MEASURE_LABELS, ElementAction
from src.schemas.confirmation import ConfirmationUpdate
from src.schemas.intervention_spec import (
    ADMIN_CHECKS_MAX,
    RoomInterventionSpec,
    StoredAdminCheck,
    StoredElementChoice,
    StoredMeasure,
    StoredMeasureSource,
    StoredPackageChoice,
)
from src.schemas.windows import StoredWindow
from src.services.client_requests import merge_requests, without_lifted_limits
from src.services.insight_engine import ElementChoice, InsightAnalysis, SKUItemSuggestion
from src.services.intervention_expansion import (
    ACTION_LABELS,
    STORED_EXTRA_REASONING,
    KeptItem,
    conflict_check,
    requested_actions,
)
from src.services.package_choices import choice_key
from src.services.window_measures import card_disagreements, card_rows, confirmed_group, window_text

# The measure a check on the windows is filed under: saving the rows answers it.
WINDOWS_CHECK = "n_finestre"
# A measure label ends with its unit: "pavimento della stanza (m²)".
_LABEL_UNIT = re.compile(r"(.+) \(([^()]+)\)")
# Values nobody gave: a photo reading, the model's estimate. The client confirms them on the card.
_SOURCES_TO_CONFIRM: frozenset[StoredMeasureSource | None] = frozenset({"photo", "estimated"})


def _number(value: float) -> str:
    return f"{to_decimal(value).normalize():f}"


def _confirmed_measures(spec: RoomInterventionSpec) -> dict[str, StoredMeasure]:
    return {m.name: m for m in spec.measures if m.source == "confirmed"}


def _confirmed_choices(spec: RoomInterventionSpec) -> dict[str, StoredElementChoice]:
    return {c.element: c for c in spec.element_choices if c.confirmed}


def _package_choices(spec: RoomInterventionSpec) -> dict[str, StoredPackageChoice]:
    """Every stored one is confirmed: only the card writes them."""
    return {choice_key(c.assembly_id, c.choice): c for c in spec.package_choices}


def _settled(spec: RoomInterventionSpec) -> RoomInterventionSpec:
    """A confirmed measure is neither missing nor in conflict any more."""
    confirmed = _confirmed_measures(spec)
    return spec.model_copy(update={
        "missing_measures": [name for name in spec.missing_measures if name not in confirmed],
        "conflicts": {name: values for name, values in spec.conflicts.items() if name not in confirmed},
    })


def _merged_measure(fresh: StoredMeasure | None, confirmed: StoredMeasure, notes: list[str]) -> StoredMeasure:
    """The confirmed measure, with the model's new value as its proposal.

    Only a value the client declared in the chat is a proposal. The room brief's,
    the code's calculation, a photo reading and an estimate are no new word from
    the client: the measure stays as it was, an unanswered proposal included (a
    photo estimate stays on the room for the team)."""
    if fresh is None or fresh.source != "declared":
        return confirmed
    if fresh.value == confirmed.value:
        return confirmed.model_copy(update={"proposed": None})
    notes.append(_proposal_note(confirmed.name, confirmed.value, fresh.value))
    return confirmed.model_copy(update={"proposed": fresh.value})


def _proposal_note(name: str, confirmed: float, proposed: float) -> str:
    return (
        f"{MEASURE_LABELS.get(name, name)}: il cliente ha confermato {_number(confirmed)}, "
        f"la nuova analisi indica {_number(proposed)}. Usato il valore confermato, proposta mostrata al cliente"
    )


def _conflict_note(name: str, confirmed: float, values: list[float]) -> str:
    """The model gave several values for a confirmed measure: no proposal (which one?), a check."""
    found = ", ".join(_number(value) for value in values)
    return (
        f"{MEASURE_LABELS.get(name, name)}: il cliente ha confermato {_number(confirmed)}, "
        f"la nuova analisi indica più valori ({found}). Usato il valore confermato"
    )


def _label_and_unit(name: str) -> tuple[str, str]:
    """"pavimento della stanza (m²)" -> ("pavimento della stanza", " m²"); a count has no unit."""
    label = MEASURE_LABELS.get(name, name)
    found = _LABEL_UNIT.fullmatch(label)
    return (found.group(1), f" {found.group(2)}") if found else (label, "")


def proposal_notes(spec: RoomInterventionSpec, before: RoomInterventionSpec | None = None) -> list[str]:
    """For the client: each confirmed measure the lines used while a new value
    waits on the card. The agent reports these, never a value of its own.
    With the spec stored `before` this call, only the news: a proposal already
    reported on the same confirmed value is not said again every turn."""
    reported = {(m.name, m.value, m.proposed) for m in before.measures} if before is not None else set()
    notes = []
    for m in spec.measures:
        if m.source == "confirmed" and m.proposed is not None and (m.name, m.value, m.proposed) not in reported:
            label, unit = _label_and_unit(m.name)
            notes.append(
                f"{label}: calcolato su {_number(m.value)}{unit}, il valore confermato da te. "
                f"Il nuovo valore {_number(m.proposed)}{unit} è nella scheda qui sotto: confermalo lì per usarlo."
            )
    return notes


class _Measure(Protocol):
    """A stored measure, or one the card shows (`MeasureState`: `value` None when missing)."""

    @property
    def name(self) -> str: ...
    @property
    def value(self) -> float | None: ...
    @property
    def source(self) -> StoredMeasureSource | None: ...
    @property
    def proposed(self) -> float | None: ...


def measure_needs_answer(m: _Measure, conflicts: Mapping[str, Sequence[float]]) -> bool:
    """Whether the card asks the client about this measure: it is missing, in
    conflict, has a proposal to answer, or comes from a photo or the model's
    estimate. What the client said, the room brief and the code's calculation
    are accepted as they are (decision U3, 27 Nov): the card shows them as a summary."""
    return (
        m.value is None
        or m.name in conflicts
        or m.proposed is not None
        or m.source in _SOURCES_TO_CONFIRM
    )


def has_unconfirmed_measures(spec: RoomInterventionSpec) -> bool:
    """The spec still asks the client something about its measures (`measure_needs_answer`)."""
    return bool(spec.missing_measures) or any(measure_needs_answer(m, spec.conflicts) for m in spec.measures)


def proposal_checks(spec: RoomInterventionSpec) -> list[str]:
    """The team's checks for the proposals the client has not answered yet: a draft
    recomputed without the model keeps them (the analysis that made them is gone)."""
    return [_proposal_note(m.name, m.value, m.proposed) for m in spec.measures if m.proposed is not None]


def capped_checks(checks: Iterable[StoredAdminCheck]) -> list[StoredAdminCheck]:
    """The checks once each (by message; each already cut by its model), within the
    spec's bounds: a spec written past them would not read again, and a spec that
    does not read is never overwritten."""
    kept: dict[str, StoredAdminCheck] = {}
    for check in checks:
        kept.setdefault(check.message, check)
    return list(kept.values())[:ADMIN_CHECKS_MAX]


def team_checks(spec: RoomInterventionSpec) -> list[str]:
    """Every team's check a draft recomputed from the spec carries (no analysis then):
    the open proposals, the measures still in conflict, the checks the analysis left."""
    conflicts = [
        conflict_check(name, [to_decimal(value) for value in values]) for name, values in spec.conflicts.items()
    ]
    return [*proposal_checks(spec), *conflicts, *(check.message for check in spec.admin_checks)]


def _confirmed_windows(spec: RoomInterventionSpec | None) -> list[StoredWindow]:
    return confirmed_group(spec.windows) if spec is not None else []


def apply_confirmations(
    fresh: RoomInterventionSpec, stored: RoomInterventionSpec | None
) -> tuple[RoomInterventionSpec, list[str]]:
    """The spec of a new analysis (`fresh`) with what the client confirmed in the
    stored one, and the team's checks for the measures the two disagree on (the
    element choices are checked against the analysis: `choice_checks`).

    The client's requests are merged too (`merge_requests`). Everything else (packages,
    extra items, unconfirmed values) comes from `fresh`."""
    if stored is None:
        return fresh, []
    notes: list[str] = []
    confirmed = _confirmed_measures(stored)
    by_name = {m.name: m for m in fresh.measures}
    measures = [_merged_measure(m, confirmed[m.name], notes) if m.name in confirmed else m for m in fresh.measures]
    measures += [m for name, m in confirmed.items() if name not in by_name]
    # Several new values for a confirmed measure: the spec keeps the check (its conflict is settled).
    conflict_checks = [
        StoredAdminCheck(message=_conflict_note(name, confirmed[name].value, values), measure=name)
        for name, values in fresh.conflicts.items()
        if name in confirmed
    ]
    notes += [check.message for check in conflict_checks]

    chosen = _confirmed_choices(stored)
    choices = [*chosen.values(), *(c for c in fresh.element_choices if c.element not in chosen)]
    packaged = _package_choices(stored)
    merged = fresh.model_copy(update={
        "measures": measures, "element_choices": choices,
        "package_choices": [
            *packaged.values(), *(c for key, c in _package_choices(fresh).items() if key not in packaged),
        ],
        "windows": _confirmed_windows(stored) or fresh.windows,
        "admin_checks": capped_checks([*fresh.admin_checks, *conflict_checks]),
        "client_requests": merge_requests(stored.client_requests, fresh.client_requests),
    })
    return _settled(merged), notes


def choice_checks(analysis: InsightAnalysis, stored: RoomInterventionSpec | None) -> list[str]:
    """The team's checks for the confirmed element choices the model's analysis
    contradicts. Read from the analysis: the spec never stores a "replace"."""
    return [check.message for check in choice_check_items(analysis, stored)]


def choice_check_items(analysis: InsightAnalysis, stored: RoomInterventionSpec | None) -> list[StoredAdminCheck]:
    """`choice_checks` as the spec keeps them: confirming the element again answers each."""
    if stored is None:
        return []
    model = requested_actions(analysis)
    return [
        StoredAdminCheck(
            message=(
                f"{element}: il cliente ha confermato \"{ACTION_LABELS[kept.action]}\", la nuova analisi "
                f"indica \"{ACTION_LABELS[model[element]]}\". Usata la scelta confermata"
            ),
            element=element,
        )
        for element, kept in _confirmed_choices(stored).items()
        if element in model and model[element] != kept.action
    ]


def window_check_items(analysis: InsightAnalysis, stored: RoomInterventionSpec | None) -> list[StoredAdminCheck]:
    """The team's checks for what the analysis says against the windows confirmed on the
    card; saving the rows again answers them."""
    return [
        StoredAdminCheck(message=message, measure=WINDOWS_CHECK)
        for message in card_disagreements(analysis.windows, rows)
    ] if (rows := _confirmed_windows(stored)) else []


_CARD_WINDOWS_HOLD = "Finestre: valgono quelle che hai confermato nella scheda qui sotto. Per cambiarle, correggile lì."


def windows_note(
    analysis: InsightAnalysis, spec: RoomInterventionSpec, before: RoomInterventionSpec | None
) -> list[str]:
    """The sentence for the client when the chat says other windows than the card holds.
    Told once: not while `before`, the spec stored before, already has the same check."""
    told = {check.message for check in (before.admin_checks if before else [])}
    news = any(check.message not in told for check in window_check_items(analysis, spec))
    return [_CARD_WINDOWS_HOLD] if news else []


def unassigned_note(spec: RoomInterventionSpec, package_choices: Sequence[str] = ()) -> str:
    """The team's check for what the client confirmed in a chat without rooms, when
    the project then has several rooms: no section takes it (whose was it?).
    `package_choices`: their words, from the library (`choice_texts`)."""
    measures = [f"{MEASURE_LABELS.get(m.name, m.name)} {_number(m.value)}" for m in _confirmed_measures(spec).values()]
    choices = [f"{c.element}: {ACTION_LABELS[c.action]}" for c in _confirmed_choices(spec).values()]
    windows = [window_text(row) for row in _confirmed_windows(spec)]
    found = "; ".join([*measures, *choices, *package_choices, *windows])
    return (
        f"Conferme fatte in chat prima delle stanze, non assegnate a una stanza: {found}. "
        "Il cliente le conferma di nuovo sulla stanza giusta"
    )


def confirmations_only(spec: RoomInterventionSpec | None) -> RoomInterventionSpec | None:
    """What the client confirmed in `spec`, nothing else (None: nothing confirmed).

    How the confirmations of a chat without rooms reach the unit that quotes it
    once the project has rooms: the new analysis supplies everything else."""
    if spec is None:
        return None
    measures = list(_confirmed_measures(spec).values())
    choices = list(_confirmed_choices(spec).values())
    windows = _confirmed_windows(spec)
    if not (measures or choices or windows or spec.package_choices):
        return None
    return spec.model_copy(update={
        "measures": measures, "element_choices": choices, "windows": windows, "packages": [], "extra_items": [],
        "unmapped_work_requests": [], "prezzario_lines": [], "missing_measures": [], "conflicts": {},
        "admin_checks": [], "client_requests": [],
    })


def expansion_inputs(
    analysis: InsightAnalysis, measures: Mapping[str, Decimal], stored: RoomInterventionSpec | None
) -> tuple[InsightAnalysis, dict[str, Decimal]]:
    """The analysis and the measures `expand` reads, with the client's confirmations.

    A confirmed measure replaces the resolved one, and the model's values for it
    are left out (they are no conflict: the client decided). Confirmed element
    choices come first, so they win over the model's (`expand` reads the first)."""
    if stored is None:
        return analysis, dict(measures)
    confirmed = {name: to_decimal(m.value) for name, m in _confirmed_measures(stored).items()}
    chosen = _confirmed_choices(stored)
    updated = analysis.model_copy(update={
        "measures": [m for m in analysis.measures if m.name not in confirmed],
        "element_choices": [
            *(ElementChoice(element=c.element, action=c.action) for c in chosen.values()),
            *(c for c in analysis.element_choices if c.element not in chosen),
        ],
    })
    return updated, {**measures, **confirmed}


def _confirmed_values(
    spec: RoomInterventionSpec | None,
) -> tuple[dict[str, float], dict[str, ElementAction], dict[str, str]]:
    if spec is None:
        return {}, {}, {}
    return (
        {name: m.value for name, m in _confirmed_measures(spec).items()},
        {element: c.action for element, c in _confirmed_choices(spec).items()},
        {key: c.option for key, c in _package_choices(spec).items()},
    )


def same_confirmations(a: RoomInterventionSpec | None, b: RoomInterventionSpec | None) -> bool:
    """Whether the client confirmed the same values in both (proposals and the rest aside)."""
    return _confirmed_values(a) == _confirmed_values(b) and _confirmed_windows(a) == _confirmed_windows(b)


def confirm(spec: RoomInterventionSpec, update: ConfirmationUpdate) -> RoomInterventionSpec:
    """The section's spec with what the client confirmed on the card: each measure
    becomes the client's (any proposal is answered), each element choice, package
    choice and the windows too (`card_rows`), and
    the team's checks on what was just confirmed are answered. An element they now
    choose to replace loses the limits they had set on it."""
    measures = {m.name: StoredMeasure(name=m.name, value=m.value, source="confirmed") for m in update.measures}
    choices = {
        c.element: StoredElementChoice(element=c.element, action=c.action, confirmed=True)
        for c in update.element_choices
    }
    packaged = {
        choice_key(c.assembly_id, c.choice): StoredPackageChoice(
            assembly_id=c.assembly_id, choice=c.choice, option=c.option
        )
        for c in update.package_choices
    }
    stored_names = {m.name for m in spec.measures}
    stored_elements = {c.element for c in spec.element_choices}
    # The card sends every value of the section: only a value the client changed (or
    # confirmed for the first time) answers a check, not the same one confirmed again.
    was_measure, was_choice, was_packaged = _confirmed_values(spec)
    answered_measures = {name for name, m in measures.items() if was_measure.get(name) != m.value}
    answered_choices = {element for element, c in choices.items() if was_choice.get(element) != c.action}
    replaced = {element for element in answered_choices if choices[element].action == "replace"}
    answered_packages = {key for key, c in packaged.items() if was_packaged.get(key) != c.option}
    stored_packages = _package_choices(spec)
    windows = spec.windows
    if update.windows is not None:
        windows = card_rows(update.windows, spec.windows)
        if windows != _confirmed_windows(spec):
            answered_measures.add(WINDOWS_CHECK)
    return _settled(spec.model_copy(update={
        "windows": windows,
        "client_requests": without_lifted_limits(spec.client_requests, replaced),
        "admin_checks": [
            c for c in spec.admin_checks
            if c.measure not in answered_measures and c.element not in answered_choices | answered_packages
        ],
        "package_choices": [
            *(packaged.get(key, c) for key, c in stored_packages.items()),
            *(c for key, c in packaged.items() if key not in stored_packages),
        ],
        "measures": [
            *(measures.get(m.name, m) for m in spec.measures),
            *(m for name, m in measures.items() if name not in stored_names),
        ],
        "element_choices": [
            *(choices.get(c.element, c) for c in spec.element_choices),
            *(c for element, c in choices.items() if element not in stored_elements),
        ],
    }))


def analysis_from_spec(spec: RoomInterventionSpec, summary: str) -> InsightAnalysis:
    """The analysis `expand` reads, rebuilt from a stored spec (no model call). Its
    measures are not in it: `expand` takes them from `spec_measures`."""
    # Validated from data: the response-schema models declare their defaults positionally.
    analysis = InsightAnalysis.model_validate({
        "summary": summary,
        "packages": [
            {
                "assembly_id": p.assembly_id, "conditions": list(p.conditions),
                "condition_sources": [{"condition": c, "source": "photo"} for c in p.from_photo],
            }
            for p in spec.packages
        ],
        "element_choices": [{"element": c.element, "action": c.action} for c in spec.element_choices],
        "unmapped_work_requests": list(spec.unmapped_work_requests),
    })
    return analysis.model_copy(update={"suggestions": [
        (KeptItem if item.kept else SKUItemSuggestion).model_validate(
            {"sku": item.sku, "qty": item.qty, "ai_reasoning": STORED_EXTRA_REASONING}
        )
        for item in spec.extra_items
    ]})


def spec_measures(spec: RoomInterventionSpec) -> dict[str, Decimal]:
    """The measures `expand` computes the section's lines from (a proposal is never used)."""
    return {m.name: to_decimal(m.value) for m in spec.measures}
