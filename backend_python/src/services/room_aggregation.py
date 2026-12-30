"""One quote for the whole home from the per-room analyses (Phase 138).

`suggest_quote_items` analyses every room on its own, so a project-wide line
shows up in several rooms: an electrical panel per room, a debris container
each, site protection twice. The rules in `data/aggregation_rules.json` turn
the room lines into the quote the client gets — the lines are already right,
no "combined savings" are shown:

- `project_singleton_skus`: once per home, the largest quantity among the rooms;
- `shared_overhead_skus`: once per home, quantity 1;
- `smaltimento_rule`: the debris of every room, taken away with the cheapest mix of
  containers (`container_sku`, `capacity_mc` m³) and trips (`trip_sku`, `trip_capacity_mc` m³;
  none without the trip code). Each line keeps the m³ it takes away (`debris_mc`): read again,
  a whole container counts for its debris, not for its size;
- `keep_separate_skus`: never merged, each line stays as the room proposed it;
- every other SKU: lines of the same room merged into one (quantities summed).

Project-wide lines go to the "Generale" section (`DEFAULT_ROOM_ID`). Quantities
and amounts only through `src/core/money.py`. Missing or unreadable rules mean
no rule: the rooms are only concatenated.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from src.core.logger import get_logger
from src.core.money import Amount, line_total, sum_amounts, sum_quantities, to_decimal
from src.schemas.quote import QuoteItem, QuoteRoom
from src.schemas.room import DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, RoomSchema
from src.services.debris import cheapest_mix

logger = get_logger(__name__)

RULES_PATH = Path(__file__).parent.parent / "data" / "aggregation_rules.json"
# A room's share of a container is stored with two decimals: rounding adds at most half a cent of one.
_SHARE_ROUNDING = Decimal("0.005")


@dataclass(frozen=True)
class AggregationRules:
    singleton_skus: frozenset[str] = frozenset()
    keep_separate_skus: frozenset[str] = frozenset()
    overhead_skus: frozenset[str] = frozenset()
    container_sku: str = "SMAL-001"
    container_capacity_mc: Decimal = Decimal(7)
    trip_sku: str = ""
    trip_capacity_mc: Decimal = Decimal(2)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> AggregationRules:
        smaltimento = raw.get("smaltimento_rule") or {}
        return cls(
            singleton_skus=frozenset((raw.get("project_singleton_skus") or {}).get("skus") or []),
            keep_separate_skus=frozenset((raw.get("keep_separate_skus") or {}).get("skus") or []),
            overhead_skus=frozenset((raw.get("shared_overhead_skus") or {}).get("skus") or []),
            container_sku=smaltimento.get("container_sku", "SMAL-001"),
            container_capacity_mc=to_decimal(smaltimento.get("capacity_mc", 7)),
            trip_sku=smaltimento.get("trip_sku", ""),
            trip_capacity_mc=to_decimal(smaltimento.get("trip_capacity_mc", 2)),
        )

    @property
    def debris_skus(self) -> frozenset[str]:
        """The codes that take debris away: one group, the home's."""
        return frozenset(sku for sku in (self.container_sku, self.trip_sku) if sku)

    @property
    def project_wide_skus(self) -> frozenset[str]:
        """Lines that belong to the home, not to a room ("Generale" section)."""
        return self.singleton_skus | self.overhead_skus | {self.container_sku} | self.debris_skus

    def named_skus(self) -> set[str]:
        """Every exact SKU the rules name (checked against the price book by a test)."""
        return set(self.project_wide_skus | self.keep_separate_skus)


