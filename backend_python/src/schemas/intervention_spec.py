"""Intervention spec of a quote unit (Phase 140, step 1): a room's is stored in
`projects/{pid}/rooms/{rid}.intervention_spec`, the others by `SpecStore`
(`src/repositories/spec_store.py`).

What the quote of the room was computed from: the packages and their conditions,
the client's choice per element, the single extra items, the work outside the
price book and the measures used, each with where it came from. Lines and
quantities are not stored: the code recomputes them from the spec and the
library (`src/services/intervention_expansion.py`).

Written by the quote tool and by the client's confirmation cards (step 3); the
background brief refresh owns `brief` only. `RoomSchema` leaves the spec out of
every serialization: the client reads it through the confirmation API.
"""
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.schemas.assembly_library import MEASURE_LABELS, ElementAction

# "brief": the measure came from the room brief (scheda stanza), not from the model.
# "confirmed": the client confirmed it on the card; only the card writes it.
# "calculated": the code derived it from the room's dimensions (`services/room_geometry.py`).
# Order of trust: client (confirmed, declared) > calculated > photo, estimated.
StoredMeasureSource = Literal["declared", "photo", "estimated", "brief", "confirmed", "calculated"]
# Same bound as RoomBrief and SpecMeasure: a home measure.
MeasureValue = Annotated[float, Field(ge=0, le=10_000)]


class StoredMeasure(BaseModel):
    """A measure a package formula used, with its source."""
    model_config = ConfigDict(extra="forbid")

    name: str
    value: MeasureValue
    source: StoredMeasureSource
    # A confirmed measure the model later gave with another value: shown to the
    # client as a proposal, never used until the client confirms it.
    proposed: MeasureValue | None = None


class StoredPackage(BaseModel):
    """A chosen package of the assembly library and the conditions that hold."""
    model_config = ConfigDict(extra="forbid")

    assembly_id: str
    conditions: list[str] = Field(default_factory=list)


class StoredElementChoice(BaseModel):
    """An element the client keeps or reuses, or any choice the client confirmed.

    "replace" is the default and is stored only when the client confirmed it."""
    model_config = ConfigDict(extra="forbid")

    element: str
    action: ElementAction
    # Chosen by the client on the card: a new analysis cannot change it.
    confirmed: bool = False


class StoredExtraItem(BaseModel):
    """A single price-book item outside the chosen packages, with the model's quantity."""
    model_config = ConfigDict(extra="forbid")

    sku: str
    qty: float = Field(ge=0)


# Bounds of the team's checks kept on a spec (`capped_checks` keeps a write within them:
# a spec that does not read is ignored and never overwritten).
ADMIN_CHECKS_MAX = 20
ADMIN_CHECK_MAX_CHARS = 500


class StoredAdminCheck(BaseModel):
    """A team's check of the last analysis that the card cannot rebuild without it
    (several values for a confirmed measure, a confirmed choice the model contradicts,
    a package chosen twice). Confirming its measure or element answers it."""
    model_config = ConfigDict(extra="forbid")

    message: str = Field(max_length=ADMIN_CHECK_MAX_CHARS)
    measure: str | None = None
    element: str | None = None

    @field_validator("message", mode="before")
    @classmethod
    def _fit(cls, value: object) -> object:
        # A long note (many values from the model) is cut, never a failed quote.
        return value[:ADMIN_CHECK_MAX_CHARS] if isinstance(value, str) else value


class RoomInterventionSpec(BaseModel):
    """The spec the room's quote was expanded from."""
    model_config = ConfigDict(extra="forbid")

    measures: list[StoredMeasure] = Field(default_factory=list)
    packages: list[StoredPackage] = Field(default_factory=list)
    element_choices: list[StoredElementChoice] = Field(default_factory=list)
    extra_items: list[StoredExtraItem] = Field(default_factory=list)
    unmapped_work_requests: list[str] = Field(default_factory=list)
    # Measures a formula needed and nobody gave: the card asks for them.
    missing_measures: list[str] = Field(default_factory=list)
    # Measure → the different values the model gave for it (several rooms in one unit?).
    conflicts: dict[str, list[MeasureValue]] = Field(default_factory=dict)
    # The team's checks a recalculation from the card keeps (it has no analysis). Left
    # out of a dump when empty: a backend rolled back past this field (extra="forbid")
    # still reads every spec without checks.
    admin_checks: list[StoredAdminCheck] = Field(
        default_factory=list, max_length=ADMIN_CHECKS_MAX, exclude_if=lambda checks: not checks
    )
    library_version: str
    generated_at: datetime
    # The photo measures are net (P0.3): the library adds the scrap. A spec stored
    # before has no such field and is read through `from_stored`.
    photo_net: bool = True

    @classmethod
    def from_stored(cls, data: object) -> "RoomInterventionSpec":
        """A spec as stored in Firestore (`net_stored_spec`)."""
        return cls.model_validate(net_stored_spec(data))


# Before P0.3 the photo gave its measures with +5% scrap, that the library formulas add again.
_OLD_PHOTO_SCRAP = Decimal("1.05")
_CENT = Decimal("0.01")


def _comma(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def net_stored_spec(data: object) -> object:
    """A stored spec with net photo measures. One written before P0.3 (no `photo_net`)
    has its photo measures with +5%: they lose it once, each with a check for the team
    (confirming the measure answers it). Anything else is returned as it is."""
    if not isinstance(data, dict) or "photo_net" in data:
        return data
    measures: list[object] = []
    checks: list[dict[str, object]] = []
    for measure in data.get("measures") or []:
        value = measure.get("value") if isinstance(measure, dict) else None
        if isinstance(measure, dict) and measure.get("source") == "photo" and isinstance(value, int | float):
            old = Decimal(str(value))
            new = (old / _OLD_PHOTO_SCRAP).quantize(_CENT, rounding=ROUND_HALF_UP)
            name = str(measure.get("name"))
            measure = {**measure, "value": float(new)}
            checks.append({
                "message": f"{MEASURE_LABELS.get(name, name)} da foto di un'analisi precedente: tolto lo scarto "
                           f"del 5% già compreso ({_comma(old)} → {_comma(new)})",
                "measure": name,
            })
        measures.append(measure)
    stored_checks = data.get("admin_checks") or []
    all_checks = [*checks, *stored_checks] if isinstance(stored_checks, list) else stored_checks
    return {
        **data, "measures": measures, "photo_net": True,
        "admin_checks": all_checks[:ADMIN_CHECKS_MAX] if isinstance(all_checks, list) else all_checks,
    }
