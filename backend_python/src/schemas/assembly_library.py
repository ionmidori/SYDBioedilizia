"""
Assembly library — the renovation packages (renovation_assemblies.json).

Each package lists the price-book SKUs a macro request expands into (e.g.
"bagno nuovo"), with the unit the SKU is priced in and a quantity formula.
Formulas are plain arithmetic over a closed set of room measures, so they can
be checked here and evaluated by code later (Phase 140, step 1).

Backend-only: not part of the API except `AssemblyProblem`, which the admin
price-book response carries (Golden Sync: web_client/types/admin-price-book.ts).
"""
from __future__ import annotations

import ast
import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# The measures of a room a formula may use: the model and the card give them.
FORMULA_VARIABLES: frozenset[str] = frozenset({
    "mq", "mq_pareti", "mq_parete", "ml_parete", "ml_perimetro", "ml_pensili",
    "n_porte", "n_radiatori", "h_rivestimento",
})

# Measures the code computes from the windows (`services/window_measures.py`): a formula may use
# them, the model never writes them and they are never stored or asked.
WINDOW_AREAS: frozenset[str] = frozenset({
    "mq_finestre_battente", "mq_porte_finestre_battente", "mq_infissi_scorrevole",
})
COMPUTED_MEASURES: frozenset[str] = WINDOW_AREAS | {"n_finestre"}

# Conditions the code sets from the windows: the model is never offered them.
CODE_CONDITIONS: frozenset[str] = frozenset({
    "if_infissi_scorrevoli", "if_infissi_pvc_alluminio", "if_infissi_pvc_legno",
    "if_infissi_alluminio_legno", "if_infissi_pvc_alluminio_legno",
})

# What each measure is, for the model (InsightEngine prompt).
MEASURE_LABELS: Mapping[str, str] = {
    "mq": "pavimento della stanza (m²)",
    "mq_pareti": "superficie delle pareti da trattare (m²)",
    "mq_parete": "superficie della parete da abbattere (m²)",
    "ml_parete": "lunghezza della parete interessata (m)",
    "ml_perimetro": "perimetro della stanza (m)",
    "ml_pensili": "metri lineari di pensili della cucina (m)",
    "n_porte": "numero di porte interne da sostituire",
    "n_radiatori": "numero di radiatori",
    "h_rivestimento": "altezza delle piastrelle a parete (m)",
}

_OPERATORS = (ast.Add, ast.Sub, ast.Mult, ast.Div)


def _is_zero(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) in (int, float) and node.value == 0


def _is_arithmetic(node: ast.AST) -> bool:
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Div) and _is_zero(node.right):
            return False
        return isinstance(node.op, _OPERATORS) and _is_arithmetic(node.left) and _is_arithmetic(node.right)
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, ast.USub) and _is_arithmetic(node.operand)
    if isinstance(node, ast.Constant):
        value = node.value
        return type(value) in (int, float) and isinstance(value, int | float) and math.isfinite(value)
    if isinstance(node, ast.Name):
        return node.id in FORMULA_VARIABLES | COMPUTED_MEASURES
    return False