@lru_cache(maxsize=1)
def load_rules() -> AggregationRules:
    """The bundled rules; without them (unreadable file) nothing is merged."""
    try:
        return AggregationRules.from_dict(json.loads(RULES_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError):
        logger.exception("[RoomAggregation] Aggregation rules not readable: rooms are not merged.")
        return AggregationRules(container_sku="")


def _note(item: QuoteItem, text: str) -> str:
    return f"{item.ai_reasoning} — {text}" if item.ai_reasoning else text


def _priced(
    item: QuoteItem, qty: Decimal, *, room_id: str | None, unit_price: float | None = None, note: str
) -> QuoteItem:
    price = item.unit_price if unit_price is None else unit_price
    return item.model_copy(update={
        "qty": float(qty),
        "unit_price": price,
        "total": line_total(qty, price),
        "room_id": room_id,
        "ai_reasoning": note,
    })


def _rooms_text(lines: Sequence[QuoteItem], labels: Mapping[str, str]) -> str:
    rooms = dict.fromkeys(labels.get(i.room_id or "", i.room_id or DEFAULT_ROOM_LABEL) for i in lines)
    return ", ".join(rooms)


def _project_line(sku: str, lines: list[QuoteItem], rules: AggregationRules, labels: Mapping[str, str]) -> QuoteItem:
    rooms = _rooms_text(lines, labels)
    if sku in rules.overhead_skus:
        return _priced(lines[0], Decimal(1), room_id=DEFAULT_ROOM_ID, note=_note(lines[0], f"Costo unico per tutta la casa ({rooms})"))
    largest = max(lines, key=lambda i: to_decimal(i.qty))
    return _priced(
        largest, to_decimal(largest.qty), room_id=DEFAULT_ROOM_ID,
        note=_note(largest, f"Uno solo per tutta la casa ({rooms})"),
    )


def _capacity_mc(sku: str, rules: AggregationRules) -> Decimal:
    return rules.trip_capacity_mc if sku == rules.trip_sku else rules.container_capacity_mc


def _volume_mc(line: QuoteItem, rules: AggregationRules) -> Decimal:
    """The debris of a line: the m³ it says; without them (a new line, or one stored before
    they were kept) its whole quantity."""
    if line.debris_mc is not None:
        return to_decimal(line.debris_mc)
    return to_decimal(line.qty) * _capacity_mc(line.sku, rules)


def _debris_lines(
    lines: Sequence[QuoteItem], rules: AggregationRules, units: Mapping[str, QuoteItem], *,
    room_id: str | None, rooms: str = "", shares: int | None = None,
) -> list[QuoteItem]:
    """The container and trip lines for the debris of `lines`. A container line's quantity is
    the share of a container its debris fills (0.4 = 40%), a trip line's the trips. `units`: a
    line of one unit per code of the live price book, for a code none of `lines` has.
    `shares`: the rounded room shares summed into `lines`, when not one each."""
    found = {**units, **{line.sku: line for line in reversed(lines)}}
    container = found.get(rules.container_sku)
    if container is None:
        return list(lines)
    trip = found.get(rules.trip_sku) if rules.trip_sku else None
    volume = sum_quantities(_volume_mc(line, rules) for line in lines)
    mix = cheapest_mix(
        volume,
        container_price=to_decimal(container.unit_price),
        container_mc=rules.container_capacity_mc,
        trip_price=None if trip is None else to_decimal(trip.unit_price),
        trip_mc=rules.trip_capacity_mc,
        slack_mc=rules.container_capacity_mc * _SHARE_ROUNDING * (shares or len(lines)),
    )
    parts: list[tuple[QuoteItem, int]] = []
    texts: list[str] = []
    if mix.containers:
        parts.append((container, mix.containers))
        texts.append(f"{mix.containers} container da {rules.container_capacity_mc:f} m³")
    if trip is not None and mix.trips:
        parts.append((trip, mix.trips))
        texts.append(f"{mix.trips} {'viaggio' if mix.trips == 1 else 'viaggi'} da {rules.trip_capacity_mc:f} m³")
    where = f"Macerie di tutta la casa ({rooms})" if rooms else "Macerie"
    note = f"{where}: circa {volume:.1f} m³, {' e '.join(texts)}"
    out: list[QuoteItem] = []
    left = volume
    for line, qty in parts:
        # What the line takes away, never more than it holds: the rounding left over is not debris.
        taken = min(left, qty * _capacity_mc(line.sku, rules))
        left -= taken
        priced = _priced(line, Decimal(qty), room_id=room_id, note=note)
        out.append(priced.model_copy(update={"debris_mc": float(taken)}))
    return out


def merge_room_less_debris(
    items: Sequence[QuoteItem], units: Mapping[str, QuoteItem], rules: AggregationRules | None = None
) -> list[QuoteItem]:
    """The lines of a chat without rooms with its debris in whole containers and trips."""
    rules = rules or load_rules()
    debris = [item for item in items if item.sku in rules.debris_skus]
    if not debris:
        return list(items)
    rest = [item for item in items if item.sku not in rules.debris_skus]
    at = next(index for index, item in enumerate(items) if item.sku in rules.debris_skus)
    return [*rest[:at], *_debris_lines(debris, rules, units, room_id=None), *rest[at:]]


def debris_volume_mc(quantities: Iterable[tuple[str, Amount]], rules: AggregationRules | None = None) -> Decimal:
    """The m³ of debris the containers and trips among `quantities` (code, quantity) take away."""
    rules = rules or load_rules()
    return sum_quantities(
        to_decimal(qty) * _capacity_mc(sku, rules) for sku, qty in quantities if sku in rules.debris_skus
    )


def take_debris_out(
    items: Sequence[QuoteItem], volume_mc: Decimal, units: Mapping[str, QuoteItem], rules: AggregationRules | None = None
) -> list[QuoteItem]:
    """The quote's lines with `volume_mc` m³ less debris in "Generale" (a room the client
    restarted): containers and trips again for what is left, none when nothing is. Unchanged
    when the team edited a debris line there: theirs stands for the group. `units`: see
    `_debris_lines`."""
    rules = rules or load_rules()

    def is_debris(item: QuoteItem) -> bool:
        return item.room_id == DEFAULT_ROOM_ID and item.sku in rules.debris_skus

    debris = [item for item in items if is_debris(item)]
    if not debris or any(item.manual_override for item in debris):
        return list(items)
    left = sum_quantities(_volume_mc(item, rules) for item in debris) - volume_mc
    at = next(index for index, item in enumerate(items) if is_debris(item))
    rest = [item for item in items if not is_debris(item)]
    if left <= rules.container_capacity_mc * _SHARE_ROUNDING:  # what a rounded share leaves behind
        return rest
    together = [
        item.model_copy(update={"debris_mc": float(left) if index == 0 else 0.0})
        for index, item in enumerate(debris)
    ]
    rooms = {item.room_id for item in rest if item.room_id != DEFAULT_ROOM_ID}
    again = _debris_lines(together, rules, units, room_id=DEFAULT_ROOM_ID, shares=len(rooms))
    return [*rest[:at], *again, *rest[at:]]


def _merge_room_lines(items: Sequence[QuoteItem], rules: AggregationRules) -> list[QuoteItem]:
    """Same SKU twice in a room → one line, unless the SKU is kept separate."""
    out: list[QuoteItem] = []
    merged: dict[tuple[str | None, str], int] = {}
    for item in items:
        key = (item.room_id, item.sku)
        if item.sku in rules.keep_separate_skus or key not in merged:
            merged.setdefault(key, len(out))
            out.append(item)
            continue
        index = merged[key]
        first = out[index]
        qty = sum_quantities((first.qty, item.qty))
        reasons = " · ".join(r for r in (first.ai_reasoning, item.ai_reasoning) if r)
        out[index] = _priced(first, qty, room_id=first.room_id or DEFAULT_ROOM_ID, note=reasons)
    return out


def aggregate_rooms(
    items: Sequence[QuoteItem],
    room_labels: Mapping[str, str] | None = None,
    rules: AggregationRules | None = None,
    debris_units: Mapping[str, QuoteItem] | None = None,
) -> list[QuoteItem]:
    """The home's quote lines from the lines of every room (each with its `room_id`).
    `debris_units`: see `_debris_lines`."""
    rules = rules or load_rules()
    labels = room_labels or {}
    project: dict[str, list[QuoteItem]] = {}
    room_lines: list[QuoteItem] = []
    for item in items:
        if item.sku in rules.project_wide_skus:
            # The debris codes are one group, under the container's.
            key = rules.container_sku if item.sku in rules.debris_skus else item.sku
            project.setdefault(key, []).append(item)
        else:
            room_lines.append(item)
    out = _merge_room_lines(room_lines, rules)
    for sku, lines in project.items():
        if sku in rules.debris_skus:
            out += _debris_lines(
                lines, rules, debris_units or {}, room_id=DEFAULT_ROOM_ID, rooms=_rooms_text(lines, labels)
            )
        else:
            out.append(_project_line(sku, lines, rules, labels))
    logger.info("[RoomAggregation] Rooms merged.", extra={"lines_in": len(items), "lines_out": len(out)})
    return out


# ── Sections ──────────────────────────────────────────────────────────────────


def general_section() -> QuoteRoom:
    return QuoteRoom(room_id=DEFAULT_ROOM_ID, room_label=DEFAULT_ROOM_LABEL, room_type="altro")


def room_sections(rooms: Sequence[RoomSchema], items: Sequence[QuoteItem]) -> list[QuoteRoom]:
    """A section per room with lines, in the project's room order, "Generale" last."""
    used = {i.room_id or DEFAULT_ROOM_ID for i in items}
    sections = [
        QuoteRoom(
            room_id=r.room_id,
            room_label=r.label,
            room_type=r.room_type,
            floor_mq=r.brief.floor_mq,
            walls_mq=r.brief.walls_mq,
        )
        for r in rooms
        if r.room_id in used and r.room_id != DEFAULT_ROOM_ID
    ]
    if DEFAULT_ROOM_ID in used:
        sections.append(general_section())
    return with_subtotals(sections, items)


def assign_sections(items: Sequence[QuoteItem], sections: Sequence[QuoteRoom]) -> list[QuoteItem]:
    """Lines without a known section go to "Generale" (a line the admin added)."""
    known = {s.room_id for s in sections}
    return [i if i.room_id in known else i.model_copy(update={"room_id": DEFAULT_ROOM_ID}) for i in items]


def with_subtotals(sections: Sequence[QuoteRoom], items: Sequence[QuoteItem]) -> list[QuoteRoom]:
    """The sections with their subtotals (sections stay even when emptied, so the
    admin can move lines back); "Generale" is added when a line needs it."""
    out = list(sections)
    if not any(s.room_id == DEFAULT_ROOM_ID for s in out) and any(
        (i.room_id or DEFAULT_ROOM_ID) not in {s.room_id for s in out} for i in items
    ):
        out.append(general_section())
    known = {s.room_id for s in out}
    return [
        s.model_copy(update={"room_subtotal": sum_amounts(
            i.total for i in items if (i.room_id if i.room_id in known else DEFAULT_ROOM_ID) == s.room_id
        )})
        for s in out
    ]
