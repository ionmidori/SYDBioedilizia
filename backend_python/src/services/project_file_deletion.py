"""Verified, prefix-locked deletion of project files (GCS blob + Firestore doc).

Guarantees:
1. Only objects inside ``media_prefixes(session_id)`` in the app bucket
   (``user-uploads/{id}/``, ``projects/{id}/uploads/``, ``renders/{id}/``)
   can ever be deleted — never quote PDFs, avatars, portfolio, or another
   project's files, and never via path traversal or percent-encoding tricks.
2. **GCS-first, idempotent**: delete the underlying blob before removing the
   Firestore metadata document so a Storage outage (502) never orphans a blob
   that remains visible to ``iter_project_blobs`` / Admin Dossier. ``NotFound``
   is treated as already deleted (idempotent).
3. **Referential integrity**: after removing the Firestore file document, clear
   stale room ``photo_estimate`` / ``reference_photo_id`` (for images) and
   re-sync the project cover (clearing ``thumbnailUrl`` when no visual media
   remains).
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from firebase_admin import storage as fb_storage
from google.api_core.exceptions import GoogleAPIError, NotFound

from src.core.config import settings
from src.core.exceptions import ProjectFileNotFoundError, StorageDeleteError
from src.core.logger import get_logger
from src.db.projects.constants import FILE_ROOM_FIELD, FILES_PARENT_COLLECTION
from src.db.projects.media import sync_project_cover
from src.db.storage_paths import is_safe_id
from src.repositories.room_repository import get_room_repository
from src.utils.datetime_utils import utc_now
from src.utils.download import _parse_firebase_url, media_prefixes

logger = get_logger(__name__)

_ROOMS_SUBCOLLECTION = "rooms"


@dataclass(frozen=True)
class FileDeleteResult:
    """Outcome of deleting one project file and its backing GCS object."""

    file_id: str
    blob_path: str | None
    blob_deleted: bool
    already_gone: bool


def _validate_deletable_path(target_id: str, candidate: str) -> str | None:
    """Return ``candidate`` iff it is a clean, normalized object path inside ``media_prefixes(target_id)``."""
    if not candidate:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
        return None
    if "\\" in candidate or candidate.startswith("/") or candidate.endswith("/") or "//" in candidate:
        return None
    segments = candidate.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        return None

    allowed = media_prefixes(target_id)
    for prefix in allowed:
        if candidate.startswith(prefix) and len(candidate) > len(prefix):
            return candidate
    return None


def deletable_project_blob_path(target_id: str, file_data: Mapping[str, Any]) -> str | None:
    """Resolve and validate the GCS object path to delete for a project file, or None.

    Prefers ``metadata.storage_path`` and falls back to parsing ``url`` (legacy
    files uploaded before ``storage_path`` was persisted) only when the URL
    points to the application's configured bucket.
    """
    if not is_safe_id(target_id):
        return None

    meta = file_data.get("metadata")
    raw_storage_path = meta.get("storage_path") if isinstance(meta, Mapping) else None
    if isinstance(raw_storage_path, str) and raw_storage_path.strip():
        # Raw metadata.storage_path must never contain URL-encoded traversal sequences.
        if "%" not in raw_storage_path:
            validated = _validate_deletable_path(target_id, raw_storage_path)
            if validated is not None:
                return validated
        logger.warning("project_file_delete_rejected_unsafe_storage_path")
        return None

    raw_url = file_data.get("url")
    if isinstance(raw_url, str) and raw_url.strip():
        parsed = _parse_firebase_url(raw_url)
        expected_bucket = settings.FIREBASE_STORAGE_BUCKET or ""
        if parsed is not None:
            bucket_name, object_path = parsed
            if expected_bucket and bucket_name == expected_bucket:
                # Reject residual percent-encoding (double-encoded %252e%252e) after single unquote.
                if "%" not in object_path:
                    validated = _validate_deletable_path(target_id, object_path)
                    if validated is not None:
                        return validated
        logger.warning("project_file_delete_rejected_unsafe_url_path")
        return None

    return None


def _delete_blob_sync(blob_path: str) -> tuple[bool, bool]:
    """Delete one object from the app GCS bucket. Returns ``(deleted, already_gone)``."""
    try:
        fb_storage.bucket().blob(blob_path).delete()
        return True, False
    except NotFound:
        return False, True
    except (GoogleAPIError, OSError) as exc:
        logger.error("project_file_blob_delete_failed", extra={"error_type": type(exc).__name__})
        raise StorageDeleteError() from exc


async def _cleanup_room_references(db: Any, target_id: str, room_id: str, file_id: str) -> None:
    """Clear stale photo_estimate and reference_photo_id for a room after photo deletion."""
    room_repo = get_room_repository()
    room = await room_repo.get_room(target_id, room_id)
    if room is None:
        return

    try:
        await room_repo.update_photo_estimate(target_id, room_id, None)
    except NotFound:
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning("room_photo_estimate_clear_failed", extra={"room_id": room_id, "error_type": type(exc).__name__})

    if room.reference_photo_id == file_id:
        try:
            room_ref = (
                db.collection(FILES_PARENT_COLLECTION)
                .document(target_id)
                .collection(_ROOMS_SUBCOLLECTION)
                .document(room_id)
            )
            await room_ref.update({"reference_photo_id": None, "updated_at": utc_now()})
        except NotFound:
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "room_reference_photo_clear_failed",
                extra={"room_id": room_id, "error_type": type(exc).__name__},
            )


async def delete_project_file_and_blob(
    db: Any,
    project_ref: Any,
    *,
    session_id: str,
    file_id: str,
) -> FileDeleteResult:
    """Delete a project file's GCS blob first, then its Firestore doc, then refresh references."""
    file_ref = project_ref.collection("files").document(file_id)
    file_doc = await file_ref.get()
    if not file_doc.exists:
        raise ProjectFileNotFoundError(session_id, file_id)

    file_data = file_doc.to_dict() or {}
    blob_path = deletable_project_blob_path(session_id, file_data)

    blob_deleted = False
    already_gone = False
    if blob_path is not None:
        blob_deleted, already_gone = await asyncio.to_thread(_delete_blob_sync, blob_path)

    await file_ref.delete()

    # Best-effort referential integrity cleanup (the file itself is already gone).
    file_type = file_data.get("type")
    room_id = file_data.get(FILE_ROOM_FIELD)
    if file_type == "image" and isinstance(room_id, str) and room_id:
        await _cleanup_room_references(db, session_id, room_id, file_id)

    try:
        await sync_project_cover(session_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("project_cover_resync_failed", extra={"error_type": type(exc).__name__})

    return FileDeleteResult(
        file_id=file_id,
        blob_path=blob_path,
        blob_deleted=blob_deleted,
        already_gone=already_gone,
    )
