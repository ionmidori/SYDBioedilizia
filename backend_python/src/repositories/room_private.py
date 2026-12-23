"""Backend-only data of a room: its intervention spec and its photo estimate.

Stored in `projects/{pid}/private_data/room_{rid}`, one document per room (rooms are
analysed in parallel: one shared document would make their writes contend). This is
the only module that knows the place; `SpecStore` and `RoomRepository` own the values.

These fields used to be on the room document, and may still be there until
`scripts/move_room_private_data.py` has run. Until then:
- a write (`save`) moves whatever is left on the room, in the same transaction;
- a field found on the room, even empty, wins over the private copy (`join`): writes
  remove it from there, so finding it means the previous revision wrote it later;
- a reader takes the room first, then the private data: a move in between is seen
  in the new place instead of in neither.
"""
from collections.abc import Mapping
from typing import Any

from google.cloud.firestore_v1 import DELETE_FIELD, FieldFilter

SPEC_FIELD = "intervention_spec"
PHOTO_ESTIMATE_FIELD = "photo_estimate"
PRIVATE_FIELDS = (SPEC_FIELD, PHOTO_ESTIMATE_FIELD)

_COLLECTION = "private_data"
_ID_PREFIX = "room_"
# `private_data` holds the quote too: its queries select by this discriminator.
_DOC_TYPE_FIELD = "doc_type"
_DOC_TYPE = "room"


def private_ref(room_ref: Any) -> Any:
    """The private document of the room document `room_ref`."""
    project_ref = room_ref.parent.parent
    return project_ref.collection(_COLLECTION).document(f"{_ID_PREFIX}{room_ref.id}")


def private_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    """The backend-only fields present in a room document or in a private one."""
    return {field: data[field] for field in PRIVATE_FIELDS if field in data}


def join(room: Mapping[str, Any], private: Mapping[str, Any]) -> dict[str, Any]:
    """The backend-only fields of a room from both places; the room's win."""
    return {**private_fields(private), **private_fields(room)}


def document(fields: Mapping[str, Any]) -> dict[str, Any]:
    """The private document holding `fields`."""
    return {_DOC_TYPE_FIELD: _DOC_TYPE, **fields}


async def load(room_ref: Any, *, transaction: Any | None = None) -> dict[str, Any]:
    """The private data of one room; read it after the room document."""
    snap = await private_ref(room_ref).get(transaction=transaction)
    return private_fields(snap.to_dict() or {}) if snap.exists else {}


async def load_all(project_ref: Any, *, transaction: Any | None = None) -> dict[str, dict[str, Any]]:
    """The private data of the project's rooms by room id; read it after the rooms."""
    query = project_ref.collection(_COLLECTION).where(filter=FieldFilter(_DOC_TYPE_FIELD, "==", _DOC_TYPE))
    return {
        doc.id.removeprefix(_ID_PREFIX): private_fields(doc.to_dict() or {})
        async for doc in query.stream(transaction=transaction)
    }


def save(
    transaction: Any,
    room_ref: Any,
    room: Mapping[str, Any],
    changes: Mapping[str, Any],
    *,
    room_changes: Mapping[str, Any] | None = None,
) -> None:
    """Write `changes` to the room's private data, and move there what is left on `room`,
    the room document as read in this `transaction`. `room_changes` are written on the
    room document, which is left alone when nothing of it changes."""
    left_on_room = private_fields(room)
    data = document({**left_on_room, **changes})
    # merge on the field paths: each field is replaced whole, the others stay.
    transaction.set(private_ref(room_ref), data, merge=list(data))
    room_patch = {**(room_changes or {}), **dict.fromkeys(left_on_room, DELETE_FIELD)}
    if room_patch:
        transaction.update(room_ref, room_patch)
