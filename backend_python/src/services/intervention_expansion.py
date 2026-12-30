"""Intervention spec → quote lines, computed by code (Phase 140, step 1).

The InsightEngine compiles a spec (packages, conditions, measures with their
source); this module expands it with the library formulas
(`renovation_assemblies.json`) into price-book lines, work quoted by hand,
warnings for the admin and the measures still missing. Pure: no I/O, no model.

Quantities are Decimal, rounded once to two decimals (ROUND_HALF_UP). They are
quantities, not amounts: prices stay with `src/core/money.py` downstream.
"""
from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import ROUND_HALF_UP, Context, Decimal, DivisionByZero, InvalidOperation, Overflow
from textwrap import shorten
from typing import Final, Literal

from src.core.logger import get_logger
from src.core.money import round_half_up, sum_quantities, to_decimal
from src.schemas.assembly_library import (
    CODE_CONDITIONS,
    COMPUTED_MEASURES,
    MEASURE_LABELS,
    WINDOW_AREAS,
    Assembly,
    AssemblyElement,
    AssemblyLibrary,
    AssemblySku,
    ElementAction,
    formula_variables,
    validate_formula,
)
from src.schemas.intervention_spec import (
    PREZZARIO_SKU_PREFIX,
    PrezzarioLine,
    PrezzarioUnit,
    RoomInterventionSpec,
    StoredElementChoice,
    StoredExtraItem,
    StoredMeasure,
    StoredMeasureSource,
    StoredPackage,
    untagged_work,
    work_key,
)
from src.schemas.quote import ManualWorkOriginType
from src.schemas.room import RoomBrief
from src.schemas.windows import StoredWindow
from src.services.assembly_library import referenced_skus
from src.services.insight_engine import (
    ConditionSource,
    InsightAnalysis,
    PackageChoice,
    SKUItemSuggestion,
    SpecMeasure,
    WindowSaid,
)
from src.services.price_book_update import load_update, successors
from src.services.room_geometry import (
    DEFAULT_HEIGHT_M,
    derive_measures,
    fallback_measures,
    height_assumed,
    square_perimeter,
    wall_area,
)
from src.services.room_sku_domain import assembly_allowed, sku_allowed, sku_domain
from src.services.window_measures import (
    MATERIALS,
    code_conditions,
    groups_note,
    price_notes,
    resolve_windows,
    window_measures,
    window_notes,
)
from src.vision.measure_room import RoomMeasurements

logger = get_logger(__name__)

# Bounds of a line quantity (moved here from quote_tools: they bound every line).
MIN_QTY = Decimal("0.01")
MAX_QTY = Decimal(10_000)
_QTY_PLACES = 2
# Formula arithmetic (divisions included); the only rounding is the final one.
_FORMULA = Context(prec=28, rounding=ROUND_HALF_UP, traps=[InvalidOperation, DivisionByZero, Overflow])

# What to ask the client when a formula needs a measure nobody gave.
MEASURE_QUESTIONS: Mapping[str, str] = {
    "mq": "Quanti metri quadri misura il pavimento della stanza, anche indicativamente?",
    "mq_pareti": "Quanti metri quadri di pareti vanno trattati, anche indicativamente?",
    "mq_parete": "Quanto è grande la parete da abbattere (larghezza per altezza, anche indicativa)?",
    "ml_parete": "Quanti metri è lunga la parete interessata?",
    "ml_perimetro": "Quanti metri misura il perimetro della stanza?",
    "ml_pensili": "Quanti metri lineari di pensili ha la cucina?",
    "n_porte": "Quante porte interne vanno sostituite?",
    "n_radiatori": "Quanti radiatori servono?",
    "h_rivestimento": "A che altezza arrivano le piastrelle a parete, in metri?",
}

# "prezzario": a work the price book lacks, priced from the regional prezzario (prezzario_fallback).
LineOrigin = Literal["package", "extra", "rule", "prezzario"]
ManualOrigin = ManualWorkOriginType  # stored as is in QuoteRequest.manual_work
WarningKind = Literal[
    "element_kept_but_demolished",
    "reuse_not_possible",
    "choice_defaulted",
    "admin_check",
    "price_book_mismatch",
    "qty_out_of_bounds",
    "unknown_condition",
    "unknown_package",
    # The draft against the client's requests (`client_requests`): their messages quote the client.
    "constraint_violated",
    "constraint_applied",
    "request_unplaced",
    # A line the team took out, given again by a newer analysis (`quote_build.without_removed`).
    "taken_out_again",
    # The building's floor and lift (`services/site_details.py`).
    "site_check",
]
TAKEN_OUT_AGAIN_KIND: Final = "taken_out_again"


class MissingMeasure(Exception):
    """A formula needs a measure the spec and the room brief do not have."""

    def __init__(self, variable: str) -> None:
        super().__init__(f"Misura mancante: {variable}")
        self.variable = variable


@dataclass(frozen=True)
class ExpandedLine:
    sku: str
    qty: Decimal
    reasoning: str
    origin: LineOrigin
    assembly_id: str | None = None
    # Short name of the work (library note or rule), used when the line has to be quoted by hand.
    note: str = ""
    # Measures the line's formula used, sorted (none for extra lines: the model gave the qty).
    measures: tuple[str, ...] = ()
    # A prezzario line carries its own price (the price book does not have it).
    unit_price: Decimal | None = None
    unit: PrezzarioUnit | None = None
    description: str | None = None
    price_source: str | None = None
    # Share the upper bound of the price range rises by (a `RangeCondition` of the package).
    range_high_extra: Decimal = Decimal(0)


@dataclass(frozen=True)
class ManualWork:
    """Work with no price-book line: the technician quotes it by hand."""
    work: str
    origin: ManualOrigin
    # The price-book code the work stands for (a code the library quotes by hand).
    sku: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ExpansionWarning:
    kind: WarningKind
    message: str
    skus: tuple[str, ...] = ()


def _and_list(texts: Sequence[str]) -> str:
    return ", ".join(texts[:-1]) + " e " + texts[-1] if len(texts) > 1 else "".join(texts)


def _values_text(values: Sequence[Decimal]) -> str:
    return _and_list([f"{value.normalize():f}" for value in values])


def conflict_check(name: str, values: Sequence[Decimal]) -> str:
    """The team's check for a measure the model gave several values for (not used)."""
    return f"Valori diversi per {name} ({_values_text(values)}): forse stanze diverse, misura non usata"


