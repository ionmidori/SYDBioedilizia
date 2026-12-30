"""Quarantined direct-to-GCS resumable upload flow (D1-B).

Large files (> 4 MiB) and videos bypass the Vercel proxy (4.5 MB cap) and
Cloud Run HTTP/1.1 ingress (32 MiB cap) by uploading directly to a quarantined
GCS staging object via a server-minted resumable upload session:

1. ``POST /api/upload/signed/init`` validates ownership/freeze/room/MIME/size,
   reserves daily quota atomically, creates a GCS resumable upload session
   pinned to exact ``size`` + ``content_type`` + validated ``origin`` under
   ``upload-staging/{chat_id}/{upload_id}.{ext}``, and persists a short-lived
   pending record in Firestore.
2. Browser streams bytes directly to GCS (``PUT upload_url``).
3. ``POST /api/upload/signed/complete`` claims the pending record atomically,
   verifies the staging blob size + magic bytes (+ Pillow pixel limit for
   images, pypdf + Model Armor for PDFs; range-read 2048 B only for videos),
   promotes the object server-side via ``copy_blob`` into
   ``user-uploads/{chat_id}/{upload_id}.{ext}``, deletes staging, persists
   Firestore metadata, and emits an audit event.

``upload-staging/`` is excluded from ``media_prefixes()``,
``session_storage_prefixes()``, and ``storage.rules``, so unverified bytes can
never be read by the client, the dossier, or the AI model.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from firebase_admin import storage as fb_storage
from google.api_core.exceptions import NotFound
from pydantic import BaseModel, ConfigDict, Field

from src.core.client_ip import request_guest_network_key
from src.core.config import settings
from src.core.exceptions import (
    DocumentRejectedError,
    DocumentTooLargeError,
    FileMetadataSaveError,
    UploadSessionExpiredError,
    UploadSessionNotFoundError,
)
from src.core.logger import get_logger
from src.core.media_policy import (
    DOCUMENT_MIME_EXTENSIONS,
    IMAGE_MIME_EXTENSIONS,
    MAX_DOCUMENT_SIZE,
    MAX_IMAGE_SIZE,
    MAX_VIDEO_SIZE,
    SIGNED_UPLOAD_TTL_SECONDS,
    VIDEO_MIME_EXTENSIONS,
)
from src.db import transactions
from src.db.firebase_client import get_async_firestore_client
from src.db.projects.constants import FILES_PARENT_COLLECTION
from src.models.media import DocumentMediaAsset, ImageMediaAsset, MediaAsset, VideoMediaAsset
from src.repositories.conversation_repository import get_conversation_repository
from src.repositories.room_repository import get_room_repository
from src.schemas.internal import UserSession
from src.schemas.room import ROOM_ID_PATTERN
from src.services.audit import AuditAction, AuditResourceType, emit_audit_event
from src.services.model_armor.document_scan import ensure_pdf_is_safe
from src.services.support_contact import with_contact
from src.tools.quota import QuotaDecision, QuotaReservation, release_quota, reserve_quota
from src.utils.datetime_utils import utc_now
from src.utils.image_limits import ensure_image_within_limit
from src.utils.security import (
    normalize_mime_type,
    sanitize_filename,
    validate_document_header_bytes,
    validate_image_header_bytes,
    validate_video_header_bytes,
)

logger = get_logger(__name__)

STAGING_PREFIX = "upload-staging"
_PRIVATE_SUBCOLLECTION = "private_data"
_PENDING_DOC_PREFIX = "pending_upload_"
_PENDING_TTL_HOURS = 24
_VIDEO_HEADER_RANGE_END = 2047  # 2048 bytes (inclusive end)

# Exact production origin + owned Vercel preview hosts (matches main.py SYD-SEC-11).
_PRODUCTION_UPLOAD_ORIGINS = frozenset({"https://sydbioedilizia.vercel.app"})
_DEV_UPLOAD_ORIGINS = frozenset({"http://localhost:3000", "http://127.0.0.1:3000"})
_VERCEL_PREVIEW_ORIGIN_RE = re.compile(r"^https://[a-z0-9-]+-ionmidoris-projects\.vercel\.app$")
_UPLOAD_ID_RE = re.compile(r"^[a-f0-9]{32}$")

MediaKind = Literal["image", "document", "video"]

_KIND_CONFIG: dict[str, tuple[int, str, str, dict[str, str], dict[str, str]]] = {
    "image": (
        MAX_IMAGE_SIZE,
        "upload_image",
        "upload.jpg",
        IMAGE_MIME_EXTENSIONS,
        {"image/jpg": "image/jpeg"},
    ),
    "document": (
        MAX_DOCUMENT_SIZE,
        "upload_document",
        "document.pdf",
        DOCUMENT_MIME_EXTENSIONS,
        {},
    ),
    "video": (
        MAX_VIDEO_SIZE,
        "upload_video",
        "upload.mp4",
        VIDEO_MIME_EXTENSIONS,
        {"video/x-m4v": "video/mp4"},
    ),
}


# ── Golden Sync Schemas (web_client/types/media.ts) ──────────────────────────

class SignedUploadInitRequest(BaseModel):
    """Request to open a quarantined GCS resumable upload session."""
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., min_length=1, max_length=128)
    room_id: str | None = Field(default=None, pattern=ROOM_ID_PATTERN)
    media_kind: MediaKind
    filename: str = Field(..., min_length=1, max_length=255)
    mime_type: str = Field(..., min_length=1, max_length=128)
    size_bytes: int = Field(..., ge=1)


class SignedUploadInitResponse(BaseModel):
    """Server-minted GCS resumable upload session for direct browser PUT."""
    model_config = ConfigDict(extra="forbid")

    upload_id: str
    upload_url: str
    content_type: str
    expires_at: datetime


class SignedUploadCompleteRequest(BaseModel):
    """Request to validate and promote (or abort) a staged upload."""
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., min_length=1, max_length=128)
    upload_id: str = Field(..., pattern=r"^[a-f0-9]{32}$")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _canonicalize_init_mime(media_kind: MediaKind, raw_mime: str) -> tuple[str, str]:
    """Return ``(canonical_mime, extension)`` or raise 400 for disallowed MIME."""
    _, _, _, ext_map, aliases = _KIND_CONFIG[media_kind]
    normalized = normalize_mime_type(raw_mime)
    canonical = aliases.get(normalized, normalized)
    ext = ext_map.get(canonical)
    if ext is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported Content-Type '{normalized or 'missing'}' for {media_kind} upload.",
        )
    return canonical, ext


def _resolve_upload_origin(request: Request) -> str | None:
    """Return the caller's Origin if it is an allowed app origin, else None."""
    raw = request.headers.get("origin")
    if not raw:
        referer = request.headers.get("referer")
        if referer:
            parsed = urlparse(referer)
            if parsed.scheme in ("http", "https") and parsed.netloc:
                raw = f"{parsed.scheme}://{parsed.netloc}"
    if not raw:
        return None
    candidate = raw.strip().rstrip("/")
    if candidate in _PRODUCTION_UPLOAD_ORIGINS:
        return candidate
    if settings.ENV == "development" and candidate in _DEV_UPLOAD_ORIGINS:
        return candidate
    if _VERCEL_PREVIEW_ORIGIN_RE.fullmatch(candidate):
        return candidate
    return None


