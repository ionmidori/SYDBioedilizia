"""Intervention spec of a quote unit (Phase 140, step 1), stored by `SpecStore`
(`src/repositories/spec_store.py`) with the project's private data.

What the quote of the room was computed from: the packages and their conditions,
the client's choice per element, the single extra items, the work outside the
price book and the measures used, each with where it came from. Lines and
quantities are not stored: the code recomputes them from the spec and the
library (`src/services/intervention_expansion.py`).

Written by the quote tool and by the client's confirmation cards (step 3); the
background brief refresh owns `brief` only. `RoomSchema` leaves the spec out of
every serialization: the client reads it through the confirmation API.
"""
import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from src.core.money import Money
from src.schemas.assembly_library import COMPUTED_MEASURES, MEASURE_LABELS, ElementAction
from src.schemas.windows import WINDOWS_MAX, StoredWindow
from src.utils.data_sanitizer import sanitize_line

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
    # The conditions above read from the photo, not said by the client. Left out of a dump
    # when empty, like `admin_checks` below: an older backend (extra="forbid") still reads the rest.
    from_photo: list[str] = Field(default_factory=list, exclude_if=lambda names: not names)


class StoredElementChoice(BaseModel):
    """An element the client keeps or reuses, or any choice the client confirmed.

    "replace" is the default and is stored only when the client confirmed it."""
    model_config = ConfigDict(extra="forbid")

    element: str
    action: ElementAction
    # Chosen by the client on the card: a new analysis cannot change it.
    confirmed: bool = False


class StoredPackageChoice(BaseModel):
    """An option the client chose on the card for a package (floor laying, material...)."""
    model_config = ConfigDict(extra="forbid")

    assembly_id: str
    choice: str
    option: str


class StoredExtraItem(BaseModel):
    """A single price-book item outside the chosen packages, with the model's quantity."""
    model_config = ConfigDict(extra="forbid")

    sku: str
    qty: float = Field(ge=0)
    # A line of the quote kept beside new works (`quoted_works`): added even when a package has
    # the same SKU. Left out of a dump when false, like `admin_checks` below.
    kept: bool = Field(default=False, exclude_if=lambda kept: not kept)


# Source of a line priced from the regional prezzario (user decision, 3 Dec 2026): the
# articles on Pinecone (namespace "prezzario") come from this price list.
PREZZARIO_SOURCE = "Prezzario Regionale Lazio 2023"
# Units a work outside the price book is estimated in (InsightEngine) and priced in.
PrezzarioUnit = Literal["mq", "ml", "cad", "mc", "kg"]
# SKU of a prezzario line: stable per article, so the (room, SKU) key of diff and ledger holds.
PREZZARIO_SKU_PREFIX = "PRZ "


def prezzario_label(sku: str) -> str:
    """A neutral name of a prezzario line, from its SKU: its description is the client's words."""
    return f"{PREZZARIO_SOURCE} · art. {sku.removeprefix(PREZZARIO_SKU_PREFIX)}"

_DA_VALUTARE = re.compile(r"\(\s*da valutare\s*\)", re.IGNORECASE)


def untagged_work(work: str) -> str:
    """A work outside the price book without its "(da valutare)" tag and extra spaces."""
    return " ".join(_DA_VALUTARE.sub(" ", work).split())


def work_key(work: str) -> str:
    """A work outside the price book as the code compares it: no case, no extra
    spaces, no "(da valutare)" tag (the model writes the same work both ways)."""
    return untagged_work(work).casefold()


class PrezzarioLine(BaseModel):
    """A work the price book lacks, priced from a prezzario article for the admin
    draft (`src/services/prezzario_fallback.py`). Looked up once, when the model
    analyses the unit: stored on the spec, so a re-expansion never asks Pinecone."""
    model_config = ConfigDict(extra="forbid")

    work: str = Field(min_length=1, max_length=300)  # the client's words: the line's description
    codice: str = Field(min_length=1, max_length=40)
    unit: PrezzarioUnit
    unit_price: Money = Field(gt=0)
    qty: MeasureValue = Field(gt=0)
    score: float = Field(ge=0)

    @property
    def price_source(self) -> str:
        """Where the price comes from, for the team only (`QuoteItem.price_source`)."""
        return prezzario_label(f"{PREZZARIO_SKU_PREFIX}{self.codice}")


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


RequestIntent = Literal["do", "keep", "do_not_touch", "only_part"]
RequestElement = Literal[
    "scarichi", "punti_acqua", "pavimento", "rivestimento_pareti", "pareti", "tramezzi", "soffitto", "sanitari",
    "box_doccia", "rubinetteria", "infissi", "porte", "impianto_elettrico", "riscaldamento", "altro",
]
# Bounds of the client's requests kept on a spec: what exceeds them is cut, never a failed quote.
CLIENT_REQUESTS_MAX = 30
_REQUEST_MAX_CHARS = 200
_COVERED_BY_MAX = 10


def _request_text(text: str) -> str:
    return sanitize_line(text)[:_REQUEST_MAX_CHARS].strip()


