"""Rooms of a project and the room each project file belongs to (Phase 138).

Rooms live in `projects/{project_id}/rooms/{room_id}`, with their backend-only data
apart (`repositories/room_private.py`); a file of
`projects/{project_id}/files` belongs to a room through its top-level `roomId`
field. Ownership is the caller's job (REST routes check the project owner,
agent tools use the trusted session): this layer only reads and writes. What the client
changes (a room, the room of a file) is refused in a frozen chat (ChatFrozen, 409), also
to a reply still running; what the backend works out by itself (briefs, estimates) is not.
"""
import uuid
from datetime import datetime
from typing import Any

from google.api_core.exceptions import AlreadyExists, NotFound
from google.cloud.firestore_v1 import FieldFilter

from src.core.exceptions import ProjectFileNotFoundError, RoomLimitError, RoomNotFoundError
from src.core.logger import get_logger
from src.db import transactions
from src.db.batching import BatchWriter
from src.db.firebase_client import get_async_firestore_client
from src.db.projects.constants import FILE_ROOM_FIELD
from src.db.projects.freeze import ensure_not_frozen
from src.repositories import room_private
from src.schemas.room import (
    DEFAULT_ROOM_ID,
    DEFAULT_ROOM_LABEL,
    PhotoEstimate,
    RoomBrief,
    RoomCreate,
    RoomSchema,
    RoomUpdate,
)
from src.utils.datetime_utils import utc_now

logger = get_logger(__name__)

PROJECTS = "projects"
ROOMS = "rooms"
FILES = "files"

# A home, not a building: bounds the room index the model reads every turn.
# Soft cap (count then write): concurrent creations may pass it by a few.
MAX_ROOMS_PER_PROJECT = 30
# Newest files searched for a photo without a room (render source fallback).
_UNFILED_SCAN = 50


def _new_room_id() -> str:
    return uuid.uuid4().hex[:12]


def _empty_brief_patch(now: datetime | None = None) -> dict[str, Any]:
    """A chat clear: brief and summary emptied, and the room archived from now (`cleared_at`,
    services/room_archive.py), in the same write. Spec, photo estimate and files stay."""
    at = now if now is not None else utc_now()
    return {"brief": RoomBrief().model_dump(), "summary": None, "updated_at": at, "cleared_at": at}


def _room(data: dict[str, Any], private: dict[str, Any]) -> RoomSchema:
    return RoomSchema.model_validate({**data, **room_private.join(data, private)})