def repeated_packages(analysis: InsightAnalysis, library: AssemblyLibrary) -> dict[str, str]:
    """The team's check for each known package the model chose more than once, by id:
    computed once (a stored spec keeps it once, so only the analysis tells)."""
    times = Counter(choice.assembly_id for choice in analysis.packages)
    return {
        assembly.id: f"{assembly.name} scelto più volte: calcolato una volta sola, verificare se le stanze sono più di una"
        for assembly in library.assemblies
        if times[assembly.id] > 1
    }


@dataclass(frozen=True)
class Expansion:
    lines: list[ExpandedLine] = field(default_factory=list)
    manual_work: list[ManualWork] = field(default_factory=list)
    warnings: list[ExpansionWarning] = field(default_factory=list)
    missing_measures: list[str] = field(default_factory=list)
    # Measure → the different values the model gave (several rooms in one unit?).
    conflicts: dict[str, tuple[Decimal, ...]] = field(default_factory=dict)
    # The windows the window package was computed from (empty: no such package).
    windows: list[StoredWindow] = field(default_factory=list)

    @property
    def questions(self) -> list[str]:
        """One question per missing measure, in the order they were found missing. A
        measure with several values asks which room each one belongs to."""
        return [self._question(m) for m in self.missing_measures if m in MEASURE_QUESTIONS]

    @property
    def conflict_questions(self) -> list[str]:
        """The questions the confirmation card cannot answer: a measure with several
        values asks which room each belongs to (the card only offers the values)."""
        return [self._question(m) for m in self.missing_measures if m in MEASURE_QUESTIONS and m in self.conflicts]

    def _question(self, measure: str) -> str:
        if measure not in self.conflicts:
            return MEASURE_QUESTIONS[measure]
        return (
            f"Ho più valori per {MEASURE_LABELS[measure]} ({_values_text(self.conflicts[measure])}): "
            "a quale stanza si riferisce ciascuno? Così quoto ogni stanza con le sue misure."
        )


# ── Formulas ──────────────────────────────────────────────────────────────────


