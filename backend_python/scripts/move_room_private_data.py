"""
Move the backend-only data of the rooms (intervention spec, photo estimate) from
`projects/{id}/rooms/{room}` to `projects/{id}/private_data/room_{room}`.

The backend already moves a room's data at its next write; this script moves the
rooms nobody writes any more. The data is moved as it is, readable or not. When a
field is in both places the room's wins, like when the backend reads it (see
src/repositories/room_private.py). One transaction per room: it can run while the
backend is serving, and again after an interruption.

Run it once the revision that reads the new place is stable: the previous one does
not see the moved data. The output has only counts, never a project id.

Usage (dry run by default: counts the rooms, writes nothing):
    cd backend_python && uv run python scripts/move_room_private_data.py
    cd backend_python && uv run python scripts/move_room_private_data.py --apply
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from google.api_core.exceptions import GoogleAPIError  # noqa: E402
from src.db import transactions  # noqa: E402
from src.db.firebase_client import get_async_firestore_client  # noqa: E402
from src.repositories import room_private  # noqa: E402
from src.repositories.room_repository import ROOMS  # noqa: E402


async def move_room(db: Any, room_ref: Any) -> bool:
    """Move what is on the room now; False when nothing is (moved or deleted meanwhile)."""

    async def body(transaction: Any) -> bool:
        snap = await room_ref.get(transaction=transaction)
        room = (snap.to_dict() or {}) if snap.exists else {}
        if not room_private.private_fields(room):
            return False
        room_private.save(transaction, room_ref, room, {})
        return True

    return await transactions.run_transaction(db, body)


async def run(db: Any, apply: bool) -> dict[str, int]:
    counts = {"rooms": 0, "to_move": 0, "moved": 0, "failed": 0}
    to_move: list[Any] = []
    async for doc in db.collection_group(ROOMS).select(list(room_private.PRIVATE_FIELDS)).stream():
        counts["rooms"] += 1
        if room_private.private_fields(doc.to_dict() or {}):
            to_move.append(doc.reference)
    counts["to_move"] = len(to_move)
    if apply:
        for room_ref in to_move:
            try:
                counts["moved"] += await move_room(db, room_ref)
            except GoogleAPIError as exc:
                # Only the type: the message may name the document, so the project.
                counts["failed"] += 1
                print(f"A room was not moved: {type(exc).__name__}")
    return counts


def report(counts: dict[str, int], apply: bool) -> None:
    mode = "APPLIED" if apply else "DRY RUN (nothing written)"
    print(f"\n{mode}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="move the data (default: dry run)")
    args = parser.parse_args()
    counts = asyncio.run(run(get_async_firestore_client(), apply=args.apply))
    report(counts, apply=args.apply)
    if counts["failed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
