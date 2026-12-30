"""The windows of a quote unit, computed by code (L5): rows, square metres and the team's notes.

The model gives only what the client said (`WindowSaid`); size, count and area come
from here. Row by row: the card, then the chat, then the photo, then the reserve.
Pure but for the regional references, read once from their data file.
"""
import re
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from src.core.money import round_half_up, sum_quantities, to_decimal
from src.schemas.intervention_spec import StoredMeasureSource
from src.schemas.windows import (
    WINDOW_COUNT_MAX,
    WINDOWS_MAX,
    StoredWindow,
    WindowKind,
    WindowOpening,
    WindowRow,
    WindowSource,
)
from src.services.insight_engine import WindowSaid
from src.vision.measure_room import PhotoWindow, RoomMeasurements

REFERENCES_PATH = Path(__file__).resolve().parent.parent / "data" / "window_price_references.json"

# What a window nobody sized counts for (decision D2, 28 Dec 2026).
RESERVE_MQ: dict[WindowKind, Decimal] = {"finestra": Decimal("1.40"), "porta_finestra": Decimal("2.40")}
# The conditions of the window package that name a material, as the team reads it.
MATERIALS: dict[str, str] = {"if_pvc": "PVC", "if_alluminio": "alluminio", "if_legno": "legno"}
_PRICED_MATERIAL = "PVC"  # the only one with a price, and only casement (decision C7)
PRICED_WINDOW_SKUS: frozenset[str] = frozenset({"INF-FIN-003", "INF-PFI-001"})  # supply, fitting, disposal
# A request is about windows when it names them before any of their accessories.
_WINDOW_REQUEST = re.compile(
    r"(?P<window>finestr|infiss|serrament)|\b(?:zanzarier|tapparell|persian|avvolgibil|inferriat|davanzal)"
    r"|\b(?:grat[ae]|tend[ae])\b"
    # "scuri" (shutters), not the colour "scuro": only where a noun would be.
    r"|(?:^|\b(?:nuovi|gli|degli|agli|due|tre|sostituire|sostituzione)\s+)scuri\b",
    re.IGNORECASE,
)
# Any mention, accessories too: enough to look at the photo, not to tell what is asked.
_WINDOWS_NAMED = re.compile(r"finestr|infiss|serrament", re.IGNORECASE)
# How many windows, or how big: what a standard window stands in for (`reserve_notice`).
_HOW_MANY_OR_BIG = re.compile(r"\bquant[ei]\b|\bnumero\b|misur|dimension|\bgrand[ei]\b|larghezz|altezz", re.IGNORECASE)
_SOMETHING_ELSE = re.compile(
    r"material|apertur|scorrevol|battente|color|vetr|\bpiano\b|oscurant|tapparell|persian|zanzarier"
    # Another size or count asked beside the windows.
    r"|metr\w+\s+quadr|\bmq\b|paviment|paret|soffitt|\bport[ae]\b(?![- ]?finestr)",
    re.IGNORECASE
)
_THE_CLIENTS: frozenset[WindowSource] = frozenset({"confirmed", "declared"})
_OPENINGS: tuple[WindowOpening, ...] = ("battente", "scorrevole")
_OPENING_WORDS: dict[WindowOpening, str] = {"battente": "a battente", "scorrevole": "scorrevoli"}
# A side the client gave outside these is kept and flagged.
_USUAL_SIDE_M = (0.40, 3.00)
# Below this the photo's windows are not used; windows wider than this share of the
# walls are a misreading of their sizes.
_PHOTO_MIN_CONFIDENCE = 0.50
_PHOTO_MAX_SHARE_OF_WALLS = Decimal("0.5")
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


def _completed(said: WindowSaid, rows: Sequence[StoredWindow], *, alone: bool) -> list[StoredWindow]:
    """A group the client described, completed by `rows` of its kind (the stored ones, or what a
    photo saw), else by the reserve. Number and size are settled apart. `alone`: the client's
    only group of the kind.

    A number only a photo saw is never taken: the client may want to keep some of those
    windows. A photo sizes a group only when its windows are alike, or all of them are asked."""
    sized = said.width_m is not None and said.height_m is not None
    theirs = [row for row in rows if row.count_source != "photo"]  # numbers the client gave
    if alone and not sized and rows:
        if said.count is None and len(theirs) == len(rows):
            return [row.model_copy(update={"opening": said.opening or row.opening}) for row in rows]
        if said.count == sum(row.count for row in rows):  # all of them: each with its own size
            return [
                row.model_copy(update={"opening": said.opening or row.opening, "count_source": "declared"})
                for row in rows
            ]
    count, count_source = said.count, "declared"
    if count is None:
        count, count_source = 1, "reserve"
        if alone and theirs:  # a size for them all: every window the client counted
            count, count_source = min(sum(row.count for row in theirs), WINDOW_COUNT_MAX), theirs[0].count_source
    # A window the photo could not size says nothing about the others' size.
    alike = bool(theirs) or len({(row.width_m, row.height_m) for row in rows if row.width_m is not None}) <= 1
    seen = rows[0] if rows and alike else None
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


