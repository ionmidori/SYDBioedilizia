"""The windows of a quote unit, computed by code (L5): rows, square metres and the team's notes.

The model gives only what the client said (`WindowSaid`); size, count and area come
from here. Row by row: the card, then the chat, then the photo, then the reserve.
Pure but for the regional references, read once from their data file.
"""
from collections.abc import Sequence
from decimal import Decimal
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from src.core.money import round_half_up, sum_quantities, to_decimal
from src.schemas.intervention_spec import StoredMeasureSource
from src.schemas.windows import StoredWindow, WindowKind, WindowOpening, WindowSource
from src.services.insight_engine import WindowSaid

REFERENCES_PATH = Path(__file__).resolve().parent.parent / "data" / "window_price_references.json"

# What a window nobody sized counts for (decision D2, 28 Dec 2026).
RESERVE_MQ: dict[WindowKind, Decimal] = {"finestra": Decimal("1.40"), "porta_finestra": Decimal("2.40")}
ROWS_MAX = 10  # as many as a stored spec keeps (`RoomInterventionSpec.windows`)
# A side the client gave outside these is kept and flagged.
_USUAL_SIDE_M = (0.40, 3.00)
_KINDS: tuple[WindowKind, ...] = ("finestra", "porta_finestra")
_SINGULAR: dict[WindowKind, str] = {"finestra": "Finestra", "porta_finestra": "Porta-finestra"}
PLURAL: dict[WindowKind, str] = {"finestra": "Finestre", "porta_finestra": "Porte-finestre"}
# From the most to the least trusted, as the quote's measures.
_TRUST: tuple[StoredMeasureSource, ...] = ("confirmed", "declared", "photo", "estimated")
_AS_MEASURE: dict[WindowSource, StoredMeasureSource] = {
    "confirmed": "confirmed", "declared": "declared", "photo": "photo", "reserve": "estimated",
}
type WindowMeasures = dict[str, tuple[Decimal, StoredMeasureSource]]


# ── Rows ──────────────────────────────────────────────────────────────────────


def _completed(said: WindowSaid, photo: Sequence[StoredWindow], *, alone: bool) -> list[StoredWindow]:
    """A group the client described, completed by the photo's windows of its kind, else by
    the reserve. Number and size are settled apart. `alone`: the client's only group of the kind."""
    sized = said.width_m is not None and said.height_m is not None
    if said.count is None and not sized and alone and photo:
        return [row.model_copy(update={"opening": said.opening or row.opening}) for row in photo]
    seen = photo[0] if photo else None
    count, count_source = said.count, "declared"
    if count is None:
        count, count_source = (seen.count, seen.count_source) if seen and alone else (1, "reserve")
    if sized:
        width, height, size_source = said.width_m, said.height_m, "declared"
    elif seen is not None:
        width, height, size_source = seen.width_m, seen.height_m, seen.size_source
    else:
        width, height, size_source = None, None, "reserve"
    return [StoredWindow(
        kind=said.kind, count=count, width_m=width, height_m=height, opening=said.opening,
        size_source=size_source, count_source=count_source,
    )]


def _one_reserve_window() -> StoredWindow:
    return StoredWindow(kind="finestra", count=1, size_source="reserve", count_source="reserve")


def resolve_windows(
    said: Sequence[WindowSaid], photo: Sequence[StoredWindow], confirmed: Sequence[StoredWindow]
) -> list[StoredWindow]:
    """The unit's rows, never empty: the card's replace everything; else the chat's, completed
    by the photo; a kind only the photo saw joins them when the client gave no number."""
    if confirmed:
        return list(confirmed)
    if not said:
        return list(photo[:ROWS_MAX]) or [_one_reserve_window()]
    rows = [
        row
        for entry in said
        for row in _completed(
            entry, [p for p in photo if p.kind == entry.kind],
            alone=sum(other.kind == entry.kind for other in said) == 1,
        )
    ]
    if all(entry.count is None for entry in said):
        rows += [p for p in photo if p.kind not in {entry.kind for entry in said}]
    return rows[:ROWS_MAX]


def unit_windows(
    said: Sequence[WindowSaid], stored: Sequence[StoredWindow], photo: Sequence[StoredWindow] = ()
) -> list[StoredWindow]:
    """The rows of a unit that has a stored spec: its own stay when the new analysis
    says nothing about windows; the ones the client confirmed stay whatever it says."""
    if stored and not said and not photo:
        return list(stored)
    confirmed = [row for row in stored if "confirmed" in (row.size_source, row.count_source)]
    return resolve_windows(said, photo, confirmed)


