"""
Publish the price book changes of the technician's answers (card L3, plan 000.2): the new codes,
the confirmed prices and the removal of the codes they replace (src/data/price_book_update.json).

The price book saved from /admin (Firestore) is the one in use: this script changes that one,
with `price_book.save` (version check and history). It writes nothing without --apply, shows
every difference first, and a value the admin set by hand is changed only if --take names it.

Publish only once the revision whose packages use the new codes is online (card L4). --apply is
refused while the packages of THIS checkout use a replaced code, but the script cannot see which
revision is online: check it first. The running backend picks the new price book up within a minute.

--restore goes back to a stored version: it shows the differences and, with --apply, saves that
version's lines as a new one (the history stays). Refused if the packages of this checkout use a
code that version lacks: revert the packages first.

Usage (dry run by default):
    cd backend_python && uv run python scripts/update_price_book.py
    cd backend_python && uv run python scripts/update_price_book.py --apply --keep SC-001 --take PAV-001
    cd backend_python && uv run python scripts/update_price_book.py --restore 7 [--apply]
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from src.core.exceptions import AppException  # noqa: E402
from src.db.firebase_client import get_async_firestore_client  # noqa: E402
from src.schemas.price_book import PriceBookItem, PutPriceBookBody  # noqa: E402
from src.services import price_book  # noqa: E402
from src.services.assembly_library import load_library, referenced_skus  # noqa: E402
from src.services.price_book_update import PriceBookUpdate, load_update  # noqa: E402
from src.utils.datetime_utils import utc_now  # noqa: E402

ACTOR = "script:update_price_book"
REASON = "Listino del tecnico (26 dicembre 2026)"
_LABELS = {"unit_price": "prezzo", "range_min": "minimo", "range_max": "massimo", "description": "descrizione"}

type Item = dict[str, Any]


@dataclass
class Plan:
    items: dict[str, Item]  # the price book to save, by SKU, in its order
    changes: list[str] = field(default_factory=list)
    conflicts: dict[str, str] = field(default_factory=dict)  # undecided: nothing is published
    kept: list[str] = field(default_factory=list)
    untouched: list[str] = field(default_factory=list)  # set by hand, outside this update


def _shown(value: object) -> str:
    return "vuoto" if value is None else str(value)


def _differences(item: Item, fields: Item) -> str:
    return ", ".join(
        f"{_LABELS.get(name, name)} {_shown(item.get(name))} -> {_shown(value)}"
        for name, value in fields.items() if item.get(name) != value
    )


def plan_update(
    current: list[Item], seed: list[Item], update: PriceBookUpdate, *,
    take: Collection[str] = (), keep: Collection[str] = (),
) -> Plan:
    """What the update does to `current`. A value that is neither the one the update expects nor
    the new one was set by hand: a conflict, until `take` (ours) or `keep` (theirs) names its SKU."""
    plan = Plan(items={item["sku"]: dict(item) for item in current})

    def decided(sku: str, problem: str) -> bool:
        """Whether to write our values over the admin's."""
        if sku in keep:
            plan.kept.append(f"{sku}: resta com'è ({problem})")
        elif sku not in take:
            plan.conflicts[sku] = problem
        return sku in take

    for new in update.new_items:
        item = new.item.model_dump(exclude_none=True)
        sku = item["sku"]
        live = plan.items.get(sku)
        if live == item:
            continue
        if live is None:
            plan.changes.append(f"{sku}: nuova, {item['unit_price']} / {item['unit']}, {item['description']}")
        elif decided(sku, f"c'è già, scritta a mano: {_differences(live, item) or 'altri campi diversi'}"):
            plan.changes.append(f"{sku}: {_differences(live, item) or 'altri campi'}")
        else:
            continue
        plan.items[sku] = item

    for change in update.price_changes:
        sku, was = change.sku, change.was.model_dump(exclude_unset=True)
        now = change.now.model_dump(exclude_unset=True)
        live = plan.items.get(sku)
        if live is None:
            if sku not in keep:
                plan.conflicts[sku] = "non c'è più nel listino (si può solo --keep)"
            continue
        if all(live.get(name) == value for name, value in now.items()):
            continue
        by_hand = {name: live.get(name) for name in now if live.get(name) not in (was.get(name), now[name])}
        if by_hand and not decided(sku, f"cambiata a mano: con il tecnico {_differences(live, now)}"):
            continue
        plan.changes.append(f"{sku}: {_differences(live, now)}")
        merged = {**live, **now}
        plan.items[sku] = {name: value for name, value in merged.items() if value is not None}

    for sku, fields in update.retired.items():
        live = plan.items.get(sku)
        if live is None:
            continue
        was = fields.model_dump(exclude_unset=True)
        edits = _differences(was, {name: live.get(name) for name in was})
        if edits and not decided(sku, f"cambiata a mano ({edits}), ma andrebbe tolta"):
            continue
        plan.changes.append(f"{sku}: esce dal listino (sostituita)")
        del plan.items[sku]

    in_update = (
        {new.item.sku for new in update.new_items}
        | {change.sku for change in update.price_changes}
        | set(update.retired)
    )
    bundled = {item["sku"]: item for item in seed}
    for item in current:
        sku = item["sku"]
        if sku not in in_update and item != bundled.get(sku):
            added = sku not in bundled
            plan.untouched.append(f"{sku}: {'aggiunta' if added else 'cambiata'} a mano, non la tocco")
    return plan