def _photo_row(seen: PhotoWindow) -> StoredWindow:
    low, high = _USUAL_SIDE_M
    sized = not seen.partly_hidden and all(
        side is not None and low <= side <= high for side in (seen.width_m, seen.height_m)
    )
    return StoredWindow(
        kind=seen.kind, count=seen.count,
        width_m=seen.width_m if sized else None, height_m=seen.height_m if sized else None,
        size_source="photo" if sized else "reserve", count_source="photo",
    )


def photo_rows(reading: RoomMeasurements | None) -> list[StoredWindow]:
    """The windows a photo shows, as rows: an unreliable size is left out and its number
    kept (decision D5). Sized rows first: they complete what the client said."""
    if reading is None or reading.confidence_score < _PHOTO_MIN_CONFIDENCE:
        return []
    rows = [_photo_row(seen) for seen in reading.windows or []]
    walls = to_decimal(reading.estimated_walls_mq)
    if walls > 0 and sum_quantities(row_mq(row) for row in rows) > walls * _PHOTO_MAX_SHARE_OF_WALLS:
        rows = [row.model_copy(update={"width_m": None, "height_m": None, "size_source": "reserve"}) for row in rows]
    return sorted(rows, key=lambda row: row.width_m is None)


def confirmed_group(rows: Sequence[StoredWindow]) -> list[StoredWindow]:
    """Every row once the client confirmed any of them on the card (confirming some and
    losing the others would be worse than keeping one they never touched); else none."""
    confirmed = any("confirmed" in (row.size_source, row.count_source) for row in rows)
    return list(rows) if confirmed else []


def windows_need_the_photo(texts: Iterable[str], rows: Sequence[StoredWindow]) -> bool:
    """The client speaks of windows, and their number or size is not theirs yet."""
    theirs = confirmed_group(rows) or (rows and all(
        row.size_source in _THE_CLIENTS and row.count_source in _THE_CLIENTS for row in rows
    ))
    return not theirs and any(_WINDOWS_NAMED.search(text) for text in texts)


def same_rows(one: Sequence[WindowRow], other: Sequence[WindowRow]) -> bool:
    """Whether two lists hold the same groups of windows. Sources and order aside: rows
    that only moved, or whose size now comes from elsewhere, are no loss."""

    def detail(row: WindowRow) -> tuple[object, ...]:
        return row.kind, row.count, row.width_m, row.height_m, row.opening

    return Counter(map(detail, one)) == Counter(map(detail, other))


def _sizes_kept(sent: Sequence[WindowRow], stored: Sequence[StoredWindow]) -> dict[int, WindowSource]:
    """By place in `sent`, the source of each size the client did not change. Untouched rows
    are paired first, so a row given another one's size never takes its source; then rows
    with another number or opening, then of another kind."""
    left = list(stored)
    found: dict[int, WindowSource] = {}
    for fields in (("kind", "count", "opening"), ("kind",), ()):
        keys = (*fields, "width_m", "height_m")
        for place, row in enumerate(sent):
            if place in found or row.width_m is None:
                continue
            same = next((s for s in left if all(getattr(s, key) == getattr(row, key) for key in keys)), None)
            if same is not None:
                left.remove(same)
                found[place] = same.size_source
    return found


def card_rows(sent: Sequence[WindowRow], stored: Sequence[StoredWindow]) -> list[StoredWindow]:
    """The rows the client saved on the card. Every count is theirs (they saw them all), so
    the group stays over a new analysis even when only an opening changed. A size is theirs
    only when changed: one still as the chat, the photo or the reserve gave it keeps its
    source, and with it the team's warning and the width of the price range."""
    kept = _sizes_kept(sent, stored)
    return [
        StoredWindow(
            **row.model_dump(), count_source="confirmed",
            size_source="reserve" if row.width_m is None else kept.get(place, "confirmed"),
        )
        for place, row in enumerate(sent)
    ]