def _evaluate(node: ast.AST, measures: Mapping[str, Decimal]) -> Decimal:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value, bool):
        return to_decimal(node.value)
    if isinstance(node, ast.Name):
        if node.id not in measures:
            raise MissingMeasure(node.id)
        return measures[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return _FORMULA.minus(_evaluate(node.operand, measures))
    if isinstance(node, ast.BinOp):
        left, right = _evaluate(node.left, measures), _evaluate(node.right, measures)
        if isinstance(node.op, ast.Add):
            return _FORMULA.add(left, right)
        if isinstance(node.op, ast.Sub):
            return _FORMULA.subtract(left, right)
        if isinstance(node.op, ast.Mult):
            return _FORMULA.multiply(left, right)
        if isinstance(node.op, ast.Div):
            return _FORMULA.divide(left, right)
    # validate_formula admits nothing else.
    raise ValueError(f"Unsupported formula node: {type(node).__name__}")


def evaluate_formula(formula: str, measures: Mapping[str, Decimal]) -> Decimal:
    """The exact value of a library formula; MissingMeasure if a measure is absent."""
    tree = ast.parse(validate_formula(formula), mode="eval")
    return _evaluate(tree.body, measures)


def _measure_values(analysis: InsightAnalysis) -> dict[str, list[SpecMeasure]]:
    """The model's positive measures by name (0 or less is no measure: the model's "unknown")."""
    by_name: dict[str, list[SpecMeasure]] = {}
    for measure in analysis.measures:
        if measure.value > 0:
            by_name.setdefault(measure.name, []).append(measure)
    return by_name


def conflicting_measures(analysis: InsightAnalysis) -> dict[str, tuple[Decimal, ...]]:
    """Measures the model gave with different values, each with its values in order.

    One unit has one value per measure: two values are two rooms folded into one
    unit (a chat with no room), and neither is that unit's measure."""
    conflicts: dict[str, tuple[Decimal, ...]] = {}
    for name, measures in _measure_values(analysis).items():
        values = tuple(dict.fromkeys(to_decimal(m.value) for m in measures))
        if len(values) > 1:
            conflicts[name] = values
    return conflicts


def _spec_measures(analysis: InsightAnalysis) -> dict[str, SpecMeasure]:
    """The model's measures by name, the first of each name. A measure given with
    different values is left out: the room brief or the client decides it."""
    conflicts = conflicting_measures(analysis)
    return {name: measures[0] for name, measures in _measure_values(analysis).items() if name not in conflicts}


# Order of trust of a measure's source: the client (declared, on the brief), then what the
# code calculated from the room's dimensions, then the photo, then an estimate. "confirmed"
# is the card's: `expansion_inputs` applies it over whatever is resolved here.
_SOURCE_RANK: dict[StoredMeasureSource, int] = {
    "confirmed": 0, "declared": 1, "brief": 2, "calculated": 3, "photo": 4, "estimated": 5,
}


def _positive(value: float | None) -> Decimal | None:
    return to_decimal(value) if value is not None and value > 0 else None


def _from_photo(photo: RoomMeasurements | None) -> dict[str, Decimal]:
    """What the room's photo measured (P0.3): floor, walls and perimeter, when read. The walls
    are gross, from the perimeter: the photo's own area has doors and windows taken out."""
    if photo is None:
        return {}
    read = (
        ("mq", photo.estimated_floor_mq),
        ("mq_pareti", photo.estimated_walls_mq),
        ("ml_perimetro", photo.estimated_perimeter_ml),
    )
    found = {name: value for name, measured in read if (value := _positive(measured)) is not None}
    if "ml_perimetro" in found:
        found["mq_pareti"] = wall_area(found["ml_perimetro"], _photo_height(photo))
    return found


def _photo_height(photo: RoomMeasurements | None) -> Decimal | None:
    """The photo's ceiling height, when it is a usable one (else None). The vision
    model's default (2.70 m, when it cannot see the ceiling) is not a measure."""
    height = _positive(photo.estimated_height_m) if photo is not None else None
    return None if height_assumed(height) or height == DEFAULT_HEIGHT_M else height


def _wall_height(brief: RoomBrief, photo_height: Decimal | None) -> Decimal | None:
    """The height the walls are calculated with: the client's, else the photo's (None: the default)."""
    given = _positive(brief.height_m)
    return given if not height_assumed(given) else photo_height


def _resolved(
    analysis: InsightAnalysis, brief: RoomBrief | None, photo: RoomMeasurements | None = None
) -> dict[str, tuple[Decimal, StoredMeasureSource]]:
    """Each measure of the room with its value and source, the most trusted one of each name.
    The photo's own measures are offered before the model's: at the same rank the code's
    value wins over the one the model copied from the measures block."""
    chosen: dict[str, tuple[Decimal, StoredMeasureSource]] = {}

    def offer(name: str, value: Decimal, source: StoredMeasureSource) -> None:
        if name not in chosen or _SOURCE_RANK[source] < _SOURCE_RANK[chosen[name][1]]:
            chosen[name] = (value, source)

    # A measure given with two values (two rooms?) is decided by the brief or the client, never the photo.
    conflicts = conflicting_measures(analysis)
    for name, value in _from_photo(photo).items():
        if name not in conflicts:
            offer(name, value, "photo")
    for name, measure in _spec_measures(analysis).items():
        offer(name, to_decimal(measure.value), measure.source)
    for name, (value, source) in _from_brief(brief, _photo_height(photo)).items():
        offer(name, value, source)
    # The model's guess of the walls gives way to the code's, when the floor area is known.
    if "mq" in chosen and "mq_pareti" in chosen and chosen["mq_pareti"][1] == "estimated":
        chosen["mq_pareti"] = (wall_area(square_perimeter(chosen["mq"][0])), "estimated")
    return chosen


def _from_brief(
    brief: RoomBrief | None, photo_height: Decimal | None = None
) -> dict[str, tuple[Decimal, StoredMeasureSource]]:
    """What the room brief gives: its floor and walls, and what the code calculates from its
    dimensions (with the photo's height when the client gave none)."""
    found: dict[str, tuple[Decimal, StoredMeasureSource]] = {}
    if brief is None:
        return found
    for name, floor_or_walls in (("mq", brief.floor_mq), ("mq_pareti", brief.walls_mq)):
        if (value := _positive(floor_or_walls)) is not None:
            found[name] = (value, "brief")
    derived = derive_measures(_positive(brief.length_m), _positive(brief.width_m), _wall_height(brief, photo_height))
    for name, value in derived.items():
        found.setdefault(name, (value, "calculated"))
    return found


def brief_measures(brief: RoomBrief | None) -> set[str]:
    """Names of the measures the room brief gives, directly or by its dimensions."""
    return set(_from_brief(brief))


# The measures a room's first quote cannot do without: floor and walls (what most packages use).
MAIN_MEASURES: tuple[str, ...] = ("mq", "mq_pareti")


def main_measures_covered(missing: Collection[str], given: Collection[str]) -> bool:
    """True when the client has already given measures and none of the `missing` ones is
    still open: a photo estimate adds nothing the room needs."""
    return bool(given) and all(name in given for name in missing)


def resolve_measures(
    analysis: InsightAnalysis, brief: RoomBrief | None, photo: RoomMeasurements | None = None
) -> dict[str, Decimal]:
    """The measures of the room, by order of source: what the client gave (the spec's
    declared ones, the brief's floor and walls), then what the code calculates from the
    brief's dimensions (`derive_measures`), then the photo (`photo`: the room's net
    measurements, else the model's reading) and the estimates."""
    return {name: value for name, (value, _) in _resolved(analysis, brief, photo).items()}


def measure_sources(
    analysis: InsightAnalysis, brief: RoomBrief | None, photo: RoomMeasurements | None = None
) -> dict[str, StoredMeasureSource]:
    """Where each measure `resolve_measures` gives comes from."""
    return {name: source for name, (_, source) in _resolved(analysis, brief, photo).items()}


def calculated_notes(
    analysis: InsightAnalysis,
    brief: RoomBrief | None,
    stored: RoomInterventionSpec | None = None,
    *,
    photo: RoomMeasurements | None = None,
) -> list[str]:
    """Checks for the team when the walls were calculated from the room's dimensions:
    they are gross (doors and windows not subtracted) and the height may be assumed or
    read from the photo. None once the client confirmed the walls on the card (`stored`):
    those are used instead."""
    resolved = _resolved(analysis, brief, photo)
    confirmed_walls = stored is not None and any(
        m.name == "mq_pareti" and m.source == "confirmed" for m in stored.measures
    )
    if brief is None or confirmed_walls or resolved.get("mq_pareti", (None, None))[1] != "calculated":
        return []
    notes = ["Pareti lorde, calcolate dalle dimensioni della stanza: porte e finestre non sono sottratte"]
    if height_assumed(_positive(brief.height_m)):
        from_photo = _photo_height(photo)
        height = f"{from_photo or DEFAULT_HEIGHT_M:.2f}".replace(".", ",")
        how = "stimata dalla foto" if from_photo is not None else "assunta"
        notes.append(f"Altezza della stanza non indicata dal cliente: {how} {height} m per le pareti")
    return notes


# ── Expansion ─────────────────────────────────────────────────────────────────


@dataclass
class _Draft:
    """Mutable state of one expansion; frozen into an Expansion at the end."""
    lines: list[ExpandedLine] = field(default_factory=list)
    manual_work: list[ManualWork] = field(default_factory=list)
    warnings: list[ExpansionWarning] = field(default_factory=list)
    missing_measures: list[str] = field(default_factory=list)
    windows: list[StoredWindow] = field(default_factory=list)
    # Measures given with two values: no other measure can stand for them.
    open_values: frozenset[str] = frozenset()

    def add_manual(self, work: str, origin: ManualOrigin, sku: str | None = None) -> None:
        if all(m.work != work for m in self.manual_work):
            self.manual_work.append(ManualWork(work, origin, sku))

    def missing(self, variable: str) -> None:
        if variable not in self.missing_measures:
            self.missing_measures.append(variable)

    def freeze(self) -> Expansion:
        return Expansion(
            list(self.lines), list(self.manual_work), list(self.warnings), list(self.missing_measures),
            windows=list(self.windows),
        )


def _formula_measures(formula: str) -> tuple[str, ...]:
    return tuple(sorted(formula_variables(formula)))


def _measures_text(formula: str, measures: Mapping[str, Decimal]) -> str:
    used = sorted(name for name in measures if name in formula_variables(formula))
    values = ", ".join(f"{name}={measures[name].normalize():f}" for name in used)
    return f"{formula} con {values}" if values else formula


def _line_quantity(
    formula: str, measures: Mapping[str, Decimal], sku: str, draft: _Draft
) -> Decimal | None:
    """The rounded quantity of a line, or None when it cannot or should not be quoted."""
    try:
        value = evaluate_formula(formula, measures)
    except MissingMeasure as exc:
        # A perimeter is missing without the floor area it is estimated from: ask for that.
        estimated = exc.variable == "ml_perimetro" and exc.variable not in draft.open_values
        draft.missing("mq" if estimated and "mq" not in measures else exc.variable)
        return None
    except ArithmeticError:
        # A library formula the validator admits but the measures break (e.g. a zero divisor).
        logger.exception("[Expansion] Formula not computable.", extra={"sku": sku, "formula": formula})
        draft.warnings.append(ExpansionWarning(
            "admin_check", f"{sku}: la formula {formula} non è calcolabile con queste misure, voce non inserita", (sku,),
        ))
        return None
    if value > MAX_QTY:  # checked before rounding: a huge value cannot be quantized
        logger.warning("[Expansion] Quantity out of bounds.", extra={"sku": sku, "qty": f"{value:.2E}"})
        draft.warnings.append(ExpansionWarning(
            "qty_out_of_bounds", f"{sku}: quantità {value:.2f} fuori dai limiti, voce non inserita", (sku,),
        ))
        return None
    qty = round_half_up(value, _QTY_PLACES)
    if qty < MIN_QTY:
        return None  # a result below one cent: nothing to quote
    return qty


def chosen_items(assembly: Assembly, chosen: set[str]) -> list[tuple[AssemblySku, bool]]:
    """The package lines the chosen conditions select, each with whether it is a
    default alternative (no condition of its phase was chosen)."""
    items: list[tuple[AssemblySku, bool]] = []
    for phase in assembly.phases:
        if phase.conditional and phase.conditional not in chosen:
            continue
        alternatives = [item for item in phase.skus if item.conditional]
        any_chosen = any(item.conditional in chosen for item in alternatives)
        for item in phase.skus:
            if chosen.intersection(item.unless):
                continue
            if item.conditional is None or item.conditional in chosen:
                items.append((item, False))
            elif not any_chosen and item.default_choice:
                items.append((item, True))
    return items


def _expand_package(
    assembly: Assembly, conditions: set[str], measures: Mapping[str, Decimal], draft: _Draft
) -> None:
    unknown = sorted(conditions - assembly.condition_names())
    if unknown:
        draft.warnings.append(ExpansionWarning(
            "unknown_condition", f"{assembly.name}: condizioni ignorate {', '.join(unknown)}",
        ))
    extra_range: dict[str, Decimal] = {}
    for condition in assembly.range_conditions:
        if condition.conditional in conditions:
            draft.warnings.append(ExpansionWarning("admin_check", condition.warning))
            extra_range |= dict.fromkeys(condition.skus, condition.high_share)
    for item, defaulted in chosen_items(assembly, conditions):
        qty = _line_quantity(item.qty_formula, measures, item.sku, draft)
        if qty is None:
            continue
        if defaulted:
            standard = f"{assembly.name}: scelta non indicata dal cliente, previsto {item.sku} ({item.note})"
            message = item.default_warning or standard
            draft.warnings.append(ExpansionWarning("choice_defaulted", message, (item.sku,)))
        draft.lines.append(ExpandedLine(
            sku=item.sku,
            qty=qty,
            reasoning=f"{assembly.name}: {item.note} ({_measures_text(item.qty_formula, measures)})",
            origin="package",
            assembly_id=assembly.id,
            note=item.note,
            measures=_formula_measures(item.qty_formula),
            range_high_extra=extra_range.get(item.sku, Decimal(0)),
        ))
    for manual in assembly.manual_items:
        wanted = manual.conditional is None or manual.conditional in conditions
        if wanted and not conditions.intersection(manual.unless):
            draft.add_manual(manual.work, "package")


def merged_conditions(packages: Sequence[PackageChoice] | Sequence[StoredPackage]) -> dict[str, set[str]]:
    """Package id → conditions, a package chosen twice counted once."""
    merged: dict[str, set[str]] = {}
    for choice in packages:
        merged.setdefault(choice.assembly_id, set()).update(choice.conditions)
    return merged


def merged_photo(packages: Sequence[PackageChoice] | Sequence[StoredPackage]) -> dict[str, set[str]]:
    """Package id → the conditions read from the photo, not said by the client."""
    merged: dict[str, set[str]] = {}
    for package in packages:
        found = package.from_photo if isinstance(package, StoredPackage) else [
            s.condition for s in package.condition_sources if s.source == "photo"
        ]
        merged.setdefault(package.assembly_id, set()).update(found)
    return merged


def photo_sources(conditions: Sequence[str]) -> list[ConditionSource]:
    """Stored `from_photo` conditions as an analysis says them."""
    return [ConditionSource.model_validate({"condition": c, "source": "photo"}) for c in conditions]


def _photo_notes(assembly: Assembly, seen: set[str]) -> list[str]:
    return [
        f"{choice.label}: «{option.label}» ricavato dalla foto, non detto dal cliente"
        for choice in assembly.choices for option in choice.options if option.conditional in seen
    ]


# ── Windows: rows, computed measures, the team's notes ──


def _window_skus(assembly: Assembly) -> list[str]:
    """The lines of a package priced by the windows' square metres."""
    return [
        item.sku for phase in assembly.phases for item in phase.skus
        if formula_variables(item.qty_formula) & WINDOW_AREAS
    ]


def _uses_windows(assembly: Assembly) -> bool:
    """A package with a formula on the windows' computed measures."""
    return any(
        formula_variables(item.qty_formula) & COMPUTED_MEASURES for phase in assembly.phases for item in phase.skus
    )


def prices_windows(analysis: InsightAnalysis, library: AssemblyLibrary, quoted_skus: Collection[str] = ()) -> bool:
    """Whether the unit has the window package, chosen now or already in its quote."""
    chosen = {choice.assembly_id for choice in analysis.packages}
    for package in (a for a in library.assemblies if _window_skus(a)):
        elsewhere = {i.sku for a in library.assemblies if a.id != package.id for ph in a.phases for i in ph.skus}
        # The frame tells of windows the team prices by hand: no other package gives it.
        own = {item.sku for phase in package.phases for item in phase.skus} - elsewhere
        if package.id in chosen or own & set(quoted_skus):
            return True
    return False


def as_window_package(analysis: InsightAnalysis, library: AssemblyLibrary) -> InsightAnalysis:
    """A window line the model asks on its own is the window package: the code computes its
    square metres, the model's quantity never becomes a price. A line of the quote stays.
    A kind asked as a line and not described stands for one window of it (a French window)."""
    package = next((a for a in library.assemblies if _window_skus(a)), None)
    if package is None:
        return analysis
    priced = {
        item.sku: "porta_finestra" if "mq_porte_finestre_battente" in formula_variables(item.qty_formula)
        else "finestra"
        for phase in package.phases for item in phase.skus if item.sku in _window_skus(package)
    }
    others = [s for s in analysis.suggestions if isinstance(s, KeptItem) or s.sku not in priced]
    if len(others) == len(analysis.suggestions):
        return analysis
    asked = dict.fromkeys(priced[s.sku] for s in analysis.suggestions if s not in others)
    described = {window.kind for window in analysis.windows}
    windows = [*analysis.windows, *(WindowSaid.model_validate({"kind": k}) for k in asked if k not in described)]
    packages = list(analysis.packages)
    if all(choice.assembly_id != package.id for choice in packages):
        packages.append(PackageChoice(assembly_id=package.id, conditions=[], reasoning=""))
    return analysis.model_copy(update={"suggestions": others, "packages": packages, "windows": windows})


def _expand_windows(
    assembly: Assembly, conditions: set[str], measures: Mapping[str, Decimal], rows: Sequence[StoredWindow],
    draft: _Draft,
) -> None:
    """The window package: its measures and the conditions of the code come from the rows."""
    computed = {name: value for name, (value, _) in window_measures(rows).items()}
    _expand_package(assembly, conditions | code_conditions(conditions, rows), {**measures, **computed}, draft)
    draft.windows = list(rows)
    draft.warnings.extend(ExpansionWarning("admin_check", note) for note in window_notes(rows))
    draft.warnings.extend(ExpansionWarning("admin_check", note) for note in price_notes(conditions, rows))
    casement = computed["mq_finestre_battente"] + computed["mq_porte_finestre_battente"]
    if not casement and not conditions & MATERIALS.keys():
        # No priced line to carry the warning of the default material.
        draft.warnings.append(ExpansionWarning(
            "choice_defaulted", "Materiale degli infissi non indicato: previsto PVC", tuple(_window_skus(assembly)),
        ))


# ── Elements: replace (default), reuse, keep in place ─────────────────────────


@dataclass(frozen=True)
class _ElementDecision:
    assembly_id: str
    element: AssemblyElement
    action: ElementAction

    def dropped_skus(self) -> set[str]:
        if self.action == "keep":
            return {*self.element.remove_skus, *self.element.supply_skus, *self.element.reuse_skus}
        if self.action == "reuse":
            return set(self.element.supply_skus)
        return set(self.element.reuse_skus)

    def dropped_manual(self) -> set[str]:
        return set(self.element.supply_manual) if self.action != "replace" else set()


def _dropped_lines(decisions: Sequence[_ElementDecision]) -> set[tuple[str, str]]:
    """(package id, SKU) of the lines the element choices remove."""
    return {(d.assembly_id, sku) for d in decisions for sku in d.dropped_skus()}


def requested_actions(analysis: InsightAnalysis) -> dict[str, ElementAction]:
    """Element → action; the first choice of an element wins."""
    actions: dict[str, ElementAction] = {}
    for choice in analysis.element_choices:
        actions.setdefault(choice.element, choice.action)
    return actions


ACTION_LABELS: Mapping[ElementAction, str] = {"replace": "sostituisci", "reuse": "riutilizza", "keep": "lascia in posa"}


def _flag_shared_choices(assemblies: Sequence[Assembly], actions: Mapping[str, ElementAction], draft: _Draft) -> None:
    """A keep or reuse names an element, not a room: with several chosen packages that
    have it (a bathroom and a kitchen in one unit) it applies to all of them."""
    for element, action in actions.items():
        if action == "replace":
            continue
        owners = [a for a in assemblies if any(e.element == element for e in a.elements)]
        if len(owners) > 1:
            label = next(e.label for e in owners[0].elements if e.element == element)
            draft.warnings.append(ExpansionWarning(
                "admin_check",
                f"\"{ACTION_LABELS[action]}\" su {label} applicato a {', '.join(a.name for a in owners)}: "
                "verificare a quale stanza si riferisce",
            ))


def _decide_elements(
    assemblies: Sequence[Assembly], actions: Mapping[str, ElementAction], draft: _Draft
) -> list[_ElementDecision]:
    """The action applied to each element of the chosen packages.

    A reuse without rebuild work is a keep. A keep with a demolition around the
    element (`keep_conflicts_with` still among the lines once every choice is
    applied) cannot stay in place: it is reused (taken off and put back).
    Only package lines count here: extra lines are added after the choices."""
    decisions: list[_ElementDecision] = []
    for assembly in assemblies:
        for element in assembly.elements:
            action = actions.get(element.element, "replace")
            if action == "reuse" and element.reuse_work is None:
                draft.warnings.append(ExpansionWarning(
                    "reuse_not_possible",
                    f"{assembly.name}: {element.label} non si può riutilizzare, lasciato in posa",
                ))
                action = "keep"
            decisions.append(_ElementDecision(assembly.id, element, action))

    dropped = _dropped_lines(decisions)
    remaining = {line.sku for line in draft.lines if (line.assembly_id, line.sku) not in dropped}
    final: list[_ElementDecision] = []
    for decision in decisions:
        conflicts = sorted(set(decision.element.keep_conflicts_with) & remaining)
        if decision.action == "keep" and conflicts and decision.element.reuse_work is not None:
            draft.warnings.append(ExpansionWarning(
                "element_kept_but_demolished",
                f"Il cliente vuole tenere {decision.element.label}, ma si demoliscono {', '.join(conflicts)}: "
                "previsto smontaggio e rimontaggio, da verificare",
                tuple(conflicts),
            ))
            decision = _ElementDecision(decision.assembly_id, decision.element, "reuse")
        final.append(decision)
    return final


def _fit_by_hand(decisions: Sequence[_ElementDecision], dropped: set[tuple[str, str]], draft: _Draft) -> None:
    """A fitting line several elements share leaves when one of them is not replaced:
    the others are still to fit, by hand."""
    for line in draft.lines:
        if (line.assembly_id, line.sku) not in dropped:
            continue
        sharing = [d for d in decisions if d.assembly_id == line.assembly_id and line.sku in d.element.supply_skus]
        replaced = [d.element.label for d in sharing if d.action == "replace"]
        if len(sharing) > 1 and replaced:
            draft.add_manual(f"Posa di {_and_list(replaced)} (da valutare)", "package")


def _apply_elements(decisions: Sequence[_ElementDecision], draft: _Draft) -> None:
    dropped = _dropped_lines(decisions)
    _fit_by_hand(decisions, dropped, draft)
    dropped_manual = {work for d in decisions for work in d.dropped_manual()}
    draft.lines = [line for line in draft.lines if (line.assembly_id, line.sku) not in dropped]
    draft.manual_work = [m for m in draft.manual_work if not (m.origin == "package" and m.work in dropped_manual)]
    # A line the client's choice took out asks nothing about that choice.
    gone = {sku for _, sku in dropped} - {line.sku for line in draft.lines}
    draft.warnings = [w for w in draft.warnings if not (w.kind == "choice_defaulted" and gone.issuperset(w.skus))]
    for decision in decisions:
        if decision.action == "reuse" and decision.element.reuse_work is not None:
            draft.add_manual(decision.element.reuse_work, "reuse")


# ── Extra lines, dependency rules, live price book ────────────────────────────


_MANUAL_WORK_CHARS = 120  # a manual work is one short line for the technician
# Reasoning of a single line recomputed from a stored spec (the model's own is not stored).
STORED_EXTRA_REASONING = "Voce singola dell'ultima analisi, ricalcolata con le misure confermate"


def _out_of_room(suggestion: SKUItemSuggestion, room_type: str, notes: Mapping[str, str], draft: _Draft) -> None:
    """A bathroom or kitchen item proposed for another room (P0.3, F-05): quoted by
    hand, with a check for the team, never priced in the wrong room."""
    sku = suggestion.sku
    reasoning = suggestion.ai_reasoning.strip()
    if not reasoning or reasoning == STORED_EXTRA_REASONING:
        # A stored spec keeps no reasoning: the item says what it is, one line each.
        reasoning = f"{notes.get(sku) or 'Voce di listino'} ({sku})"
    work = reasoning
    logger.warning("[Expansion] Item of another room: quoted by hand.", extra={"sku": sku, "room_type": room_type})
    draft.add_manual(f"{shorten(work, _MANUAL_WORK_CHARS, placeholder='…')} (da valutare)", "client_request")
    draft.warnings.append(ExpansionWarning(
        "admin_check",
        f"{sku}: voce da {sku_domain(sku)} proposta per una stanza {room_type}, spostata nei lavori da valutare",
        (sku,),
    ))


class KeptItem(SKUItemSuggestion):
    """A line the quote already has, kept beside the new works (`quoted_works`). Not in the
    model's response schema: only the code makes one."""


def _qty_text(qty: Decimal) -> str:
    """A quantity in a check for the team: "4", "4,5"."""
    return f"{qty.normalize():f}".replace(".", ",")


def _gone_from_price_book(sku: str, qty: Decimal, notes: Mapping[str, str], draft: _Draft) -> None:
    """A line the quote had on a code the price book no longer has: by hand, never lost."""
    retired = load_update().retired.get(sku)
    name = (retired.description if retired else None) or notes.get(sku) or "Voce di listino"
    draft.add_manual(f"{name} ({sku}) (da valutare)", "price_book", sku)
    note = f"{sku}: non più a listino, quantità {_qty_text(qty)}: da quotare a mano"
    draft.warnings.append(ExpansionWarning("admin_check", note, (sku,)))


def _add_extras(
    suggestions: Sequence[SKUItemSuggestion],
    covered: set[str],
    price_book_units: Mapping[str, str],
    draft: _Draft,
    *,
    room_type: str | None = None,
    notes: Mapping[str, str] | None = None,
) -> None:
    """The model's single lines outside the packages. A SKU the chosen packages
    cover (`covered`: their lines before the element choices) is dropped: the
    package line wins, and a line an element choice removed stays removed.
    An unknown SKU is left out (quote_tools reports it), unless the quote already had it
    (a stored or kept line): then it is quoted by hand. A SKU of another room
    (`room_type`, `room_sku_domain`) becomes work quoted by hand. A `KeptItem` is another
    work than the packages': it is added to theirs, whatever the room."""
    for suggestion in suggestions:
        kept = isinstance(suggestion, KeptItem)
        if suggestion.sku in covered and not kept:
            logger.info("[Expansion] Extra line already in a package: dropped.", extra={"sku": suggestion.sku})
            continue
        if suggestion.sku not in price_book_units:
            # The package may give the same work under the code that takes its place.
            in_package = not kept and successors(suggestion.sku) & covered
            if (kept or suggestion.ai_reasoning == STORED_EXTRA_REASONING) and not in_package:
                _gone_from_price_book(suggestion.sku, to_decimal(suggestion.qty), notes or {}, draft)
            else:
                logger.info("[Expansion] Extra line not in the price book: dropped.", extra={"sku": suggestion.sku})
            continue
        if not kept and room_type is not None and not sku_allowed(suggestion.sku, room_type):
            _out_of_room(suggestion, room_type, notes or {}, draft)
            continue
        value = to_decimal(suggestion.qty)
        if value > MAX_QTY:  # before rounding, like the package lines
            draft.warnings.append(ExpansionWarning(
                "qty_out_of_bounds", f"{suggestion.sku}: quantità {value:.2f} fuori dai limiti, voce non inserita",
                (suggestion.sku,),
            ))
            continue
        qty = round_half_up(value, _QTY_PLACES)
        draft.lines.append(ExpandedLine(
            sku=suggestion.sku, qty=qty, reasoning=suggestion.ai_reasoning, origin="extra",
        ))


def _library_notes(library: AssemblyLibrary) -> dict[str, str]:
    """SKU → the first package note naming it (a work description for the technician)."""
    notes: dict[str, str] = {}
    for assembly in library.assemblies:
        for phase in assembly.phases:
            for item in phase.skus:
                notes.setdefault(item.sku, item.note)
    return notes


def _measured_by(library: AssemblyLibrary, sku: str) -> str | None:
    """The measure whose value is the quantity of the line in every package (the floor's m²
    for its demolition), if there is one."""
    formulas = {
        i.qty_formula.strip() for a in library.assemblies for phase in a.phases for i in phase.skus if i.sku == sku
    }
    formula = formulas.pop() if len(formulas) == 1 else ""
    return formula if formula.isidentifier() else None


def _with_kept_measures(
    library: AssemblyLibrary, measures: Mapping[str, Decimal], triggers: Collection[str], kept: Collection[str], draft: _Draft
) -> Mapping[str, Decimal]:
    """The measures, with the ones a kept line of the quote tells: its debris needs no question."""
    if not triggers or not set(triggers) <= set(kept):
        return measures
    known = {
        name: sum_quantities(line.qty for line in draft.lines if line.sku == sku)
        for sku in triggers if (name := _measured_by(library, sku)) is not None
    }
    return {**known, **measures}


def _apply_rules(
    library: AssemblyLibrary, measures: Mapping[str, Decimal], draft: _Draft, kept: Collection[str] = ()
) -> None:
    """Dependency rules on the lines found so far.

    Exclusions first, so an excluded line triggers nothing. Then every rule whose
    trigger is present fires once: required lines are added (and may trigger
    other rules, in any order), structural checks are flagged to the admin.
    `kept`: the SKUs only `KeptItem`s give."""
    rules = library.dependency_rules
    present = {line.sku for line in draft.lines}
    excluded = {sku for rule in rules if present.intersection(rule.triggers_sku) for sku in rule.excludes_sku}
    if excluded:
        draft.lines = [line for line in draft.lines if line.sku not in excluded]
        present -= excluded
    notes = _library_notes(library)
    fired: set[int] = set()
    progress = True
    while progress:  # at most one pass per rule: each fires once
        progress = False
        for index, rule in enumerate(rules):
            if index in fired or not present.intersection(rule.triggers_sku):
                continue
            fired.add(index)
            progress = True
            known = _with_kept_measures(library, measures, present.intersection(rule.triggers_sku), kept, draft)
            for sku in rule.requires_sku:
                if sku in present or sku in excluded or rule.requires_qty_formula is None:
                    continue
                qty = _line_quantity(rule.requires_qty_formula, known, sku, draft)
                if qty is not None:
                    draft.lines.append(ExpandedLine(
                        sku=sku, qty=qty, origin="rule", note=notes.get(sku, rule.rule),
                        reasoning=f"{rule.rule} ({_measures_text(rule.requires_qty_formula, known)})",
                        measures=_formula_measures(rule.requires_qty_formula),
                    ))
                    present.add(sku)
            if rule.requires_admin_flag:
                draft.warnings.append(ExpansionWarning(
                    "admin_check", rule.admin_note or rule.rule, tuple(sorted(present.intersection(rule.triggers_sku))),
                ))


def _check_price_book(library: AssemblyLibrary, price_book_units: Mapping[str, str], draft: _Draft) -> None:
    """A library line the live price book lacks, or prices in another unit, would be
    priced with a meaningless formula: it becomes work quoted by hand."""
    expected = {sku: unit for sku, (unit, _) in referenced_skus(library).items()}
    kept: list[ExpandedLine] = []
    for line in draft.lines:
        unit = expected.get(line.sku, "")
        actual = price_book_units.get(line.sku)
        if line.origin == "extra" or (actual is not None and (not unit or actual == unit)):
            kept.append(line)
            continue
        problem = "non disponibile nel listino" if actual is None else f"con unità {actual} invece di {unit}"
        logger.warning(
            "[Expansion] Library line out of sync with the live price book.",
            extra={"sku": line.sku, "expected_unit": unit, "actual_unit": actual},
        )
        draft.warnings.append(ExpansionWarning(
            "price_book_mismatch", f"Voce {line.sku} {problem}: da quotare a mano", (line.sku,),
        ))
        draft.add_manual(f"{line.note or line.sku} (voce {line.sku} {problem})", "price_book")
    draft.lines = kept


def _fallback_note(name: str, value: Decimal) -> str:
    if name == "ml_perimetro":
        metres = f"{value.normalize():f}".replace(".", ",")
        return f"Perimetro della stanza non indicato: calcolato dai mq come stanza quadrata ({metres} m)"
    height = f"{value:.2f}".replace(".", ",")
    return f"Altezza delle piastrelle non indicata: assunta {height} m"


def _quote_by_hand(library: AssemblyLibrary, draft: _Draft) -> None:
    """The lines of the codes a rule quotes by hand (`by_hand`) become manual works with a
    check, whoever gave them: before the rules, so they trigger nothing."""
    rules = {sku: rule for rule in library.dependency_rules if rule.by_hand for sku in rule.triggers_sku}
    notes = _library_notes(library)
    priced: list[ExpandedLine] = []
    by_hand: dict[str, list[ExpandedLine]] = {}
    for line in draft.lines:
        if line.sku in rules:
            by_hand.setdefault(line.sku, []).append(line)
        else:
            priced.append(line)
    for sku, lines in by_hand.items():
        name = lines[0].note or notes.get(sku) or "Voce di listino"
        origin: ManualOrigin = "client_request" if lines[0].origin == "extra" else "package"
        draft.add_manual(f"{name} ({sku}) (da valutare)", origin, sku)
        note = rules[sku].admin_note or f"{sku}: da quotare a mano, il prezzo di listino non si applica"
        total = _qty_text(sum_quantities(line.qty for line in lines))
        draft.warnings.append(ExpansionWarning("admin_check", f"{note} (quantità {total})", (sku,)))
    draft.lines = priced


def _flag_work_notes(assemblies: Sequence[Assembly], draft: _Draft) -> None:
    """The check of each package work that is in the draft."""
    works = {work.work for work in draft.manual_work}
    for assembly in assemblies:
        for item in assembly.manual_items:
            if item.admin_note and item.work in works:
                draft.warnings.append(ExpansionWarning("admin_check", item.admin_note))


def _flag_fallbacks(fallbacks: Mapping[str, Decimal], draft: _Draft) -> None:
    """A check for the team for each estimated measure a line of the draft uses."""
    used = {name for line in draft.lines for name in line.measures}
    for name, value in fallbacks.items():
        if name in used:
            draft.warnings.append(ExpansionWarning("admin_check", _fallback_note(name, value)))


def expand(
    analysis: InsightAnalysis,
    library: AssemblyLibrary,
    price_book_units: Mapping[str, str],
    measures: Mapping[str, Decimal],
    *,
    room_type: str | None = None,
    prezzario: Sequence[PrezzarioLine] = (),
    unsettled: Collection[str] = (),
    windows: Sequence[StoredWindow] = (),
) -> Expansion:
    """The quote lines of a spec, computed from the library formulas.

    Fixed order: packages → element choices → extra lines → dependency rules →
    live price-book check → requests outside the price book. `room_type`: a
    package or a single line made for another room (`room_sku_domain`) is
    quoted by hand, with a check for the team (None: no constraint).
    `prezzario`: the requests the regional prezzario priced (looked up once, by
    `prezzario_fallback`, and stored on the spec) become priced lines, not manual work.
    A perimeter or tile height nobody gave is estimated (`fallback_measures`), never stored;
    not when it was given with two values (in `analysis`, or `unsettled` in a stored spec).
    `windows`: the rows the window package is computed from (none: what the analysis says)."""
    analysis = as_window_package(analysis, library)
    measures = {name: value for name, value in measures.items() if name not in COMPUTED_MEASURES}
    conflicts = conflicting_measures(analysis)
    open_values = frozenset(conflicts) | frozenset(unsettled)
    draft = _Draft(open_values=open_values)
    fallbacks = {name: value for name, value in fallback_measures(measures).items() if name not in open_values}
    measures = {**measures, **fallbacks}
    for name, values in conflicts.items():
        draft.warnings.append(ExpansionWarning("admin_check", conflict_check(name, values)))
    by_id = {assembly.id: assembly for assembly in library.assemblies}
    chosen: list[Assembly] = []
    repeated = repeated_packages(analysis, library)
    photo = merged_photo(analysis.packages)
    for assembly_id, conditions in merged_conditions(analysis.packages).items():
        assembly = by_id.get(assembly_id)
        if assembly is None:
            draft.warnings.append(ExpansionWarning("unknown_package", f"Pacchetto sconosciuto ignorato: {assembly_id}"))
            continue
        if room_type is not None and not assembly_allowed(assembly, room_type):
            logger.warning(
                "[Expansion] Package of another room: quoted by hand.",
                extra={"assembly_id": assembly_id, "room_type": room_type},
            )
            draft.warnings.append(ExpansionWarning(
                "admin_check", f"Pacchetto {assembly.name} non adatto a una stanza {room_type}: spostato nei lavori da valutare",
            ))
            draft.add_manual(f"{assembly.name} (da valutare)", "package")
            continue
        if assembly_id in repeated:
            draft.warnings.append(ExpansionWarning("admin_check", repeated[assembly_id]))
        chosen.append(assembly)
        conditions = conditions - CODE_CONDITIONS
        seen = photo.get(assembly_id, set()) & conditions
        draft.warnings.extend(ExpansionWarning("admin_check", note) for note in _photo_notes(assembly, seen))
        if _uses_windows(assembly):
            rows = windows or resolve_windows(analysis.windows, (), ())
            _expand_windows(assembly, conditions, measures, rows, draft)
            draft.warnings.extend(ExpansionWarning("admin_check", note) for note in groups_note(analysis.windows))
        else:
            _expand_package(assembly, conditions, measures, draft)
    covered = {line.sku for line in draft.lines}
    actions = requested_actions(analysis)
    _flag_shared_choices(chosen, actions, draft)
    _apply_elements(_decide_elements(chosen, actions, draft), draft)
    _flag_work_notes(chosen, draft)
    _add_extras(
        analysis.suggestions, covered, price_book_units, draft, room_type=room_type, notes=_library_notes(library)
    )
    kept = {s.sku for s in analysis.suggestions if isinstance(s, KeptItem)} - covered - {
        s.sku for s in analysis.suggestions if not isinstance(s, KeptItem)
    }
    _quote_by_hand(library, draft)
    _apply_rules(library, measures, draft, kept)
    _check_price_book(library, price_book_units, draft)
    _flag_fallbacks(fallbacks, draft)
    _add_requests(analysis.unmapped_work_requests, prezzario, draft)
    return replace(draft.freeze(), conflicts=conflicts)


def _prezzario_line(line: PrezzarioLine) -> ExpandedLine:
    return ExpandedLine(
        sku=f"{PREZZARIO_SKU_PREFIX}{line.codice}",
        qty=to_decimal(line.qty),
        reasoning=f"{line.price_source}: {untagged_work(line.work)}",
        origin="prezzario",
        unit_price=line.unit_price,
        unit=line.unit,
        description=untagged_work(line.work),
        price_source=line.price_source,
    )


def _add_requests(requests: Sequence[str], prezzario: Sequence[PrezzarioLine], draft: _Draft) -> None:
    """The client's requests outside the price book: priced from the prezzario when
    a line was found for them, quoted by hand otherwise."""
    priced = {work_key(line.work): line for line in prezzario}
    added: set[str] = set()
    for request in requests:
        key = work_key(request)
        if not key or key in added:
            continue
        line = priced.get(key)
        if line is not None:
            added.add(key)
            draft.lines.append(_prezzario_line(line))
        else:
            draft.add_manual(request.strip(), "client_request")


# ── Stored spec ───────────────────────────────────────────────────────────────


def spec_from_analysis(
    analysis: InsightAnalysis,
    measures: Mapping[str, Decimal],
    *,
    library_version: str,
    now: datetime,
    brief: RoomBrief | None = None,
    photo: RoomMeasurements | None = None,
    prezzario: Sequence[PrezzarioLine] = (),
) -> RoomInterventionSpec:
    """The spec to store on the room: what `expand` read from the analysis.

    `measures` are the ones the expansion used (`resolve_measures`, with the same
    `brief` and `photo`): each keeps its source ("brief", "calculated", "photo" or the model's).
    Packages are merged like `expand` merges them, and only kept or reused elements are stored."""
    # Imported here to break a circular import: the check of the draft reads this module.
    from src.services.client_requests import merge_requests

    sources: dict[str, StoredMeasureSource] = {
        name: source for name, (_, source) in _resolved(analysis, brief, photo).items()
    }
    photo_read = merged_photo(analysis.packages)
    return RoomInterventionSpec(
        measures=[
            StoredMeasure(name=name, value=float(value), source=sources.get(name, "brief"))
            for name, value in measures.items()
        ],
        packages=[
            StoredPackage(
                assembly_id=assembly_id, conditions=sorted(conditions),
                from_photo=sorted(photo_read.get(assembly_id, set()) & conditions),
            )
            for assembly_id, conditions in merged_conditions(analysis.packages).items()
        ],
        element_choices=[
            StoredElementChoice(element=element, action=action)
            for element, action in requested_actions(analysis).items()
            if action != "replace"
        ],
        extra_items=[
            StoredExtraItem(sku=item.sku, qty=item.qty, kept=isinstance(item, KeptItem)) for item in analysis.suggestions
        ],
        unmapped_work_requests=[r.strip() for r in analysis.unmapped_work_requests if r.strip()],
        prezzario_lines=list(prezzario),
        client_requests=merge_requests([], analysis.client_requests),
        library_version=library_version,
        generated_at=now,
    )