class RoomRepository:
    """Async Firestore access to rooms and to the room of each project file."""

    def _db(self) -> Any:
        return get_async_firestore_client()

    def _project(self, project_id: str) -> Any:
        return self._db().collection(PROJECTS).document(project_id)

    def _room_ref(self, project_id: str, room_id: str) -> Any:
        return self._project(project_id).collection(ROOMS).document(room_id)

    async def list_rooms(self, project_id: str) -> list[RoomSchema]:
        """Rooms in creation order (the order the client shows its chips in)."""
        project = self._project(project_id)
        rooms = [(doc.id, doc.to_dict()) async for doc in project.collection(ROOMS).order_by("created_at").stream()]
        private = await room_private.load_all(project) if rooms else {}
        return [_room(data, private.get(room_id, {})) for room_id, data in rooms]

    async def get_room(self, project_id: str, room_id: str) -> RoomSchema | None:
        found = await self.get_room_versioned(project_id, room_id)
        return found[0] if found is not None else None

    async def get_room_versioned(self, project_id: str, room_id: str) -> tuple[RoomSchema, datetime] | None:
        """The room and its document update time, for a write that must not
        overwrite a change made meanwhile (`update_brief`)."""
        room_ref = self._room_ref(project_id, room_id)
        snap = await room_ref.get()
        if not snap.exists:
            return None
        return _room(snap.to_dict(), await room_private.load(room_ref)), snap.update_time

    async def update_brief(
        self, project_id: str, room_id: str, *, brief: RoomBrief, summary: str | None, expected_update_time: datetime
    ) -> None:
        """Replace the room's brief and summary if the room is unchanged since
        `expected_update_time` (FailedPrecondition otherwise)."""
        await self._project(project_id).collection(ROOMS).document(room_id).update(
            {"brief": brief.model_dump(), "summary": summary, "updated_at": utc_now()},
            option=self._db().write_option(last_update_time=expected_update_time),
        )
        logger.info("[Rooms] Brief updated", extra={"room_id": room_id})

    async def reset_brief(self, project_id: str, room_id: str) -> bool:
        """Clear one room's brief and summary via partial update, leaving spec,
        photo estimate, metadata, and files untouched. Returns False when missing."""
        try:
            await self._project(project_id).collection(ROOMS).document(room_id).update(
                _empty_brief_patch()
            )
        except NotFound:
            return False
        logger.info("[Rooms] Brief reset", extra={"room_id": room_id})
        return True

    async def reset_all_briefs(self, project_id: str) -> int:
        """Clear brief and summary on every room of the project via batched partial updates."""
        now = utc_now()
        async with BatchWriter(self._db()) as writer:
            async for doc in self._project(project_id).collection(ROOMS).stream():
                await writer.update(doc.reference, _empty_brief_patch(now))
        logger.info("[Rooms] Briefs reset", extra={"rooms_reset": writer.written})
        return writer.written

    async def require_room(self, project_id: str, room_id: str) -> RoomSchema:
        """The room, or RoomNotFoundError (404)."""
        room = await self.get_room(project_id, room_id)
        if room is None:
            raise RoomNotFoundError(project_id, room_id)
        return room

    async def create_room(self, project_id: str, data: RoomCreate) -> RoomSchema:
        """New room with an empty brief; RoomLimitError (409) past MAX_ROOMS_PER_PROJECT.

        The first room of a project that already has files (created before
        rooms existed) comes with "Generale" holding them, as on a first listing.
        """
        await ensure_not_frozen(self._db(), project_id)
        rooms_ref = self._project(project_id).collection(ROOMS)
        count = (await rooms_ref.count().get())[0][0].value
        if count == 0 and await self._file_unfiled_media(project_id):
            await self._create_default_room(project_id)
            count = 1
        if count >= MAX_ROOMS_PER_PROJECT:
            raise RoomLimitError(project_id, MAX_ROOMS_PER_PROJECT)
        now = utc_now()
        room = RoomSchema(
            room_id=_new_room_id(), label=data.label, room_type=data.room_type, created_at=now, updated_at=now
        )
        await rooms_ref.document(room.room_id).set(room.model_dump())
        logger.info("[Rooms] Room created", extra={"room_id": room.room_id})
        return room

    async def update_room(self, project_id: str, room_id: str, data: RoomUpdate) -> RoomSchema:
        """Rename and/or retype a room; RoomNotFoundError (404) if it does not exist."""
        await ensure_not_frozen(self._db(), project_id)
        room = await self.require_room(project_id, room_id)
        changes: dict[str, Any] = data.model_dump(exclude_none=True)
        changes["updated_at"] = utc_now()
        await self._project(project_id).collection(ROOMS).document(room_id).update(changes)
        return room.model_copy(update=changes)

    async def update_photo_estimate(self, project_id: str, room_id: str, estimate: PhotoEstimate | None) -> None:
        """Store (None: clear) the measures estimated from the room's photos, leaving every
        other field alone; NotFound (a GoogleAPIError) if the room was deleted meanwhile."""
        db = self._db()
        room_ref = self._room_ref(project_id, room_id)
        stored = estimate.model_dump() if estimate is not None else None

        async def body(transaction: Any) -> None:
            snap = await room_ref.get(transaction=transaction)
            if not snap.exists:
                raise NotFound(f"room {room_id}")
            room_private.save(transaction, room_ref, snap.to_dict() or {}, {room_private.PHOTO_ESTIMATE_FIELD: stored})

        await transactions.run_transaction(db, body)

    async def ensure_default_room(self, project_id: str) -> RoomSchema:
        """The "Generale" room, created on first access, holding every file without a room.

        Idempotent and crash-safe: files are filed first, then the room is
        created with `create()` (a concurrent caller gets AlreadyExists and reads
        it). A crash in between leaves files pointing at a room the next call creates.
        Files uploaded later without a room stay unfiled until assigned.
        """
        assigned = await self._file_unfiled_media(project_id)
        room = await self._create_default_room(project_id)
        logger.info("[Rooms] Default room ready", extra={"files_assigned": assigned})
        return room

    async def _file_unfiled_media(self, project_id: str) -> int:
        """Put every file without a room in the default room (batched writes); how many."""
        async with BatchWriter(self._db()) as writer:
            async for doc in self._project(project_id).collection(FILES).stream():
                if not (doc.to_dict() or {}).get(FILE_ROOM_FIELD):
                    await writer.update(doc.reference, {FILE_ROOM_FIELD: DEFAULT_ROOM_ID})
        return writer.written

    async def _create_default_room(self, project_id: str) -> RoomSchema:
        now = utc_now()
        room = RoomSchema(
            room_id=DEFAULT_ROOM_ID, label=DEFAULT_ROOM_LABEL, room_type="altro", created_at=now, updated_at=now
        )
        try:
            await self._project(project_id).collection(ROOMS).document(DEFAULT_ROOM_ID).create(room.model_dump())
        except AlreadyExists:
            return await self.require_room(project_id, DEFAULT_ROOM_ID)
        return room

    async def files_for_room(
        self, project_id: str, room_id: str, *, file_type: str | None = None, limit: int | None = None
    ) -> list[dict[str, Any]]:
        """Files of a room, newest first, each with its document `id`."""
        query = self._project(project_id).collection(FILES).where(
            filter=FieldFilter(FILE_ROOM_FIELD, "==", room_id)
        )
        if file_type is not None:
            query = query.where(filter=FieldFilter("type", "==", file_type))
        query = query.order_by("uploadedAt", direction="DESCENDING")
        if limit is not None:
            query = query.limit(limit)
        return [{**(doc.to_dict() or {}), "id": doc.id} async for doc in query.stream()]

    async def list_files(self, project_id: str) -> list[dict[str, Any]]:
        """Every file of the project, each with its document `id` (unordered)."""
        return [
            {**(doc.to_dict() or {}), "id": doc.id}
            async for doc in self._project(project_id).collection(FILES).stream()
        ]

    async def photos_uploaded_after(self, project_id: str, moment: datetime) -> list[dict[str, Any]]:
        """The project's photos uploaded after `moment`, whatever their room (unordered)."""
        query = self._project(project_id).collection(FILES).where(filter=FieldFilter("uploadedAt", ">", moment))
        files = [{**(doc.to_dict() or {}), "id": doc.id} async for doc in query.stream()]
        return [f for f in files if f.get("type") == "image"]

    async def latest_room_photo(self, project_id: str, room_id: str) -> dict[str, Any] | None:
        """The newest photo uploaded for the room (renders are type "render", not "image")."""
        photos = await self.files_for_room(project_id, room_id, file_type="image", limit=1)
        return photos[0] if photos else None

    async def latest_unclassified_photo(self, project_id: str) -> dict[str, Any] | None:
        """The newest photo not classified in a named room: without a room, or in
        "Generale" (files from before rooms, uploads made with the default room
        active). It may show any room. Unfiled photos are looked for only among
        the newest `_UNFILED_SCAN` files (a missing field cannot be queried)."""
        generale = await self.latest_room_photo(project_id, DEFAULT_ROOM_ID)
        unfiled = None
        query = (
            self._project(project_id).collection(FILES)
            .order_by("uploadedAt", direction="DESCENDING").limit(_UNFILED_SCAN)
        )
        async for doc in query.stream():
            data = doc.to_dict() or {}
            if data.get("type") == "image" and not data.get(FILE_ROOM_FIELD):
                unfiled = {**data, "id": doc.id}
                break
        if generale is None or unfiled is None:
            return generale or unfiled
        newer_unfiled = (unfiled.get("uploadedAt") or 0) > (generale.get("uploadedAt") or 0)
        return unfiled if newer_unfiled else generale

    async def find_file_by_storage_path(self, project_id: str, storage_path: str) -> dict[str, Any] | None:
        """The `files` document of an object path (with its `id`), if registered."""
        query = (
            self._project(project_id).collection(FILES)
            .where(filter=FieldFilter("metadata.storage_path", "==", storage_path))
            .limit(1)
        )
        async for doc in query.stream():
            return {**(doc.to_dict() or {}), "id": doc.id}
        return None

    async def assign_file_to_room(self, project_id: str, file_id: str, room_id: str) -> None:
        """Move a project file to a room of the same project (404 if either is missing)."""
        await ensure_not_frozen(self._db(), project_id)
        await self.require_room(project_id, room_id)
        file_ref = self._project(project_id).collection(FILES).document(file_id)
        snap = await file_ref.get()
        if not snap.exists:
            raise ProjectFileNotFoundError(project_id, file_id)
        await file_ref.update({FILE_ROOM_FIELD: room_id})
        # Both rooms have other photos now: their photo estimates no longer hold (measured
        # again for the next quote). A render or a video is not measured.
        data = snap.to_dict() or {}
        previous = data.get(FILE_ROOM_FIELD)
        moved = data.get("type") == "image" and previous != room_id
        for changed in {room_id, previous} - {None} if moved else ():
            if await self.get_room(project_id, changed) is not None:
                await self.update_photo_estimate(project_id, changed, None)
        logger.info("[Rooms] File assigned", extra={"file_id": file_id, "room_id": room_id})


def get_room_repository() -> RoomRepository:
    return RoomRepository()
