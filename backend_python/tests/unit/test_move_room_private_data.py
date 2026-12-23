"""scripts/move_room_private_data.py: the backend-only data still on the room documents
moves to the project's private data, as it is; dry run by default, repeatable."""
import importlib.util
from pathlib import Path
from typing import Any

import pytest
from google.api_core.exceptions import Aborted
from src.db import transactions
from tests.unit.firestore_fakes import FakeDb, run_fake_transaction

_SPEC = importlib.util.spec_from_file_location(
    "move_room_private_data", Path(__file__).resolve().parents[2] / "scripts" / "move_room_private_data.py"
)
assert _SPEC and _SPEC.loader
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)

SECRET_PID = "guest-chat-id"
UNREADABLE = {"format": "newer than this code"}


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch) -> FakeDb:
    fake = FakeDb()

    monkeypatch.setattr(transactions, "run_transaction", run_fake_transaction)
    fake.put("projects", SECRET_PID, "rooms", "bagno", {
        "label": "Bagno", "intervention_spec": UNREADABLE, "photo_estimate": None,
    })
    fake.put("projects", SECRET_PID, "private_data", "room_bagno", {
        "doc_type": "room", "intervention_spec": {"older": True}, "photo_estimate": {"older": True},
    })
    fake.put("projects", "p2", "rooms", "cucina", {"label": "Cucina"})
    return fake


def _data(db: FakeDb, *path: str) -> dict[str, Any] | None:
    return db.get_data("projects", *path)


async def test_the_dry_run_counts_and_writes_nothing(db: FakeDb) -> None:
    before = dict(db.docs)
    assert await script.run(db, apply=False) == {"rooms": 2, "to_move": 1, "moved": 0, "failed": 0}
    assert db.docs == before


async def test_apply_moves_the_data_as_it_is(db: FakeDb) -> None:
    assert await script.run(db, apply=True) == {"rooms": 2, "to_move": 1, "moved": 1, "failed": 0}

    assert _data(db, SECRET_PID, "rooms", "bagno") == {"label": "Bagno"}
    # What was on the room is the newest, a cleared estimate included.
    assert _data(db, SECRET_PID, "private_data", "room_bagno") == {
        "doc_type": "room", "intervention_spec": UNREADABLE, "photo_estimate": None,
    }
    assert _data(db, "p2", "private_data", "room_cucina") is None


async def test_a_second_run_finds_nothing_to_move(db: FakeDb) -> None:
    await script.run(db, apply=True)
    after = dict(db.docs)
    assert await script.run(db, apply=True) == {"rooms": 2, "to_move": 0, "moved": 0, "failed": 0}
    assert db.docs == after


async def test_a_room_moved_or_deleted_meanwhile_is_left_alone(db: FakeDb, monkeypatch: pytest.MonkeyPatch) -> None:
    async def deleted_first(_db: FakeDb, body):
        db.docs.pop(("projects", SECRET_PID, "rooms", "bagno"), None)
        return await run_fake_transaction(db, body)

    monkeypatch.setattr(transactions, "run_transaction", deleted_first)
    before = _data(db, SECRET_PID, "private_data", "room_bagno")

    assert (await script.run(db, apply=True))["moved"] == 0
    assert _data(db, SECRET_PID, "private_data", "room_bagno") == before


async def test_a_failed_room_is_counted_and_the_output_names_no_project(
    db: FakeDb, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def contended(_db: FakeDb, _body):
        raise Aborted(f"contention on projects/{SECRET_PID}")

    monkeypatch.setattr(transactions, "run_transaction", contended)
    counts = await script.run(db, apply=True)
    script.report(counts, apply=True)

    assert counts == {"rooms": 2, "to_move": 1, "moved": 0, "failed": 1}
    output = capsys.readouterr().out
    assert "failed=1" in output and "APPLIED" in output and SECRET_PID not in output