def resolve_windows(
    said: Sequence[WindowSaid], photo: Sequence[StoredWindow], confirmed: Sequence[StoredWindow]
) -> list[StoredWindow]:
    """The unit's rows, never empty: the card's replace everything; else the chat's, completed
    by the photo. The photo adds nothing nobody asked, neither a kind nor a number: with
    nothing said it is one window."""
    if confirmed:
        return list(confirmed)
    said = said or [WindowSaid.model_validate({"kind": "finestra"})]
    rows = [
        row
        for entry in said
        for row in _completed(
            entry, [p for p in photo if p.kind == entry.kind],
            alone=sum(other.kind == entry.kind for other in said) == 1,
        )
    ]
    return rows[:WINDOWS_MAX]


def _with_stored(said: Sequence[WindowSaid], stored: Sequence[StoredWindow]) -> list[StoredWindow]:
    """What the chat says now, completed by the stored rows. A stored kind it does not name
    was asked before: it stays while the chat gives no number."""
    rows = resolve_windows(said, stored, ())
    if said and all(entry.count is None for entry in said):
        rows += [row for row in stored if row.kind not in {entry.kind for entry in said}]
    return rows[:WINDOWS_MAX]


def _from_the_chat(stored: Sequence[StoredWindow]) -> list[StoredWindow]:
    """The stored rows the chat gave something of: not what only a photo showed, nor the
    window nobody described."""
    if list(stored) == [_one_reserve_window()]:
        return []
    return [r for r in stored if r.opening is not None or r.count_source != "photo" or r.size_source == "declared"]


def _as_said(rows: Sequence[StoredWindow]) -> list[WindowSaid]:
    """The rows as what the client said: only the number and the size that are theirs.
    Equal groups are one: the photo may have split a group by size, and two groups with
    nothing but a kind and an opening would each copy it."""
    return _together([
        WindowSaid(
            kind=row.kind, opening=row.opening,
            count=row.count if row.count_source == "declared" else None,
            width_m=row.width_m if row.size_source == "declared" else None,
            height_m=row.height_m if row.size_source == "declared" else None,
        )
        for row in rows
    ])


def unit_windows(
    said: Sequence[WindowSaid], stored: Sequence[StoredWindow], photo: Sequence[StoredWindow] = ()
) -> list[StoredWindow]:
    """The rows of a unit that has a stored spec: its own stay when the new analysis
    says nothing about windows; once the client confirmed any, all stay whatever it says. A
    number or size the chat no longer repeats comes from the stored row if the chat had given
    it; else the photo may give the size, never the number."""
    if stored and not said and not photo:
        return list(stored)
    confirmed = confirmed_group(stored)
    if confirmed or not photo:
        known = [row for row in stored if row.width_m is not None or row.count_source != "reserve"]
        return confirmed or _with_stored(said, known)
    chat = _from_the_chat(stored)
    if said:
        chat = _with_stored(said, chat)
    return resolve_windows(_as_said(chat), photo, ())


def _matches(entry: WindowSaid, rows: Sequence[StoredWindow]) -> bool:
    """Whether the card's rows already say what the client said: every detail given fits
    some row of the kind, the number being that row's or the kind's total."""
    alike = [
        row for row in rows
        if row.kind == entry.kind
        and entry.width_m in (None, row.width_m) and entry.height_m in (None, row.height_m)
        and entry.opening in (None, row.opening)
    ]
    counts = {row.count for row in alike} | {sum(row.count for row in alike)}
    return bool(alike) and (entry.count is None or entry.count in counts)


class DoubtReason(StrEnum):
    COUNT = "count"  # more windows than counted, and no number from the client
    KIND = "kind"  # a kind the client did not ask


@dataclass(frozen=True)
class WindowDoubt:
    kind: WindowKind
    reason: DoubtReason
    shown: int  # how many of the kind the photo shows
    counted: int  # how many the quote counts