class ClientRequest(BaseModel):
    """A work the client asked for in the room, or a limit they set, in their words.

    No extra="forbid": a field added by a newer backend must not hide the room's spec."""

    intent: RequestIntent
    element: RequestElement = "altro"
    words: str
    # What satisfies it according to the model: SKUs, packages, conditions, or the text of a manual work.
    covered_by: list[str] = Field(default_factory=list)

    @field_validator("element", mode="before")
    @classmethod
    def _known_element(cls, value: object) -> object:
        return value if value in get_args(RequestElement) else "altro"

    @field_validator("words")
    @classmethod
    def _clean_words(cls, value: str) -> str:
        words = _request_text(value)
        if not words:
            raise ValueError("a request without words")
        return words

    @field_validator("covered_by", mode="before")
    @classmethod
    def _clean_covered_by(cls, value: object) -> list[str]:
        texts = [_request_text(text) for text in value if isinstance(text, str)] if isinstance(value, list) else []
        return [text for text in texts if text][:_COVERED_BY_MAX]


def readable_requests(value: object) -> list[ClientRequest]:
    """The requests of a list that can be read: a broken one is left out, never an error."""
    if not isinstance(value, list):
        return []
    kept: list[ClientRequest] = []
    for entry in value:
        try:
            kept.append(ClientRequest.model_validate(entry))
        except ValidationError:
            continue
    return kept


class RoomInterventionSpec(BaseModel):
    """The spec the room's quote was expanded from."""
    model_config = ConfigDict(extra="forbid")

    measures: list[StoredMeasure] = Field(default_factory=list)
    packages: list[StoredPackage] = Field(default_factory=list)
    element_choices: list[StoredElementChoice] = Field(default_factory=list)
    extra_items: list[StoredExtraItem] = Field(default_factory=list)
    unmapped_work_requests: list[str] = Field(default_factory=list)
    # The requests above priced from the prezzario. Left out of a dump when empty, like
    # `admin_checks`: a backend rolled back past this field still reads the spec.
    prezzario_lines: list[PrezzarioLine] = Field(default_factory=list, exclude_if=lambda lines: not lines)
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
    # What the client asked for or ruled out (`services/client_requests.py`): the draft is
    # checked against it. Left out of a dump when empty, like `admin_checks`.
    client_requests: list[ClientRequest] = Field(
        default_factory=list, max_length=CLIENT_REQUESTS_MAX, exclude_if=lambda requests: not requests
    )
    # The windows to change, and the options chosen on the card. Left out of a dump
    # when empty, like `admin_checks`.
    windows: list[StoredWindow] = Field(default_factory=list, max_length=WINDOWS_MAX, exclude_if=lambda rows: not rows)
    package_choices: list[StoredPackageChoice] = Field(default_factory=list, exclude_if=lambda chosen: not chosen)
    library_version: str
    generated_at: datetime
    # The photo measures are net (P0.3): the library adds the scrap. A spec stored
    # before has no such field and is read through `from_stored`.
    photo_net: bool = True

    @field_validator("client_requests", mode="before")
    @classmethod
    def _readable_requests(cls, value: object) -> list[ClientRequest]:
        return readable_requests(value)[:CLIENT_REQUESTS_MAX]

    @classmethod
    def from_stored(cls, data: object) -> "RoomInterventionSpec":
        """A spec as stored in Firestore (`net_stored_spec`)."""
        return cls.model_validate(net_stored_spec(data))


# Before P0.3 the photo gave its measures with +5% scrap, that the library formulas add again.
_OLD_PHOTO_SCRAP = Decimal("1.05")
_CENT = Decimal("0.01")


def _comma(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


# The count of a measure's source, on a window row. A confirmed number is kept as the
# client's, not as a confirmed row: nobody confirmed a size.
_COUNT_SOURCE: dict[str, str] = {"photo": "photo", "estimated": "reserve"}


def _windows_from_count(data: dict[str, object]) -> dict[str, object]:
    """Before L5 the number of windows was a measure the model gave and the card asked: it
    becomes a row, and no computed measure stays where the card would send it back."""
    measures = data.get("measures")
    missing = data.get("missing_measures")
    conflicts = data.get("conflicts")
    stored = measures if isinstance(measures, list) else []
    old = [m for m in stored if isinstance(m, dict) and m.get("name") in COMPUTED_MEASURES]
    if not (
        old
        or (isinstance(missing, list) and COMPUTED_MEASURES.intersection(map(str, missing)))
        or (isinstance(conflicts, dict) and COMPUTED_MEASURES.intersection(conflicts))
    ):
        return data
    updated = {**data, "measures": [m for m in stored if m not in old]}
    if isinstance(missing, list):
        updated["missing_measures"] = [name for name in missing if name not in COMPUTED_MEASURES]
    if isinstance(conflicts, dict):
        updated["conflicts"] = {name: v for name, v in conflicts.items() if name not in COMPUTED_MEASURES}
    for measure in old:
        value, source = measure.get("value"), str(measure.get("source"))
        if measure.get("name") == "n_finestre" and not data.get("windows") and isinstance(value, int | float):
            if 1 <= round(value) <= 50:
                updated["windows"] = [{
                    "kind": "finestra", "count": round(value), "size_source": "reserve",
                    "count_source": _COUNT_SOURCE.get(source, "declared"),
                }]
    return updated


def net_stored_spec(data: object) -> object:
    """A stored spec as this code reads it: the number of windows in the rows
    (`_windows_from_count`) and net photo measures. One written before P0.3 (no `photo_net`)
    has its photo measures with +5%: they lose it once, each with a check for the team
    (confirming the measure answers it). Anything else is returned as it is."""
    if not isinstance(data, dict):
        return data
    data = _windows_from_count(data)
    if "photo_net" in data:
        return data
    measures: list[object] = []
    checks: list[dict[str, object]] = []
    stored_measures = data.get("measures")
    for measure in stored_measures if isinstance(stored_measures, list) else []:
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