# ── Square metres ─────────────────────────────────────────────────────────────


def row_mq(row: StoredWindow) -> Decimal:
    """(width x height, to the cent) x number; the reserve when the size is unknown."""
    one = RESERVE_MQ[row.kind]
    if row.width_m is not None and row.height_m is not None:
        one = round_half_up(to_decimal(row.width_m) * to_decimal(row.height_m), 2)
    return one * row.count


def _total(rows: Sequence[StoredWindow]) -> tuple[Decimal, StoredMeasureSource]:
    sources = [_AS_MEASURE[source] for row in rows for source in (row.size_source, row.count_source)]
    return sum_quantities(row_mq(row) for row in rows), max(sources, key=_TRUST.index, default="declared")


def window_measures(rows: Sequence[StoredWindow]) -> WindowMeasures:
    """The measures the window package's formulas read (`COMPUTED_MEASURES`): an opening
    nobody gave counts as casement, a sliding window apart (it has its own price)."""
    casement = [row for row in rows if row.opening != "scorrevole"]
    counted = [_AS_MEASURE[row.count_source] for row in rows]
    return {
        "n_finestre": (Decimal(sum(row.count for row in rows)), max(counted, key=_TRUST.index, default="declared")),
        "mq_finestre_battente": _total([row for row in casement if row.kind == "finestra"]),
        "mq_porte_finestre_battente": _total([row for row in casement if row.kind == "porta_finestra"]),
        "mq_infissi_scorrevole": _total([row for row in rows if row.opening == "scorrevole"]),
    }


# ── The team's notes ──────────────────────────────────────────────────────────


def metres(value: Decimal | float) -> str:
    return f"{value:.2f}".replace(".", ",")


def window_notes(rows: Sequence[StoredWindow]) -> list[str]:
    """What the technician should check on the rows. No amount: it goes to the team only."""
    notes: list[str] = []
    for kind in _KINDS:
        of_kind = [row for row in rows if row.kind == kind]
        if seen := [row for row in of_kind if row.size_source == "photo"]:
            area = metres(sum_quantities(row_mq(row) for row in seen))
            notes.append(f"{PLURAL[kind]}: misura stimata dalla foto ({area} mq), da verificare")
        if any(row.size_source == "reserve" for row in of_kind):
            notes.append(
                f"{PLURAL[kind]}: misura non indicata, usata la riserva di {metres(RESERVE_MQ[kind])} mq l'una"
            )
        if any(row.count_source == "reserve" for row in of_kind):
            number = sum(row.count for row in of_kind)
            notes.append(f"Numero di {PLURAL[kind].lower()} non indicato: previsto {number}")
    low, high = _USUAL_SIDE_M
    for row in rows:
        sides = [side for side in (row.width_m, row.height_m) if side is not None]
        if row.size_source in ("declared", "confirmed") and any(not low <= side <= high for side in sides):
            size = " × ".join(metres(side) for side in sides)
            notes.append(f"{_SINGULAR[row.kind]} {size} m: misura insolita, da verificare")
    if any(row.opening is None for row in rows):
        notes.append("Apertura delle finestre non indicata: calcolate a battente, il prezzo cambia se scorrevoli")
    if sum_quantities(row_mq(row) for row in rows) < 1:
        notes.append("Infissi sotto 1 mq: verificare il minimo di fornitura")
    return notes


# ── Regional price list (team only) ───────────────────────────────────────────


class _Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    material: str
    kind: WindowKind
    opening: WindowOpening
    min_eur_mq: Decimal
    max_eur_mq: Decimal
    articles: str
    extra: str | None = None


class _References(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edition: str
    note: str
    references: list[_Reference]


@cache
def _references() -> _References:
    """Ships with the code (a test reads it): a broken file is a deploy error."""
    return _References.model_validate_json(REFERENCES_PATH.read_text(encoding="utf-8"))


def reference_note(material: str, kind: WindowKind, opening: WindowOpening) -> str | None:
    """The regional range for a window quoted by hand (decision D10), never summed; None
    when the price list has no article for it."""
    data = _references()
    for entry in data.references:
        if (entry.material, entry.kind, entry.opening) != (material, kind, opening):
            continue
        low, high = (f"{round_half_up(value, 0):f}" for value in (entry.min_eur_mq, entry.max_eur_mq))
        price = low if low == high else f"{low}-{high}"
        extra = f" ({entry.extra})" if entry.extra else ""
        return f"Riferimento {data.edition}: {price} €/mq{extra}, {data.note}"
    return None