def window_doubts(rows: Sequence[StoredWindow], seen: Sequence[StoredWindow]) -> list[WindowDoubt]:
    """What the photo shows and the quote does not count: a kind the client did not ask, or
    more windows than counted when they gave no number. None once the client confirmed the
    rows on the card: they have decided."""
    if confirmed_group(rows):
        return []
    doubts: list[WindowDoubt] = []
    for kind in _KINDS:
        counted = [row for row in rows if row.kind == kind]
        shown = sum(row.count for row in seen if row.kind == kind)
        number = sum(row.count for row in counted)
        if rows and not counted and shown:
            doubts.append(WindowDoubt(kind, DoubtReason.KIND, shown, number))
        if any(row.count_source == "reserve" for row in counted) and shown > number:
            doubts.append(WindowDoubt(kind, DoubtReason.COUNT, shown, number))
    return doubts


def unasked_notes(rows: Sequence[StoredWindow], seen: Sequence[StoredWindow]) -> list[str]:
    """The team's checks on the doubts of `window_doubts`."""
    notes: list[str] = []
    for doubt in window_doubts(rows, seen):
        noun = PLURAL[doubt.kind].lower()
        if doubt.reason is DoubtReason.KIND:
            notes.append(f"La foto mostra anche {noun} che il cliente non ha chiesto: non calcolate, da chiedere")
        else:
            notes.append(
                f"La foto mostra {doubt.shown} {noun}, il cliente non ha detto quante: "
                f"calcolate {doubt.counted}, da chiedere"
            )
    return notes


def window_noun(kind: WindowKind, number: int | None) -> str:
    """"finestra" or "finestre", as a sentence writes it."""
    return (_SINGULAR if number == 1 else PLURAL)[kind].lower()


def window_text(entry: WindowSaid | WindowRow) -> str:
    """A group of windows as the team reads it, with what is known of it."""
    noun = window_noun(entry.kind, entry.count)
    text = f"{entry.count} {noun}" if entry.count is not None else noun
    if sides := [metres(side) for side in (entry.width_m, entry.height_m) if side is not None]:
        text += f" {' × '.join(sides)} m"
    return f"{text}, apertura {entry.opening}" if entry.opening else text


def _together(said: Sequence[WindowSaid]) -> list[WindowSaid]:
    """Equal groups as one, their numbers summed: the card may keep them in one row."""
    groups: dict[tuple[object, ...], WindowSaid] = {}
    for entry in said:
        key = (entry.kind, entry.width_m, entry.height_m, entry.opening, entry.count is None)
        if (first := groups.get(key)) is None:
            groups[key] = entry
        elif first.count is not None and entry.count is not None:
            groups[key] = first.model_copy(update={"count": first.count + entry.count})
    return list(groups.values())


def card_disagreements(said: Sequence[WindowSaid], rows: Sequence[StoredWindow]) -> list[str]:
    """What the chat says that the rows the client confirmed do not: the card wins."""
    return [
        f"Finestre confermate sulla scheda, la chat dice altro ({window_text(entry)}). Usata la scheda"
        for entry in _together(said) if not _matches(entry, rows)
    ]


def groups_note(said: Sequence[WindowSaid]) -> list[str]:
    """The team's check when the client described more groups than a spec keeps."""
    if len(said) <= WINDOWS_MAX:
        return []
    return [f"Più di {WINDOWS_MAX} gruppi di finestre: calcolati i primi {WINDOWS_MAX}, verificare gli altri"]


def about_windows(request: str) -> bool:
    """A work outside the price book that asks for windows themselves, not an accessory:
    the window package has it already, a regional price would be summed a second time."""
    found = _WINDOW_REQUEST.search(request)
    return found is not None and found.group("window") is not None


# ── Square metres ─────────────────────────────────────────────────────────────


def row_mq(row: StoredWindow) -> Decimal:
    """(width x height, to the cent) x number; the reserve when the size is unknown."""
    one = RESERVE_MQ[row.kind]
    if row.width_m is not None and row.height_m is not None:
        one = round_half_up(to_decimal(row.width_m) * to_decimal(row.height_m), 2)
    return one * row.count


def _least_trusted(sources: Sequence[StoredMeasureSource]) -> StoredMeasureSource:
    return max(sources, key=_TRUST.index) if sources else "declared"


def _total(rows: Sequence[StoredWindow]) -> tuple[Decimal, StoredMeasureSource]:
    sources: list[StoredMeasureSource] = [_AS_MEASURE[source] for row in rows for source in (row.size_source, row.count_source)]
    return sum_quantities(row_mq(row) for row in rows), _least_trusted(sources)


