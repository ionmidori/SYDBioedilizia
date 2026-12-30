"""The confirmation card (Phase 140, step 3): what the client confirms, and what the card shows.

The client confirms, per quote unit (section), the measures the lines are
computed from and what to do with each existing element. No amount ever: the
card shows the precision of the price range only.
"""
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.schemas.assembly_library import FORMULA_VARIABLES, ElementAction
from src.schemas.intervention_spec import MeasureValue, StoredMeasureSource
from src.schemas.windows import WINDOWS_MAX, WindowKind, WindowOpening, WindowRow, WindowSource

# Elements or package choices a section can list (the library has far fewer).
_MAX_CHOICES = 32


class MeasureConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    value: MeasureValue

    @field_validator("name")
    @classmethod
    def _formula_measure(cls, name: str) -> str:
        if name not in FORMULA_VARIABLES:
            raise ValueError("not a measure of the package formulas")
        return name


class ChoiceConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    element: str = Field(min_length=1, max_length=64)
    action: ElementAction


class PackageChoiceConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assembly_id: str = Field(min_length=1, max_length=64)
    choice: str = Field(min_length=1, max_length=64)
    option: str = Field(min_length=1, max_length=64)


class ConfirmationUpdate(BaseModel):
    """What the client confirms for one section: at least one measure, element, package choice or the windows.
    `windows` replaces every row of the section (absent: left as they are); the client sends
    no source, the code settles it (`card_rows`). `windows_before`: the rows the card was
    showing, so rows saved since are never replaced unseen (absent: no check, an older site)."""
    model_config = ConfigDict(extra="forbid")

    measures: list[MeasureConfirmation] = Field(default_factory=list, max_length=len(FORMULA_VARIABLES))
    element_choices: list[ChoiceConfirmation] = Field(default_factory=list, max_length=_MAX_CHOICES)
    package_choices: list[PackageChoiceConfirmation] = Field(default_factory=list, max_length=_MAX_CHOICES)
    windows: list[WindowRow] | None = Field(default=None, min_length=1, max_length=WINDOWS_MAX)
    windows_before: list[WindowRow] | None = Field(default=None, min_length=1, max_length=WINDOWS_MAX)

    @model_validator(mode="after")
    def _something_once(self) -> Self:
        if not (self.measures or self.element_choices or self.package_choices) and self.windows is None:
            raise ValueError("nothing to confirm")
        if self.windows_before is not None and self.windows is None:
            raise ValueError("the rows shown without the new ones")
        names = [m.name for m in self.measures]
        elements = [c.element for c in self.element_choices]
        choices = [(c.assembly_id, c.choice) for c in self.package_choices]
        if any(len(set(keys)) != len(keys) for keys in (names, elements, choices)):
            raise ValueError("a measure, an element or a choice confirmed twice")
        return self


class MeasureState(BaseModel):
    """A measure of a section as the card shows it. `value` None: nobody gave it yet."""
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    value: float | None
    source: StoredMeasureSource | None
    # A new value from the model after the client confirmed this one.
    proposed: float | None = None
    # The different values the model gave (quick picks): maybe different rooms.
    candidates: list[float] = Field(default_factory=list)


class ElementOption(BaseModel):
    """One action the client can choose, in the words the team reads in its checks."""
    model_config = ConfigDict(extra="forbid")

    action: ElementAction
    label: str


class ElementChoiceState(BaseModel):
    """What happens to an existing element; `options` are the actions the library allows."""
    model_config = ConfigDict(extra="forbid")

    element: str
    label: str
    action: ElementAction
    confirmed: bool
    options: list[ElementOption]


class WindowState(BaseModel):
    """A group of equal windows as the card shows it. A None side or opening: not said."""
    model_config = ConfigDict(extra="forbid")

    kind: WindowKind
    count: int
    width_m: float | None
    height_m: float | None
    opening: WindowOpening | None
    source: WindowSource


class PackageOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option: str
    label: str


class PackageChoiceState(BaseModel):
    """An option of a chosen package that changes the price; `options` come from the library."""
    model_config = ConfigDict(extra="forbid")

    assembly_id: str
    choice: str
    label: str
    option: str
    confirmed: bool
    # Nobody said it: the package's own default is shown.
    defaulted: bool = False
    # Read from the photo, the client has not said it.
    from_photo: bool = False
    options: list[PackageOption]


class SectionState(BaseModel):
    """One quote unit: a room, "generale", or "chat" (a project without rooms, `label` None)."""
    model_config = ConfigDict(extra="forbid")

    section_key: str
    label: str | None
    # Something the client has not confirmed yet (a measure, a proposal, an element).
    pending: bool
    measures: list[MeasureState]
    element_choices: list[ElementChoiceState]
    package_choices: list[PackageChoiceState] = Field(default_factory=list)
    windows: list[WindowState] = Field(default_factory=list)


class ConfirmationState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sections: list[SectionState]
    # The client can still change the quote: none yet, or a draft.
    editable: bool
    # Precision of the draft's price range (0-100); None without a draft or a range.
    precision: int | None
    # A change asked in the chat while the admin has the quote waits for the card's
    # button (POST /api/quote/{id}/proposal/submit).
    proposal_pending: bool = False
    # The questions about the photo waiting for an answer, of a draft the client can still
    # change: the chat holds the card back until they are answered (web_client use-card-hold).
    # Read by the GET only: the answer to a confirmation leaves it empty.
    photo_questions: list[str] = Field(default_factory=list)
    # Which windows are counted as standard ones, shown above "Invia richiesta"; "" for none.
    window_notice: str = ""


class ConfirmationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The draft was recomputed from the confirmed values (no model call).
    recalculated: bool
    # Sections still missing a measure: the draft waits for them.
    blocked_sections: list[str]
    state: ConfirmationState