def _print(title: str, lines: Collection[str]) -> None:
    if lines:
        print(f"\n{title} ({len(lines)}):")
        for line in lines:
            print(f"  {line}")


async def _read_saved(db: Any) -> price_book.PriceBookState | None:
    """The price book saved from /admin, printed; None (with a message) when there is none."""
    state = await price_book.read_state(db)
    if state.source != "firestore":
        print(f"Non trovo il listino salvato ({state.problem or 'nessun documento'}): controlla il progetto Firebase.")
        return None
    print(f"Listino salvato: versione {state.version}, {len(state.items)} voci, salvata il {state.updated_at}.")
    return state


async def _publish(db: Any, items: list[PriceBookItem], expected_version: int, reason: str) -> int:
    try:
        result = await price_book.save(db, items, expected_version, ACTOR, utc_now(), reason=reason)
    except AppException as exc:  # changed meanwhile from /admin, or a code the packages use
        print(f"\nNon pubblico: {exc}")
        return 1
    print(f"\nPubblicata la versione {result.version}: +{result.added} -{result.removed} ~{result.changed}.")
    return 0


def _restore_changes(current: list[Item], target: list[Item]) -> list[str]:
    now = {item["sku"]: item for item in current}
    old = {item["sku"]: item for item in target}
    changes = [f"{sku}: torna, {old[sku]['unit_price']} / {old[sku]['unit']}" for sku in old if sku not in now]
    changes += [f"{sku}: esce dal listino" for sku in now if sku not in old]
    changes += [
        f"{sku}: {_differences(now[sku], {name: item.get(name) for name in now[sku].keys() | item.keys()})}"
        for sku, item in old.items() if sku in now and item != now[sku]
    ]
    return changes


async def restore(db: Any, version: int, *, apply: bool) -> int:
    """Back to the lines of a stored `version`, as a new one. 0 and 1 like `run`."""
    state = await _read_saved(db)
    if state is None:
        return 1
    items = await price_book.read_version(db, version)
    if items is None:
        print(f"La versione {version} non c'è nello storico.")
        return 1
    changes = _restore_changes(state.items, price_book.dump_items(items))
    _print(f"Cambiamenti per tornare alla versione {version}", changes)
    if not apply:
        print("\nProva: lo script non ha scritto niente.")
        return 0
    if not changes:
        print("\nNon c'è niente da cambiare.")
        return 0
    return await _publish(db, items, state.version, f"Ripristino della versione {version}")


async def run(db: Any, *, apply: bool, take: Collection[str] = (), keep: Collection[str] = ()) -> int:
    """0 when the dry run or the publication went well, 1 when nothing could be published."""
    update = load_update()
    state = await _read_saved(db)
    if state is None:
        return 1
    known = {n.item.sku for n in update.new_items} | {c.sku for c in update.price_changes} | set(update.retired)
    if both := sorted({*take} & {*keep}):
        print(f"Codici sia in --take sia in --keep, scegline uno: {', '.join(both)}")
        return 1
    if unknown := sorted({*take, *keep} - known):
        print(f"Codici che questo aggiornamento non tocca: {', '.join(unknown)}")
        return 1
    plan = plan_update(state.items, price_book.seed_items(), update, take=take, keep=keep)

    _print("Cambiamenti", plan.changes)
    _print("Lasciate come le ha volute l'admin", plan.kept)
    _print("Cambiate a mano da /admin, fuori da questo aggiornamento", plan.untouched)
    _print("DA DECIDERE, una per una (--take CODICE: valore del tecnico; --keep CODICE: resta)",
           [f"{sku}: {problem}" for sku, problem in plan.conflicts.items()])

    if not apply:
        print("\nProva: lo script non ha scritto niente.")
        return 0
    if plan.conflicts:
        print("\nNon pubblico: decidi prima le voci qui sopra.")
        return 1
    if not plan.changes:
        print("\nNon c'è niente da cambiare.")
        return 0
    library = load_library()
    if library is None:
        print("\nNon pubblico: non riesco a leggere i pacchetti.")
        return 1
    if used := sorted(referenced_skus(library).keys() & update.retired.keys()):
        print(f"\nNon pubblico: i pacchetti usano ancora {', '.join(used)}. Prima va online la scheda L4.")
        return 1
    body = PutPriceBookBody(items=[PriceBookItem(**item) for item in plan.items.values()], reason=REASON)
    return await _publish(db, body.items, state.version, REASON)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="publish (default: dry run)")
    parser.add_argument("--take", nargs="+", action="extend", default=[], metavar="SKU",
                        help="use the technician's value")
    parser.add_argument("--keep", nargs="+", action="extend", default=[], metavar="SKU", help="keep the value in /admin")
    parser.add_argument("--restore", type=int, metavar="VERSIONE", help="go back to a stored version")
    args = parser.parse_args(argv)
    if args.restore is not None and (args.take or args.keep):
        parser.error("--restore non si usa con --take o --keep")
    return args


def main() -> None:
    args = parse_args()
    # The Windows console may not have every character of the descriptions.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # pyright: ignore[reportAttributeAccessIssue]
    db = get_async_firestore_client()
    if args.restore is not None:
        sys.exit(asyncio.run(restore(db, args.restore, apply=args.apply)))
    sys.exit(asyncio.run(run(db, apply=args.apply, take=set(args.take), keep=set(args.keep))))


if __name__ == "__main__":
    main()