def window_measures(rows: Sequence[StoredWindow]) -> WindowMeasures:
    """The measures the window package's formulas read (`COMPUTED_MEASURES`): an opening
    nobody gave counts as casement, a sliding window apart (it has its own price)."""
    casement = [row for row in rows if row.opening != "scorrevole"]
    counted: list[StoredMeasureSource] = [_AS_MEASURE[row.count_source] for row in rows]
    return {
        "n_finestre": (Decimal(sum(row.count for row in rows)), _least_trusted(counted)),
        "mq_finestre_battente": _total([row for row in casement if row.kind == "finestra"]),
        "mq_porte_finestre_battente": _total([row for row in casement if row.kind == "porta_finestra"]),
        "mq_infissi_scorrevole": _total([row for row in rows if row.opening == "scorrevole"]),
    }


# ── Number and size never given ───────────────────────────────────────────────


def reserve_sentences(rows: Sequence[StoredWindow]) -> str:
    """Which windows the quote counts as standard ones; "" when every number and size comes
    from the client or from a photo. It points nowhere (the card shows it too). No amount."""
    sentences: list[str] = []
    for kind in _KINDS:
        of_kind = [row for row in rows if row.kind == kind]
        uncounted = sum(row.count for row in of_kind if row.count_source == "reserve")
        unsized = any(row.size_source == "reserve" for row in of_kind)
        nouns = PLURAL[kind].lower()
        if uncounted and unsized:
            sentences.append(
                f"Non mi hai indicato numero e misure delle {nouns}: per ora calcolo "
                f"{uncounted} {window_noun(kind, uncounted)} di misura standard."
            )
        elif uncounted:
            sentences.append(f"Non mi hai detto quante sono le {nouns}: per ora ne calcolo {uncounted}.")
        elif unsized:
            sentences.append(f"Non mi hai indicato le misure delle {nouns}: per ora uso una misura standard.")
    return " ".join(sentences)


def reserve_notice(rows: Sequence[StoredWindow], *, on_card: bool) -> str:
    """What the client reads after a reply when the quote counts a standard window, with
    where to give the missing data; "" when there is nothing to say."""
    sentences = reserve_sentences(rows)
    if not sentences:
        return ""
    then = "Puoi completare il dato nella scheda qui sotto." if on_card else "Se me lo scrivi, aggiorno la richiesta."
    return f"\n\n{sentences} {then}"


def asks_window_data(question: str) -> bool:
    """A question on how many windows there are or how big they are, and on nothing else."""
    return bool(
        _WINDOWS_NAMED.search(question)
        and _HOW_MANY_OR_BIG.search(question)
        and not _SOMETHING_ELSE.search(question)
    )


def other_questions(missing: Sequence[str], rows: Sequence[StoredWindow]) -> list[str]:
    """The model's questions without those a standard window answers: once windows are
    counted, their number and size never hold the quote."""
    return [question for question in missing if not (rows and asks_window_data(question))]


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


def code_conditions(conditions: Collection[str], rows: Sequence[StoredWindow]) -> set[str]:
    """The package conditions only the code sets: a sliding window, more materials than one."""
    found = {"if_infissi_scorrevoli"} if any(row.opening == "scorrevole" for row in rows) else set()
    if len(materials := [name.lower() for key, name in MATERIALS.items() if key in conditions]) > 1:
        found.add("if_infissi_" + "_".join(materials))
    return found


def price_notes(conditions: Collection[str], rows: Sequence[StoredWindow]) -> list[str]:
    """For the windows no price-book line prices: their m2, with the regional range when the
    price list has one. With several materials nothing tells which window is which."""
    materials = [name for key, name in MATERIALS.items() if key in conditions]
    if len(materials) > 1:
        names = ", ".join(materials[:-1]) + " e " + materials[-1]
        total = metres(sum_quantities(row_mq(row) for row in rows))
        return [f"Infissi in {names}, {total} mq in tutto: dividere per materiale"]
    material = materials[0] if materials else _PRICED_MATERIAL
    notes: list[str] = []
    for kind in _KINDS:
        for opening in _OPENINGS:
            group = [row for row in rows if row.kind == kind and (row.opening or "battente") == opening]
            if not group or (material == _PRICED_MATERIAL and opening == "battente"):
                continue
            area = metres(sum_quantities(row_mq(row) for row in group))
            note = f"{PLURAL[kind]} {_OPENING_WORDS[opening]} in {material}, {area} mq: prezzo in attesa dal tecnico"
            reference = reference_note(material, kind, opening)
            notes.append(f"{note}. {reference}" if reference else note)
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