def validate_formula(value: str) -> str:
    """The formula if it is plain arithmetic over FORMULA_VARIABLES, else ValueError."""
    try:
        tree = ast.parse(value, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Formula non valida: {value!r}") from exc
    if not _is_arithmetic(tree.body):
        allowed = ", ".join(sorted(FORMULA_VARIABLES))
        raise ValueError(f"Formula {value!r}: solo numeri, + - * / e le misure {allowed}.")
    return value


def formula_variables(formula: str) -> frozenset[str]:
    """The measure names a (valid) formula uses."""
    tree = ast.parse(validate_formula(formula), mode="eval")
    return frozenset(node.id for node in ast.walk(tree) if isinstance(node, ast.Name))


# What a request does to an existing element of the room.
ElementAction = Literal["replace", "reuse", "keep"]


class AssemblySku(BaseModel):
    """A price-book SKU inside a package phase."""
    model_config = ConfigDict(extra="forbid")

    sku: str = Field(..., min_length=1)
    unit: str = Field(..., min_length=1, description="Unit of the SKU in the price book (mq, cad, ps, ml...)")
    qty_formula: str = Field(..., description="Arithmetic over FORMULA_VARIABLES, e.g. 'mq * 2.2'")
    note: str
    conditional: str | None = Field(default=None, description="Only when this condition holds, e.g. 'if_pvc'")
    unless: list[str] = Field(default_factory=list, description="The line leaves when one of these conditions holds")

    default_choice: bool = Field(
        default=False,
        description="Among the conditional alternatives of a phase, the one used when the client has not chosen",
    )
    default_warning: str | None = Field(
        default=None, description="The team's warning when the default is used, in place of the standard one"
    )

    @field_validator("qty_formula")
    @classmethod
    def _formula(cls, value: str) -> str:
        return validate_formula(value)

    @model_validator(mode="after")
    def _warned_default(self) -> AssemblySku:
        if self.default_warning is not None and not self.default_choice:
            raise ValueError(f"{self.sku}: default_warning richiede default_choice.")
        return self


class AssemblyPhase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phase: str
    note: str | None = None
    conditional: str | None = None
    skus: list[AssemblySku]

    @model_validator(mode="after")
    def _default_choices(self) -> AssemblyPhase:
        defaults = [item for item in self.skus if item.default_choice]
        if len(defaults) > 1:
            raise ValueError(f"Fase {self.phase!r}: al massimo una voce default_choice.")
        if defaults and defaults[0].conditional is None:
            raise ValueError(f"Fase {self.phase!r}: default_choice {defaults[0].sku} richiede un conditional.")
        return self


class ManualItem(BaseModel):
    """Work the package needs but the price book has no line for: quoted by hand."""
    model_config = ConfigDict(extra="forbid")

    work: str = Field(..., min_length=1)
    note: str
    conditional: str | None = Field(default=None, description="Only when this condition holds")
    unless: list[str] = Field(default_factory=list, description="Left out when one of these conditions holds")
    admin_note: str | None = Field(default=None, description="The team's check when the work enters the quote")


class AssemblyElement(BaseModel):
    """A part of the room (sanitari, pavimento...) the client can replace, reuse or keep."""
    model_config = ConfigDict(extra="forbid")

    element: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    remove_skus: list[str] = Field(
        default_factory=list,
        description="Lines kept when the element is reused and dropped when it is kept in place: "
        "its removal, or what putting it back needs",
    )
    supply_skus: list[str] = Field(default_factory=list, description="Lines that supply and fit the new element")
    supply_manual: list[str] = Field(
        default_factory=list, description="ManualItem.work entries that supply the new element"
    )
    reuse_work: str | None = Field(default=None, description="Manual work added when the existing element is reused")
    reuse_skus: list[str] = Field(default_factory=list, description="Lines only for an element that is reused")
    keep_conflicts_with: list[str] = Field(
        default_factory=list,
        description="Lines (demolitions around it) that make keeping the element in place impossible: it is reused instead",
    )

    @model_validator(mode="after")
    def _consistent(self) -> AssemblyElement:
        if not (self.remove_skus or self.supply_skus or self.supply_manual):
            raise ValueError(f"Elemento {self.element!r}: nessuna voce da togliere o da fornire.")
        if self.keep_conflicts_with and self.reuse_work is None:
            # A conflicting "keep" is applied as a reuse: it needs the rebuild work.
            raise ValueError(f"Elemento {self.element!r}: keep_conflicts_with richiede reuse_work.")
        return self


class RangeCondition(BaseModel):
    """A condition that raises only the upper bound of some lines of the package: no line,
    no quantity and no total changes."""
    model_config = ConfigDict(extra="forbid")

    conditional: str
    label: str = Field(..., min_length=1, description="What the condition means, for the model")
    skus: list[str] = Field(..., min_length=1)
    high_share: Decimal = Field(..., gt=0, le=1)
    warning: str = Field(..., min_length=1, description="The team's check, with or without a priced line")


class AssemblyChoiceOption(BaseModel):
    """One answer to a choice of the card: the condition it puts in the package."""
    model_config = ConfigDict(extra="forbid")

    option: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    conditional: str | None = Field(default=None, description="None: the package as it is without the others")


class AssemblyChoice(BaseModel):
    """Something the client can choose on the card because it changes the price."""
    model_config = ConfigDict(extra="forbid")

    choice: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    element: str | None = Field(
        default=None, description="Offered only while this element of the package is being replaced"
    )
    options: list[AssemblyChoiceOption] = Field(..., min_length=2)


class Assembly(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str
    triggers: list[str]
    questions_required: list[str]
    phases: list[AssemblyPhase]
    manual_items: list[ManualItem] = Field(default_factory=list)
    elements: list[AssemblyElement] = Field(default_factory=list)
    range_conditions: list[RangeCondition] = Field(default_factory=list)
    choices: list[AssemblyChoice] = Field(default_factory=list)
    room_types: list[str] | None = Field(default=None, description="The only room types the package fits")

    def condition_names(self) -> set[str]:
        """Every condition the package reads: the only ones the model may choose for it."""
        names = {phase.conditional for phase in self.phases}
        for phase in self.phases:
            for item in phase.skus:
                names |= {item.conditional, *item.unless}
        for work in self.manual_items:
            names |= {work.conditional, *work.unless}
        names |= {condition.conditional for condition in self.range_conditions}
        return {name for name in names if name}

    def default_option(self, choice: AssemblyChoice) -> AssemblyChoiceOption:
        """The option that applies when nobody chose."""
        return self._default_options(choice)[0]

    def _default_options(self, choice: AssemblyChoice) -> list[AssemblyChoiceOption]:
        marked = {item.conditional for phase in self.phases for item in phase.skus if item.default_choice}
        return [o for o in choice.options if o.conditional is None or o.conditional in marked]

    @model_validator(mode="after")
    def _choices(self) -> Assembly:
        offered = self.condition_names() - CODE_CONDITIONS
        elements = {element.element for element in self.elements}
        names: set[str] = set()
        taken: set[str] = set()
        for choice in self.choices:
            where = f"{self.id}/{choice.choice}"
            if choice.choice in names:
                raise ValueError(f"{self.id}: scelta ripetuta {choice.choice!r}.")
            names.add(choice.choice)
            if len({o.option for o in choice.options}) < len(choice.options):
                raise ValueError(f"{where}: opzione ripetuta.")
            if choice.element is not None and choice.element not in elements:
                raise ValueError(f"{where}: {choice.element!r} non è un elemento del pacchetto.")
            for condition in (o.conditional for o in choice.options if o.conditional):
                if condition not in offered:
                    raise ValueError(f"{where}: {condition} non è una condizione che il pacchetto lascia al modello.")
                if condition in taken:
                    raise ValueError(f"{where}: {condition} è già di un'altra opzione.")
                taken.add(condition)
            if (found := len(self._default_options(choice))) != 1:
                raise ValueError(f"{where}: serve una sola opzione predefinita, trovate {found}.")
        return self

    @model_validator(mode="after")
    def _range_lines(self) -> Assembly:
        skus = {item.sku for phase in self.phases for item in phase.skus}
        for condition in self.range_conditions:
            if unknown := sorted(set(condition.skus) - skus):
                raise ValueError(f"{self.id}/{condition.conditional}: {', '.join(unknown)} non è del pacchetto.")
        return self

    @model_validator(mode="after")
    def _elements(self) -> Assembly:
        skus = {item.sku for phase in self.phases for item in phase.skus}
        manual = {item.work for item in self.manual_items}
        seen: set[str] = set()
        for element in self.elements:
            if element.element in seen:
                raise ValueError(f"{self.id}: elemento duplicato {element.element!r}.")
            seen.add(element.element)
            for sku in (*element.remove_skus, *element.supply_skus, *element.reuse_skus, *element.keep_conflicts_with):
                if sku not in skus:
                    raise ValueError(f"{self.id}/{element.element}: {sku} non è una voce del pacchetto.")
            for work in element.supply_manual:
                if work not in manual:
                    raise ValueError(
                        f"{self.id}/{element.element}: {work!r} non è una lavorazione manuale del pacchetto."
                    )
        return self


class DependencyRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule: str
    triggers_sku: list[str]
    requires_sku: list[str] = Field(default_factory=list)
    requires_qty_formula: str | None = Field(
        default=None, description="Quantity of each required SKU, like AssemblySku.qty_formula"
    )
    excludes_sku: list[str] = Field(default_factory=list)
    question_before_exclude: str | None = None
    requires_admin_flag: bool = False
    admin_note: str | None = None
    by_hand: bool = Field(default=False, description="The triggering codes are quoted by hand, never priced")

    @field_validator("requires_qty_formula")
    @classmethod
    def _formula(cls, value: str | None) -> str | None:
        return None if value is None else validate_formula(value)

    @model_validator(mode="after")
    def _quantity_needed(self) -> DependencyRule:
        if self.requires_sku and self.requires_qty_formula is None:
            raise ValueError(f"Regola {self.rule!r}: requires_sku richiede requires_qty_formula.")
        return self


class AssemblyLibrary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    description: str
    assemblies: list[Assembly]
    dependency_rules: list[DependencyRule]

    def conditions(self) -> list[str]:
        """Every condition a package leaves to the model, sorted, without duplicates."""
        return sorted(
            {name for assembly in self.assemblies for name in assembly.condition_names()} - CODE_CONDITIONS
        )

    def element_names(self) -> list[str]:
        """Every element name used by a package, sorted, without duplicates."""
        return sorted({e.element for assembly in self.assemblies for e in assembly.elements})


class AssemblyProblem(BaseModel):
    """A SKU the library uses that the price book lacks or prices in another unit."""
    model_config = ConfigDict(extra="forbid")

    sku: str
    kind: Literal["missing", "unit_changed"]
    assemblies: list[str] = Field(..., description="Package ids (or 'dependency_rules') that use the SKU")
    expected_unit: str = Field(..., description="Unit the library expects ('' when only a rule uses the SKU)")
    actual_unit: str | None = None
