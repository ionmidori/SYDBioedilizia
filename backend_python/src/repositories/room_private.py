"""Backend-only data of a room: its intervention spec and its photo estimate.

Stored in `projects/{pid}/private_data/room_{rid}`, one document per room (rooms are
analysed in parallel: one shared document would make their writes contend). This is
the only module that knows the place; `SpecStore` and `RoomRepository` own the values.

The room document is not a source: a field of these found there is neither read nor written.
"""
from collections.abc import Mapping
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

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
    """The backend-only fields present in a private document."""
    return {field: data[field] for field in PRIVATE_FIELDS if field in data}


def without_private(room: Mapping[str, Any]) -> dict[str, Any]:
    """A room document without the fields it is not a source of."""
    return {key: value for key, value in room.items() if key not in PRIVATE_FIELDS}


def document(fields: Mapping[str, Any]) -> dict[str, Any]:
    """The private document holding `fields`."""
    return {_DOC_TYPE_FIELD: _DOC_TYPE, **fields}


async def load(room_ref: Any, *, transaction: Any | None = None) -> dict[str, Any]:
    """The private data of one room."""
    snap = await private_ref(room_ref).get(transaction=transaction)
    return private_fields(snap.to_dict() or {}) if snap.exists else {}


async def load_all(project_ref: Any, *, transaction: Any | None = None) -> dict[str, dict[str, Any]]:
    """The private data of the project's rooms by room id."""
    query = project_ref.collection(_COLLECTION).where(filter=FieldFilter(_DOC_TYPE_FIELD, "==", _DOC_TYPE))
    return {
        doc.id.removeprefix(_ID_PREFIX): private_fields(doc.to_dict() or {})
        async for doc in query.stream(transaction=transaction)
    }


def save(transaction: Any, room_ref: Any, changes: Mapping[str, Any]) -> None:
    """Write `changes` to the room's private data, in `transaction`."""
    data = document(changes)
    # merge on the field paths: each field is replaced whole, the others stay.
    transaction.set(private_ref(room_ref), data, merge=list(data))
