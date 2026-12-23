"""The backend-only data of a room (intervention spec, photo estimate) is stored with
the project's private data, one document per room, and never on the room document.

Data still on the room (written before the move, or by the previous revision during a
rollout) is read, wins over the private copy, and moves with the first write.
"""
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from google.api_core.exceptions import NotFound
from src.db import purge, transactions
from src.repositories import room_repository, spec_store
from src.repositories.room_repository import RoomRepository
from src.repositories.spec_store import SpecStore
from src.schemas.intervention_spec import RoomInterventionSpec
from src.schemas.room import DEFAULT_ROOM_ID, PhotoEstimate
from src.services.erasure.legal_hold import find_held_quotes
from src.services.erasure.project_purge import purge_projection
from src.vision.measure_room import RoomMeasurements
from tests.unit.firestore_fakes import FakeDb, run_fake_transaction

PID = "proj1"
T0 = datetime(2026, 12, 1, tzinfo=UTC)
ROOM = ("projects", PID, "rooms", "bagno1")
PRIVATE = ("projects", PID, "private_data", "room_bagno1")
FIELDS = {"intervention_spec", "photo_estimate"}


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeDb]:
    fake = FakeDb()

    monkeypatch.setattr(transactions, "run_transaction", run_fake_transaction)
    with patch.object(room_repository, "get_async_firestore_client", return_value=fake), \
         patch.object(spec_store, "get_async_firestore_client", return_value=fake):
        yield fake


def _spec(mq: float) -> RoomInterventionSpec:
    return RoomInterventionSpec.model_validate({
        "measures": [{"name": "mq", "value": mq, "source": "confirmed"}],
        "library_version": "2.1.0",
        "generated_at": T0,
    })


def _estimate(fill: str = "a") -> PhotoEstimate:
    return PhotoEstimate(
        source_hash=fill * 64, reference_hash=fill * 64, at=T0, net=True,
        measurements=RoomMeasurements(
            room_type="bagno", estimated_floor_mq=6.0, estimated_walls_mq=20.0, estimated_ceiling_mq=6.0,
            estimated_perimeter_ml=10.0,
        ),
    )


def _seed(db: FakeDb, room_id: str = "bagno1", **fields: Any) -> None:
    db.put("projects", PID, "rooms", room_id, {
        "room_id": room_id, "label": room_id, "room_type": "bagno", "created_at": T0, "updated_at": T0, **fields,
    })


async def _save(spec: RoomInterventionSpec, room_id: str = "bagno1") -> RoomInterventionSpec | None:
    return await SpecStore().update(PID, room_id, lambda _current: spec)


# ── Writes ───────────────────────────────────────────────────────────────────

async def test_both_fields_are_stored_with_the_private_data(db: FakeDb) -> None:
    _seed(db)
    await _save(_spec(8))
    await RoomRepository().update_photo_estimate(PID, "bagno1", _estimate())

    assert not FIELDS & db.get_data(*ROOM).keys()
    assert db.get_data(*PRIVATE) == {
        "doc_type": "room", "intervention_spec": _spec(8).model_dump(), "photo_estimate": _estimate().model_dump(),
    }


async def test_a_spec_write_moves_what_is_still_on_the_room(db: FakeDb) -> None:
    _seed(db, intervention_spec=_spec(8).model_dump(), photo_estimate=_estimate().model_dump())
    seen: list[RoomInterventionSpec | None] = []

    await SpecStore().update(PID, "bagno1", lambda current: seen.append(current) or _spec(9))

    assert seen == [_spec(8)]
    assert not FIELDS & db.get_data(*ROOM).keys()
    private = db.get_data(*PRIVATE)
    assert private["intervention_spec"] == _spec(9).model_dump()
    assert private["photo_estimate"] == _estimate().model_dump()


