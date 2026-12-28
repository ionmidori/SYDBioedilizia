"""Line-item diff between two versions of a quote (admin edits, AI revisions)."""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from typing import Any

from src.schemas.quote import ManualWorkItem, QuoteItem, RevisionChange
from src.schemas.room import DEFAULT_ROOM_ID
from src.services.quote_carry_over import LEGACY_SECTION_ID


def _summary(item: dict[str, Any]) -> dict[str, Any]:
    return {k: item.get(k) for k in ("description", "unit", "qty", "unit_price", "total")}


def _works(items: Iterable[QuoteItem]) -> Counter[tuple[str | None, str, str]]:
    """Lines by room, SKU and quantity (to the cent: 3.0 and 2.9999 are one work)."""
    return Counter((item.room_id, item.sku, f"{item.qty:.2f}") for item in items)


def adds_works(
    before: Iterable[QuoteItem], after: Iterable[QuoteItem],
    before_manual: Iterable[ManualWorkItem] = (), after_manual: Iterable[ManualWorkItem] = (),
) -> bool:
    """`after` has a line (room, SKU, quantity: a new quantity is a new work) or a
    hand-quoted work that `before` has not."""
    old_manual = {(work.room_id, work.work) for work in before_manual}
    return bool(_works(after) - _works(before)) or any((w.room_id, w.work) not in old_manual for w in after_manual)


def only_drops(
    before: Iterable[QuoteItem], after: Iterable[QuoteItem],
    before_manual: Iterable[ManualWorkItem] = (), after_manual: Iterable[ManualWorkItem] = (),
) -> bool:
    """`after` drops at least one work of `before` and adds none: no new line (room,
    SKU, quantity: a new quantity is a new work), no new hand-quoted work. Prices and
    wording aside. An identical quote is not "only drops": a finish the client changed
    can keep SKU and quantity (30 Nov 2026: a kitchen analysed again lost its 2 m² of
    splashback, nobody asked it)."""
    old, new = _works(before), _works(after)
    old_manual = {(work.room_id, work.work) for work in before_manual}
    new_manual = {(work.room_id, work.work) for work in after_manual}
    adds = bool(new - old) or bool(new_manual - old_manual)
    drops = bool(old - new) or bool(old_manual - new_manual)
    return drops and not adds


def drops_only_asked(
    before: Iterable[QuoteItem], after: Iterable[QuoteItem],
    before_manual: Iterable[ManualWorkItem], after_manual: Iterable[ManualWorkItem],
    asked: Collection[tuple[str | None, str]],
) -> bool:
    """`after` only drops (`only_drops`), and every line it drops is one the client asked to
    leave out (`asked`: room and SKU). A hand-quoted work that goes away is not one."""
    before, after, before_manual, after_manual = list(before), list(after), list(before_manual), list(after_manual)
    if not only_drops(before, after, before_manual, after_manual):
        return False
    if {(w.room_id, w.work) for w in before_manual} - {(w.room_id, w.work) for w in after_manual}:
        return False
    return all((room_id, sku) in asked for room_id, sku, _ in _works(before) - _works(after))


def _room_works(
    items: Iterable[Mapping[str, Any]], manual_work: Iterable[Mapping[str, Any]]
) -> dict[str | None, Counter[tuple[str, ...]]]:
    """Each room's works as stored: SKU, description and quantity (to the cent), or the hand-quoted work."""
    works: defaultdict[str | None, Counter[tuple[str, ...]]] = defaultdict(Counter)
    for item in items:
        qty = f"{float(item.get('qty') or 0):.2f}"
        works[item.get("room_id")][(str(item.get("sku")), str(item.get("description")), qty)] += 1
    for work in manual_work:
        works[work.get("room_id")][(str(work.get("work")),)] += 1
    return dict(works)


def changed_rooms(
    before: Iterable[Mapping[str, Any]], after: Iterable[Mapping[str, Any]],
    before_manual: Iterable[Mapping[str, Any]] = (), after_manual: Iterable[Mapping[str, Any]] = (),
) -> set[str]:
    """The rooms whose works differ between two stored versions of a quote. "Generale" and the
    lines from before the rooms are no room: their lines follow the rooms' works."""
    old, new = _room_works(before, before_manual), _room_works(after, after_manual)
    return {
        room_id for room_id in old.keys() | new.keys()
        if room_id not in (None, DEFAULT_ROOM_ID, LEGACY_SECTION_ID) and old.get(room_id) != new.get(room_id)
    }


def diff_items(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[RevisionChange]:
    """Line-item diff, matched by room and SKU (positionally among lines with the
    same room and SKU): the same SKU in two rooms is two different lines, and a
    line moved to another room is removed from one and added to the other."""
    changes: list[RevisionChange] = []
    remaining: dict[tuple[str | None, str], list[dict[str, Any]]] = {}
    for item in before:
        remaining.setdefault((item.get("room_id"), str(item.get("sku"))), []).append(item)
    for item in after:
        room_id, sku = key = (item.get("room_id"), str(item.get("sku")))
        pool = remaining.get(key) or []
        if not pool:
            changes.append(RevisionChange(change="added", sku=sku, room_id=room_id, after=_summary(item)))
            continue
        old = pool.pop(0)
        if _summary(old) != _summary(item):
            changes.append(RevisionChange(
                change="changed", sku=sku, room_id=room_id, before=_summary(old), after=_summary(item)
            ))
    for (room_id, sku), pool in remaining.items():
        changes.extend(
            RevisionChange(change="removed", sku=sku, room_id=room_id, before=_summary(old)) for old in pool
        )
    return changes