def _content_disposition(media_kind: MediaKind, safe_filename: str) -> str:
    mode = "attachment" if media_kind == "document" else "inline"
    return f'{mode}; filename="{safe_filename}"'


def _as_utc(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if value is not None and hasattr(value, "timestamp"):
        return datetime.fromtimestamp(value.timestamp(), tz=UTC)  # type: ignore[attr-defined]
    return None


def _serialize_reservation(reservation: QuotaReservation) -> dict[str, Any]:
    return {
        "window_start": reservation.window_start,
        "weekly_window_start": reservation.weekly_window_start,
        "network_doc_id": reservation.network_doc_id,
        "network_window_start": reservation.network_window_start,
    }


def _deserialize_reservation(data: dict[str, Any] | None) -> QuotaReservation:
    raw = data or {}
    return QuotaReservation(
        decision=QuotaDecision(True, 0, utc_now()),
        window_start=_as_utc(raw.get("window_start")),
        weekly_window_start=_as_utc(raw.get("weekly_window_start")),
        network_doc_id=raw.get("network_doc_id") if isinstance(raw.get("network_doc_id"), str) else None,
        network_window_start=_as_utc(raw.get("network_window_start")),
    )


def _pending_doc_ref(db: Any, target_id: str, upload_id: str) -> Any:
    return (
        db.collection(FILES_PARENT_COLLECTION)
        .document(target_id)
        .collection(_PRIVATE_SUBCOLLECTION)
        .document(f"{_PENDING_DOC_PREFIX}{upload_id}")
    )


# ── Sync GCS operations (offloaded to threadpool) ────────────────────────────

def _create_resumable_session_sync(
    staging_path: str, content_type: str, size_bytes: int, origin: str | None
) -> str:
    bucket = fb_storage.bucket()
    blob = bucket.blob(staging_path)
    session_url = blob.create_resumable_upload_session(
        content_type=content_type,
        size=size_bytes,
        origin=origin,
    )
    if not isinstance(session_url, str) or not session_url:
        raise RuntimeError("GCS did not return a resumable upload session URL")
    return session_url


def _delete_blob_best_effort_sync(blob_path: str) -> None:
    try:
        fb_storage.bucket().blob(blob_path).delete()
    except NotFound:
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning("staging_blob_cleanup_failed", extra={"error_type": type(exc).__name__})


def _read_staging_blob_sync(
    staging_path: str, *, expected_size: int, max_size: int, header_only: bool
) -> tuple[bytes, int, int | None]:
    """Verify staged object exists with expected exact size and read header or full bytes."""
    bucket = fb_storage.bucket()
    blob = bucket.get_blob(staging_path)
    if blob is None:
        raise HTTPException(
            status_code=400,
            detail="Uploaded file not found. Please retry the upload.",
        )
    actual_size = blob.size
    if actual_size is None or actual_size <= 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if actual_size > max_size:
        raise HTTPException(
            status_code=413,
            detail=f"File too large. Maximum size is {max_size / 1024 / 1024:.0f}MB.",
        )
    if actual_size != expected_size:
        raise HTTPException(
            status_code=400,
            detail="Uploaded file size does not match the initialized upload session.",
        )

    if header_only:
        end = min(_VIDEO_HEADER_RANGE_END, actual_size - 1)
        data = blob.download_as_bytes(
            start=0,
            end=end,
            raw_download=True,
            if_generation_match=blob.generation,
        )
    else:
        data = blob.download_as_bytes(
            raw_download=True,
            if_generation_match=blob.generation,
        )
    return data, actual_size, blob.generation


def _promote_staging_blob_sync(
    staging_path: str,
    final_path: str,
    *,
    content_type: str,
    content_disposition: str,
    source_generation: int | None,
) -> tuple[str, str]:
    """Copy verified object from upload-staging/ to user-uploads/, sign read URL, delete staging."""
    bucket = fb_storage.bucket()
    source = bucket.blob(staging_path)
    copied = bucket.copy_blob(
        source,
        bucket,
        final_path,
        source_generation=source_generation,
    )
    copied.content_type = content_type
    copied.cache_control = "private, max-age=3600"
    copied.content_disposition = content_disposition
    copied.patch()

    signed_url = copied.generate_signed_url(
        version="v4",
        expiration=timedelta(hours=1),
        method="GET",
    )

    try:
        source.delete()
    except NotFound:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.warning("staging_blob_post_promote_delete_failed", extra={"error_type": type(exc).__name__})

    return f"gs://{bucket.name}/{final_path}", signed_url


# ── Service Entrypoints ──────────────────────────────────────────────────────

async def init_signed_upload(
    *,
    request: Request,
    body: SignedUploadInitRequest,
    user_session: UserSession,
    check_target: Any,
) -> SignedUploadInitResponse:
    """Validate request, reserve quota, and mint a quarantined resumable upload URL."""
    target_id = body.session_id
    await check_target(target_id, body.room_id, user_session)

    max_size, tool_name, default_filename, _, _ = _KIND_CONFIG[body.media_kind]
    canonical_mime, ext = _canonicalize_init_mime(body.media_kind, body.mime_type)

    if body.size_bytes > max_size:
        if body.media_kind == "document":
            raise DocumentTooLargeError(
                message=with_contact(
                    f"Il PDF supera i {MAX_DOCUMENT_SIZE // 1_000_000} MB. Dividilo in più file più piccoli e riprova."
                )
            )
        raise HTTPException(
            status_code=413,
            detail=f"File too large. Maximum size is {max_size / 1024 / 1024:.0f}MB.",
        )

    safe_filename = await sanitize_filename(body.filename or default_filename)
    origin = _resolve_upload_origin(request)
    upload_id = uuid.uuid4().hex
    staging_path = f"{STAGING_PREFIX}/{target_id}/{upload_id}.{ext}"

    reservation = await reserve_quota(
        user_session.uid,
        tool_name,
        is_anonymous=user_session.is_guest,
        network=request_guest_network_key(request),
    )

    now = utc_now()
    expires_at = now + timedelta(seconds=SIGNED_UPLOAD_TTL_SECONDS)

    try:
        upload_url = await run_in_threadpool(
            _create_resumable_session_sync,
            staging_path,
            canonical_mime,
            body.size_bytes,
            origin,
        )
        db = get_async_firestore_client()
        pending_ref = _pending_doc_ref(db, target_id, upload_id)
        await pending_ref.set({
            "upload_id": upload_id,
            "uid": user_session.uid,
            "target_id": target_id,
            "room_id": body.room_id,
            "media_kind": body.media_kind,
            "tool_name": tool_name,
            "filename": safe_filename,
            "mime_type": canonical_mime,
            "size_bytes": body.size_bytes,
            "staging_path": staging_path,
            "status": "pending",
            "created_at": now,
            "expires_at": expires_at,
            "expireAt": now + timedelta(hours=_PENDING_TTL_HOURS),
            "quota_reservation": _serialize_reservation(reservation),
        })
    except BaseException:
        await release_quota(user_session.uid, tool_name, reservation)
        raise

    logger.info(
        "signed_upload_initialized",
        extra={
            "media_kind": body.media_kind,
            "mime_type": canonical_mime,
            "size_bytes": body.size_bytes,
        },
    )

    return SignedUploadInitResponse(
        upload_id=upload_id,
        upload_url=upload_url,
        content_type=canonical_mime,
        expires_at=expires_at,
    )


async def _claim_pending_upload(
    db: Any, target_id: str, upload_id: str, uid: str
) -> dict[str, Any]:
    """Atomically claim a pending upload doc (status pending -> completing)."""
    if not _UPLOAD_ID_RE.fullmatch(upload_id):
        raise UploadSessionNotFoundError()
    ref = _pending_doc_ref(db, target_id, upload_id)

    async def _claim(transaction: Any) -> dict[str, Any] | None:
        snap = await ref.get(transaction=transaction)
        if not snap.exists:
            return None
        data = snap.to_dict() or {}
        if data.get("uid") != uid or data.get("target_id") != target_id:
            return None
        if data.get("status") != "pending":
            return None
        transaction.update(ref, {"status": "completing"})
        return data

    claimed = await transactions.run_transaction(db, _claim)
    if claimed is None:
        raise UploadSessionNotFoundError()
    return claimed


async def _delete_pending_best_effort(db: Any, target_id: str, upload_id: str) -> None:
    try:
        await _pending_doc_ref(db, target_id, upload_id).delete()
    except Exception as exc:  # noqa: BLE001
        logger.warning("pending_upload_cleanup_failed", extra={"error_type": type(exc).__name__})


async def complete_signed_upload(
    *,
    body: SignedUploadCompleteRequest,
    user_session: UserSession,
    check_target: Any,
) -> MediaAsset:
    """Validate staged blob, promote to user-uploads/, and persist Firestore metadata."""
    target_id = body.session_id
    await check_target(target_id, None, user_session)

    db = get_async_firestore_client()
    pending = await _claim_pending_upload(db, target_id, body.upload_id, user_session.uid)

    media_kind: MediaKind = pending["media_kind"]
    tool_name: str = pending["tool_name"]
    staging_path: str = pending["staging_path"]
    safe_filename: str = pending["filename"]
    declared_mime: str = pending["mime_type"]
    expected_size: int = int(pending["size_bytes"])
    room_id: str | None = pending.get("room_id")
    reservation = _deserialize_reservation(pending.get("quota_reservation"))
    max_size, _, _, ext_map, _ = _KIND_CONFIG[media_kind]

    expires_at = _as_utc(pending.get("expires_at"))
    if expires_at is None or utc_now() > expires_at:
        await asyncio.to_thread(_delete_blob_best_effort_sync, staging_path)
        await _delete_pending_best_effort(db, target_id, body.upload_id)
        await release_quota(user_session.uid, tool_name, reservation)
        raise UploadSessionExpiredError()

    if room_id is not None:
        try:
            await get_room_repository().require_room(target_id, room_id)
        except BaseException:
            await asyncio.to_thread(_delete_blob_best_effort_sync, staging_path)
            await _delete_pending_best_effort(db, target_id, body.upload_id)
            await release_quota(user_session.uid, tool_name, reservation)
            raise

    final_path: str | None = None
    try:
        try:
            payload, actual_size, generation = await run_in_threadpool(
                _read_staging_blob_sync,
                staging_path,
                expected_size=expected_size,
                max_size=max_size,
                header_only=(media_kind == "video"),
            )
        except HTTPException as exc:
            if media_kind == "document" and exc.status_code == 413:
                raise DocumentTooLargeError(
                    message=with_contact(
                        f"Il PDF supera i {MAX_DOCUMENT_SIZE // 1_000_000} MB. Dividilo in più file più piccoli e riprova."
                    )
                ) from exc
            raise

        if media_kind == "video":
            validated_mime = validate_video_header_bytes(payload, declared_mime)
        elif media_kind == "document":
            validated_mime = validate_document_header_bytes(payload[:16], declared_mime)
            await ensure_pdf_is_safe(payload)
        else:
            validated_mime = validate_image_header_bytes(payload[:16], declared_mime)
            await run_in_threadpool(ensure_image_within_limit, payload)

        ext = ext_map[validated_mime]
        final_path = f"user-uploads/{target_id}/{body.upload_id}.{ext}"
        disposition = _content_disposition(media_kind, safe_filename)
        gs_uri, signed_url = await run_in_threadpool(
            _promote_staging_blob_sync,
            staging_path,
            final_path,
            content_type=validated_mime,
            content_disposition=disposition,
            source_generation=generation,
        )
    except DocumentRejectedError:
        # SYD-SEC-08: keep quota consumed when an attack or active PDF content is detected.
        await asyncio.to_thread(_delete_blob_best_effort_sync, staging_path)
        await _delete_pending_best_effort(db, target_id, body.upload_id)
        raise
    except BaseException:
        if final_path is not None:
            await asyncio.to_thread(_delete_blob_best_effort_sync, final_path)
        await asyncio.to_thread(_delete_blob_best_effort_sync, staging_path)
        await _delete_pending_best_effort(db, target_id, body.upload_id)
        await release_quota(user_session.uid, tool_name, reservation)
        raise

    saved_id = await get_conversation_repository().save_file_metadata(
        target_id,
        {
            "url": signed_url,
            "type": media_kind,
            "name": safe_filename,
            "size": actual_size,
            "uploadedBy": user_session.uid,
            "mimeType": validated_mime,
            "metadata": {"source": "user_upload", "storage_path": final_path},
        },
        file_id=body.upload_id,
        room_id=room_id,
    )
    if saved_id is None:
        await asyncio.to_thread(_delete_blob_best_effort_sync, final_path)
        await _delete_pending_best_effort(db, target_id, body.upload_id)
        await release_quota(user_session.uid, tool_name, reservation)
        raise FileMetadataSaveError()

    await _delete_pending_best_effort(db, target_id, body.upload_id)

    emit_audit_event(
        action=AuditAction.FILE_UPLOAD,
        resource_type=AuditResourceType.FILE,
        resource_id=f"{target_id}/{body.upload_id}",
        user_id=user_session.uid,
        metadata={
            "media_kind": media_kind,
            "mime_type": validated_mime,
            "size_bytes": actual_size,
            "flow": "signed_resumable",
        },
    )

    logger.info(
        "signed_upload_completed",
        extra={
            "media_kind": media_kind,
            "mime_type": validated_mime,
            "size_bytes": actual_size,
        },
    )

    if media_kind == "video":
        return VideoMediaAsset(
            id=body.upload_id,
            url=signed_url,
            filename=safe_filename,
            mime_type=validated_mime,
            size_bytes=actual_size,
            file_uri=gs_uri,
            file_path=final_path,
            room_id=room_id,
        )
    if media_kind == "document":
        return DocumentMediaAsset(
            id=body.upload_id,
            url=signed_url,
            filename=safe_filename,
            mime_type=validated_mime,
            size_bytes=actual_size,
            file_path=final_path,
            signed_url=signed_url,
            room_id=room_id,
        )
    return ImageMediaAsset(
        id=body.upload_id,
        url=signed_url,
        filename=safe_filename,
        mime_type=validated_mime,
        size_bytes=actual_size,
        file_path=final_path,
        signed_url=signed_url,
        room_id=room_id,
    )


async def abort_signed_upload(
    *,
    body: SignedUploadCompleteRequest,
    user_session: UserSession,
    check_target: Any,
) -> None:
    """Cancel a pending resumable upload, delete any staged bytes, and release quota."""
    target_id = body.session_id
    await check_target(target_id, None, user_session)

    db = get_async_firestore_client()
    try:
        pending = await _claim_pending_upload(db, target_id, body.upload_id, user_session.uid)
    except UploadSessionNotFoundError:
        # Idempotent abort: already completed, aborted, or expired.
        return

    staging_path: str = pending["staging_path"]
    tool_name: str = pending["tool_name"]
    reservation = _deserialize_reservation(pending.get("quota_reservation"))

    await asyncio.to_thread(_delete_blob_best_effort_sync, staging_path)
    await _delete_pending_best_effort(db, target_id, body.upload_id)
    await release_quota(user_session.uid, tool_name, reservation)

    logger.info("signed_upload_aborted", extra={"media_kind": pending.get("media_kind")})