async def test_an_estimate_write_moves_what_is_still_on_the_room(db: FakeDb) -> None:
    _seed(db, intervention_spec=_spec(8).model_dump(), photo_estimate=_estimate("a").model_dump())
    await RoomRepository().update_photo_estimate(PID, "bagno1", _estimate("b"))

    assert not FIELDS & db.get_data(*ROOM).keys()
    private = db.get_data(*PRIVATE)
    assert private["intervention_spec"] == _spec(8).model_dump()
    assert private["photo_estimate"] == _estimate("b").model_dump()


async def test_an_estimate_write_leaves_a_moved_room_document_alone(db: FakeDb) -> None:
    """The client listens to the room document: nothing changed for it."""
    _seed(db)
    written = db.update_times[ROOM]
    db.clock = T0 + timedelta(hours=1)
    await RoomRepository().update_photo_estimate(PID, "bagno1", _estimate())

    assert db.update_times[ROOM] == written


async def test_the_estimate_of_a_deleted_room_is_not_stored(db: FakeDb) -> None:
    with pytest.raises(NotFound):
        await RoomRepository().update_photo_estimate(PID, "bagno1", _estimate())
    assert db.docs == {}


async def test_a_replaced_spec_keeps_nothing_of_the_old_one(db: FakeDb) -> None:
    _seed(db)
    await _save(_spec(8).model_copy(update={"conflicts": {"mq_pareti": [10.0, 14.0]}}))
    await _save(_spec(9))

    assert db.get_data(*PRIVATE)["intervention_spec"] == _spec(9).model_dump()


@pytest.mark.parametrize("place", [ROOM, PRIVATE])
async def test_an_unreadable_spec_is_left_where_it_is(db: FakeDb, place: tuple[str, ...]) -> None:
    unreadable = {"measures": "not a list"}
    _seed(db)
    db.put(*place, {**(db.get_data(*place) or {"doc_type": "room"}), "intervention_spec": unreadable})
    before = dict(db.docs)

    assert await _save(_spec(8)) is None
    assert db.docs == before


@pytest.mark.parametrize("place", ["room", "private"])
async def test_a_cleared_room_keeps_its_data_until_a_new_spec_starts_it_again(db: FakeDb, place: str) -> None:
    data = {"intervention_spec": _spec(8).model_dump(), "photo_estimate": _estimate().model_dump()}
    _seed(db, **(data if place == "room" else {}))
    if place == "private":
        db.put(*PRIVATE, {"doc_type": "room", **data})
    await RoomRepository().reset_brief(PID, "bagno1")
    assert await SpecStore().load_all(PID) == {}
    assert await SpecStore().load_all(PID, include_archived=True) == {"bagno1": _spec(8)}
    seen: list[RoomInterventionSpec | None] = []

    await SpecStore().update(PID, "bagno1", lambda current: seen.append(current) or _spec(5))

    assert seen == [None]
    room = db.get_data(*ROOM)
    assert room["cleared_at"] is None and not FIELDS & room.keys()
    assert await SpecStore().load_all(PID) == {"bagno1": _spec(5)}
    assert db.get_data(*PRIVATE)["photo_estimate"] == _estimate().model_dump()


# ── Reads ────────────────────────────────────────────────────────────────────

async def _rooms_read(db: FakeDb) -> list[Any]:
    repo = RoomRepository()
    versioned = await repo.get_room_versioned(PID, "bagno1")
    assert versioned is not None and versioned[1] == db.update_times[ROOM]  # the room's version, for update_brief
    return [await repo.get_room(PID, "bagno1"), versioned[0], *(await repo.list_rooms(PID))]


@pytest.mark.parametrize("place", ["room", "private"])
async def test_every_reader_finds_the_data_in_either_place(db: FakeDb, place: str) -> None:
    data = {"intervention_spec": _spec(8).model_dump(), "photo_estimate": _estimate().model_dump()}
    _seed(db, **(data if place == "room" else {}))
    if place == "private":
        db.put(*PRIVATE, {"doc_type": "room", **data})

    for room in await _rooms_read(db):
        assert room.intervention_spec == _spec(8) and room.photo_estimate == _estimate()
    assert await SpecStore().load_all(PID) == {"bagno1": _spec(8)}


async def test_the_data_on_the_room_wins(db: FakeDb) -> None:
    """A write removes it from the room: found there again, it was written later."""
    _seed(db, intervention_spec=_spec(9).model_dump(), photo_estimate=None)
    db.put(*PRIVATE, {
        "doc_type": "room", "intervention_spec": _spec(8).model_dump(), "photo_estimate": _estimate().model_dump(),
    })

    for room in await _rooms_read(db):
        assert room.intervention_spec == _spec(9)
        assert room.photo_estimate is None  # cleared on the room: the cleared estimate wins too
    assert await SpecStore().load_all(PID) == {"bagno1": _spec(9)}


async def test_a_move_during_a_read_does_not_hide_the_spec(db: FakeDb, monkeypatch: pytest.MonkeyPatch) -> None:
    """The rooms are read first: a spec moved right after is found in its new place."""
    _seed(db, intervention_spec=_spec(8).model_dump())
    read_private = room_repository.room_private.load_all

    async def moved_meanwhile(*args: Any, **kwargs: Any) -> Any:
        await RoomRepository().update_photo_estimate(PID, "bagno1", None)
        return await read_private(*args, **kwargs)

    monkeypatch.setattr(room_repository.room_private, "load_all", moved_meanwhile)

    assert await SpecStore().load_all(PID) == {"bagno1": _spec(8)}
    assert "intervention_spec" not in db.get_data(*ROOM)
    [room] = await RoomRepository().list_rooms(PID)
    assert room.intervention_spec == _spec(8)


async def test_other_private_documents_are_not_rooms(db: FakeDb) -> None:
    _seed(db)
    db.put("projects", PID, "private_data", "quote", {"doc_type": "quote", "intervention_spec": {"x": 1}})
    await SpecStore().update(PID, "chat", lambda _current: _spec(40))

    assert await SpecStore().load_all(PID) == {"chat": _spec(40)}
    [room] = await RoomRepository().list_rooms(PID)
    assert room.intervention_spec is None


async def test_generale_moves_its_own_copy_and_not_the_project_one(db: FakeDb) -> None:
    await _save(_spec(20), DEFAULT_ROOM_ID)  # before its room exists: the project copy
    _seed(db, DEFAULT_ROOM_ID)
    await _save(_spec(25), DEFAULT_ROOM_ID)

    assert db.get_data("projects", PID, "private_data", "intervention_specs") == {
        DEFAULT_ROOM_ID: _spec(20).model_dump()
    }
    assert await SpecStore().load_all(PID) == {DEFAULT_ROOM_ID: _spec(25)}


# ── Erasure ──────────────────────────────────────────────────────────────────

async def test_the_private_data_of_a_room_goes_with_the_project_and_is_never_held(db: FakeDb) -> None:
    db.put("projects", PID, {"userId": "u1"})
    _seed(db)
    await _save(_spec(8))
    await RoomRepository().update_photo_estimate(PID, "bagno1", _estimate())

    assert await find_held_quotes(db, PID, now=T0) == []
    await purge_projection(db, PID, [])
    assert db.docs == {}


async def test_an_estimate_that_ends_during_the_erasure_goes_too(db: FakeDb, monkeypatch: pytest.MonkeyPatch) -> None:
    db.put("projects", PID, {"userId": "u1"})
    _seed(db)
    delete_refs = purge.delete_refs

    async def measured_meanwhile(*args: Any) -> int:
        if ROOM in db.docs:  # listed, not deleted yet
            await RoomRepository().update_photo_estimate(PID, "bagno1", _estimate())
        return await delete_refs(*args)

    monkeypatch.setattr(purge, "delete_refs", measured_meanwhile)

    await purge_projection(db, PID, [])
    assert db.docs == {}
