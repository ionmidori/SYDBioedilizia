"""
Media Upload Handler for Images and Videos.

This module provides endpoints for uploading media files:
- Images: Uploaded to Firebase Storage with signed URLs
- Videos: Uploaded to Firebase Storage; the model reads them by gs:// URI (Vertex AI)

**Security**: All uploaded files are validated using Magic Bytes to prevent
MIME type spoofing attacks (e.g., .exe files renamed to .jpg).
"""
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from firebase_admin import storage as fb_storage
from google.api_core.exceptions import NotFound
from pydantic import BaseModel
from src.auth.jwt_handler import verify_token
from src.core.client_ip import request_guest_network_key
from src.core.exceptions import DocumentRejectedError, DocumentTooLargeError, FileMetadataSaveError
from src.core.logger import get_logger
from src.core.media_policy import (
    DOCUMENT_MIME_EXTENSIONS,
    IMAGE_MIME_EXTENSIONS,
    MAX_DOCUMENT_SIZE,
    MAX_IMAGE_SIZE,
    MAX_VIDEO_SIZE,
    VIDEO_MIME_EXTENSIONS,
)
from src.core.rate_limit import limiter
from src.middleware.app_check import charge_unattested
from src.models.media import DocumentMediaAsset, ImageMediaAsset, MediaAsset, VideoMediaAsset
from src.repositories.conversation_repository import get_conversation_repository
from src.repositories.room_repository import get_room_repository
from src.schemas.internal import UserSession
from src.schemas.room import ROOM_ID_PATTERN
from src.services.audit import AuditAction, AuditResourceType, emit_audit_event
from src.services.model_armor.document_scan import ensure_pdf_is_safe
from src.services.signed_upload import (
    SignedUploadCompleteRequest,
    SignedUploadInitRequest,
    SignedUploadInitResponse,
    abort_signed_upload,
    complete_signed_upload,
    init_signed_upload,
)
from src.services.support_contact import with_contact
from src.tools.quota import release_quota, reserve_quota
from src.utils.image_limits import ensure_image_within_limit
from src.utils.security import (
    sanitize_filename,
    validate_document_magic_bytes,
    validate_image_magic_bytes,
    validate_video_magic_bytes,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/api/upload", tags=["upload"])

# Per caller (uid, see core/rate_limit.py): enough for a user picking many
# photos at once, a stop for scripts (SYD-SEC-02). Counted in each Cloud Run
# instance's memory, and only after FastAPI has read the multipart body: it
# protects Storage and Firestore, not ingress or the temp disk. The real cap is
# the daily quota in src/tools/quota.py (Firestore, shared by all instances).
UPLOAD_RATE_LIMIT = "20/minute"
VIDEO_UPLOAD_RATE_LIMIT = "5/minute"


class ImageUploadResponse(BaseModel):
    """Response model for image upload."""
    model_config = {"extra": "ignore"}
    public_url: str
    signed_url: str
    file_path: str
    mime_type: str
    size_bytes: int


CHUNK_SIZE = 1024 * 1024            # 1MB read chunks
# Resumable upload chunk (multiple of 256 KiB). Without it the GCS client
# buffers up to 100 MB per request.
STORAGE_UPLOAD_CHUNK = 8 * 1024 * 1024


# ── Declared body size (fast fail) ─────────────────────────────────────────

def _reject_oversized_body(request: Request, max_file_size: int) -> None:
    """Refuse early, on the declared Content-Length, a body clearly too big.

    Advisory only (the header can lie): `_safe_read_file` / the spooled size check
    enforce the real limit. The 2x allows for multipart framing and the form fields.
    A malformed header is the client's mistake: 400, not an unhandled ValueError.
    """
    raw = request.headers.get("content-length")
    if not raw:
        return
    try:
        declared = int(raw)
    except ValueError:
        declared = -1
    if declared < 0:
        raise HTTPException(status_code=400, detail="Invalid Content-Length header.")
    if declared > max_file_size * 2:
        raise HTTPException(status_code=413, detail="Request body too large.")


# ── Project checks ─────────────────────────────────────────────────────────

async def _check_target(session_id: str, room_id: str | None, user_session: UserSession) -> None:
    """The session is a project of this user (403) and the room one of its rooms (404).

    A registered user's chat id always comes from the backend (GET /api/me/chat
    creates the session), so a missing session is refused (404): uploads cannot
    fill folders no chat owns (SYD-SEC-02). A guest's id is chosen by the
    browser and the session is created by the first message, which may come
    after the first photo: for a guest a missing session is allowed, bounded by
    the guest quota and the rate limit.
    """
    # Validate session_id format (prevent path traversal / log injection)
    if not re.match(r'^[a-zA-Z0-9_-]+$', session_id) or len(session_id) > 128:
        raise HTTPException(status_code=422, detail="Invalid session_id format")

    # 🛡️ Ownership (security audit M1): never attach files to another user's project.
    # PermissionDenied reaches the global handler as a 403.
    await get_conversation_repository().assert_session_access(
        session_id, user_session.uid, require_existing=not user_session.is_guest
    )

    # RoomNotFoundError reaches the global handler as a 404.
    if room_id is not None:
        await get_room_repository().require_room(session_id, room_id)


def _too_large_refusal(media_kind: str, exc: HTTPException) -> Exception:
    """A PDF over the limit gets a refusal that says how to fix it and how to
    reach SYD (every PDF refusal does, SYD-SEC-08); anything else is unchanged."""
    if media_kind != "document" or exc.status_code != 413:
        return exc
    return DocumentTooLargeError(
        message=with_contact(
            f"Il PDF supera i {MAX_DOCUMENT_SIZE // 1_000_000} MB. Dividilo in più file più piccoli e riprova."
        )
    )


# ── Chunked File Reading (Memory Safety) ───────────────────────────────────

async def _safe_read_file(file: UploadFile, max_size: int) -> bytes:
    """Read file in chunks, rejecting payloads that exceed max_size.

    Prevents memory exhaustion from spoofed Content-Length headers
    by enforcing the limit during read, not just after.
    """
    buf = bytearray()
    while chunk := await file.read(CHUNK_SIZE):
        buf.extend(chunk)
        if len(buf) > max_size:
            raise HTTPException(
                status_code=413,
                detail=f"File too large. Maximum size is {max_size / 1024 / 1024:.0f}MB.",
            )
    return bytes(buf)


# ── Sync Firebase Operations (Thread Pool) ─────────────────────────────────

def _firebase_upload(
    file_path: str,
    content: bytes,
    content_type: str,
    safe_filename: str,
) -> tuple[str, str]:
    """Synchronous Firebase Storage upload — runs in threadpool to avoid blocking the event loop."""
    bucket = fb_storage.bucket()
    blob = bucket.blob(file_path)

    blob.upload_from_string(content, content_type=content_type)

    # Private cache: the object is NOT public, so only the bearer of a valid
    # signed URL may fetch it. "private" prevents shared/CDN caches from
    # retaining the (authenticated) response.
    blob.cache_control = "private, max-age=3600"
    disposition_mode = "attachment" if content_type == "application/pdf" else "inline"
    blob.content_disposition = f'{disposition_mode}; filename="{safe_filename}"'
    blob.patch()

    # 🔒 Security (H-2): do NOT call blob.make_public(). User uploads are
    # private interiors/PII (GDPR). Access is granted ONLY via short-lived
    # signed URLs; the gallery regenerates fresh signed URLs from the stored
    # storage_path on read (see src/tools/gallery.py).
    signed_url = blob.generate_signed_url(
        version="v4",
        expiration=timedelta(hours=1),
        method="GET",
    )

    return signed_url, signed_url


def _delete_blob_best_effort(file_path: str) -> None:
    """Best-effort rollback of a newly uploaded blob when Firestore metadata write fails."""
    try:
        fb_storage.bucket().blob(file_path).delete()
    except NotFound:
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning("upload_rollback_blob_delete_failed", extra={"error_type": type(exc).__name__})


def _spooled_size(file: UploadFile) -> int:
    """Byte size of the upload, read from its spooled temp file (no copy)."""
    stream = file.file
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    return size


def _firebase_upload_stream(
    file_path: str,
    file: UploadFile,
    content_type: str,
    safe_filename: str,
) -> tuple[str, str]:
    """Stream an upload to Firebase Storage in chunks — runs in threadpool.

    Returns (gs:// URI the model reads, short-lived signed URL for the preview).
    """
    bucket = fb_storage.bucket()
    blob = bucket.blob(file_path, chunk_size=STORAGE_UPLOAD_CHUNK)
    # Same privacy as images: private object, signed URLs only (H-2).
    blob.cache_control = "private, max-age=3600"
    blob.content_disposition = f'inline; filename="{safe_filename}"'
    file.file.seek(0)
    blob.upload_from_file(file.file, content_type=content_type)

    signed_url = blob.generate_signed_url(
        version="v4",
        expiration=timedelta(hours=1),
        method="GET",
    )
    return f"gs://{bucket.name}/{file_path}", signed_url


# ── Endpoints ──────────────────────────────────────────────────────────────

async def _validate_and_store(
    file: UploadFile,
    session_id: str,
    max_size: int,
    media_kind: Literal["image", "document"],
    default_filename: str,
    default_ext: str,
    validate_magic_bytes: Callable[[UploadFile], Awaitable[str]],
) -> tuple[str, str, bytes, str, str, str]:
    """Magic bytes, chunked read and the Storage upload of a buffered file.

    Returns ``(validated_mime, safe_filename, content, file_path, asset_id, signed_url)``.
    """
    # Magic Bytes Validation (before reading full body)
    validated_mime = await validate_magic_bytes(file)
    logger.info(f"{media_kind.capitalize()} Magic Bytes check passed: {validated_mime}")

    safe_filename = await sanitize_filename(file.filename or default_filename)

    # Chunked read with enforced size limit (memory safety)
    try:
        content = await _safe_read_file(file, max_size)
    except HTTPException as exc:
        raise _too_large_refusal(media_kind, exc) from exc

    # SYD-SEC-08: the model reads documents, so an injection hidden in one is
    # refused before it is stored (the caller gives the quota use back).
    if media_kind == "document":
        await ensure_pdf_is_safe(content)
    else:
        await run_in_threadpool(ensure_image_within_limit, content)

    # Unique storage path (extension derived strictly from validated MIME, never filename)
    asset_id = uuid.uuid4().hex
    ext = (
        DOCUMENT_MIME_EXTENSIONS.get(validated_mime, default_ext)
        if media_kind == "document"
        else IMAGE_MIME_EXTENSIONS.get(validated_mime, default_ext)
    )
    file_path = f"user-uploads/{session_id}/{asset_id}.{ext}"

    # Firebase upload in threadpool (non-blocking).
    # Both URLs are short-lived signed URLs (object stays private — H-2).
    signed_url, _ = await run_in_threadpool(
        _firebase_upload, file_path, content, validated_mime, safe_filename
    )
    return validated_mime, safe_filename, content, file_path, asset_id, signed_url


async def _store_buffered_upload(
    *,
    request: Request,
    file: UploadFile,
    session_id: str,
    room_id: str | None,
    user_session: UserSession,
    max_size: int,
    tool_name: str,
    media_kind: Literal["image", "document"],
    default_filename: str,
    default_ext: str,
    validate_magic_bytes: Callable[[UploadFile], Awaitable[str]],
) -> tuple[str, str, str, str, int, str]:
    """Validate ownership/quota/magic bytes, store buffered file in GCS, and persist metadata.

    Returns ``(asset_id, signed_url, safe_filename, validated_mime, file_size, file_path)``.
    """
    await _check_target(session_id, room_id, user_session)
    user_id = user_session.uid

    # 1. Early rejection via Content-Length header (fast fail, advisory only)
    try:
        _reject_oversized_body(request, max_size)
    except HTTPException as exc:
        raise _too_large_refusal(media_kind, exc) from exc

    # 2. Quota, counted now (atomic): uploads sent together cannot all pass on
    #    the same count. A denial is a 429/403/503 for the global exception
    #    handler; the use is given back if the file is not stored.
    reservation = await reserve_quota(
        user_id, tool_name, is_anonymous=user_session.is_guest, network=request_guest_network_key(request)
    )
    remaining = reservation.decision.remaining
    try:
        validated_mime, safe_filename, content, file_path, asset_id, signed_url = await _validate_and_store(
            file, session_id, max_size, media_kind, default_filename, default_ext, validate_magic_bytes
        )
    except DocumentRejectedError:
        # An attack found in the file keeps its quota use: refusals cost the
        # sender, so variants cannot be tried for free (SYD-SEC-08).
        raise
    except BaseException:
        await release_quota(user_id, tool_name, reservation)
        raise
    file_size = len(content)

    logger.info(
        f"{media_kind}_upload_stored",
        extra={
            "file_size_bytes": file_size,
            "mime_type": validated_mime,
            "user_id": user_id,
            "quota_remaining": remaining,
        },
    )

    # 3. Persist metadata to Firestore so uploaded assets appear in the gallery.
    # The gallery regenerates fresh signed URLs from storage_path on read, so
    # storing a (transient) signed URL here is acceptable. The document id is
    # the asset id: the file has one stable identity everywhere.
    repo = get_conversation_repository()
    saved_id = await repo.save_file_metadata(
        session_id,
        {
            "url": signed_url,
            "type": media_kind,
            "name": safe_filename,
            "size": file_size,
            "uploadedBy": user_id,
            "mimeType": validated_mime,
            "metadata": {"source": "user_upload", "storage_path": file_path},
        },
        file_id=asset_id,
        room_id=room_id,
    )
    if saved_id is None:
        await run_in_threadpool(_delete_blob_best_effort, file_path)
        await release_quota(user_id, tool_name, reservation)
        raise FileMetadataSaveError()

    emit_audit_event(
        action=AuditAction.FILE_UPLOAD,
        resource_type=AuditResourceType.FILE,
        resource_id=f"{session_id}/{asset_id}",
        user_id=user_id,
        metadata={
            "media_kind": media_kind,
            "mime_type": validated_mime,
            "size_bytes": file_size,
            "flow": "multipart",
        },
    )

    logger.info(
        f"{media_kind}_upload_completed",
        extra={
            "file_size_bytes": file_size,
            "mime_type": validated_mime,
            "user_id": user_id,
        },
    )

    return asset_id, signed_url, safe_filename, validated_mime, file_size, file_path


@router.post("/image", response_model=ImageMediaAsset)
@limiter.limit(UPLOAD_RATE_LIMIT)
async def upload_image(
    request: Request,
    file: UploadFile = File(...),
    session_id: str = Form(...),
    room_id: str | None = Form(None, pattern=ROOM_ID_PATTERN),
    user_session: UserSession = Depends(verify_token),
) -> ImageMediaAsset:
    """
    Upload an image to Firebase Storage.

    Args:
        file: Image file (jpeg, png, webp, gif)
        session_id: Chat session ID for organizing uploads
        room_id: Optional room of the project the photo belongs to
        user_session: JWT verified user session

    Returns:
        ImageMediaAsset with public URL and metadata

    Raises:
        HTTPException: If the file type or size is invalid.
        QuotaExceeded (429, Retry-After): the allowance is used up.
        QuotaUnavailableError (503, Retry-After): the quota store could not answer.
        Any other failure reaches the global handler as a logged 500.
    """
    charge_unattested(request, f"{upload_image.__module__}.{upload_image.__name__}", cost=2)
    asset_id, signed_url, safe_filename, validated_mime, file_size, file_path = await _store_buffered_upload(
        request=request,
        file=file,
        session_id=session_id,
        room_id=room_id,
        user_session=user_session,
        max_size=MAX_IMAGE_SIZE,
        tool_name="upload_image",
        media_kind="image",
        default_filename="upload.jpg",
        default_ext="jpg",
        validate_magic_bytes=validate_image_magic_bytes,
    )

    return ImageMediaAsset(
        id=asset_id,
        url=signed_url,
        filename=safe_filename,
        mime_type=validated_mime,
        size_bytes=file_size,
        file_path=file_path,
        signed_url=signed_url,
        room_id=room_id,
    )


@router.post("/document", response_model=DocumentMediaAsset)
@limiter.limit(UPLOAD_RATE_LIMIT)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    session_id: str = Form(...),
    room_id: str | None = Form(None, pattern=ROOM_ID_PATTERN),
    user_session: UserSession = Depends(verify_token),
) -> DocumentMediaAsset:
    """Upload a PDF document to Firebase Storage after magic-bytes validation."""
    charge_unattested(request, f"{upload_document.__module__}.{upload_document.__name__}", cost=2)
    asset_id, signed_url, safe_filename, validated_mime, file_size, file_path = await _store_buffered_upload(
        request=request,
        file=file,
        session_id=session_id,
        room_id=room_id,
        user_session=user_session,
        max_size=MAX_DOCUMENT_SIZE,
        tool_name="upload_document",
        media_kind="document",
        default_filename="document.pdf",
        default_ext="pdf",
        validate_magic_bytes=validate_document_magic_bytes,
    )

    return DocumentMediaAsset(
        id=asset_id,
        url=signed_url,
        filename=safe_filename,
        mime_type=validated_mime,
        size_bytes=file_size,
        file_path=file_path,
        signed_url=signed_url,
        room_id=room_id,
    )


@router.post("/video", response_model=VideoMediaAsset)
@limiter.limit(VIDEO_UPLOAD_RATE_LIMIT)
async def upload_video(
    request: Request,
    file: UploadFile = File(...),
    session_id: str = Form(...),
    room_id: str | None = Form(None, pattern=ROOM_ID_PATTERN),
    user_session: UserSession = Depends(verify_token),
) -> VideoMediaAsset:
    """
    Upload a video to Firebase Storage for native multimodal processing.

    The model reads it from Storage by reference (gs:// URI on Vertex AI): no
    Gemini File API, no AI Studio key.

    Args:
        file: Video file (mp4, mov, webm)
        session_id: Chat session ID (= project id) that owns the upload
        room_id: Optional room of the project the video belongs to
        user_session: JWT verified user session

    Returns:
        VideoMediaAsset with the gs:// URI (`file_uri`) and a signed preview URL

    Raises:
        HTTPException: If the file type or size is invalid.
        QuotaExceeded (429, Retry-After): the allowance is used up.
        QuotaUnavailableError (503, Retry-After): the quota store could not answer.
        Any other failure reaches the global handler as a logged 500.
    """
    charge_unattested(request, f"{upload_video.__module__}.{upload_video.__name__}", cost=2)
    await _check_target(session_id, room_id, user_session)

    # 1. Early rejection via Content-Length header (fast fail, advisory only)
    _reject_oversized_body(request, MAX_VIDEO_SIZE)

    user_id = user_session.uid

    # 2. Quota, counted now (atomic, see _store_buffered_upload); given back
    #    if the video is not stored.
    reservation = await reserve_quota(
        user_id, "upload_video", is_anonymous=user_session.is_guest, network=request_guest_network_key(request)
    )
    try:
        # 3. Magic Bytes Validation
        detected_mime = await validate_video_magic_bytes(file)
        logger.info(f"Video Magic Bytes check passed: {detected_mime}")

        safe_filename = await sanitize_filename(file.filename or "upload.mp4")

        # 4. Size from the spooled temp file Starlette already wrote: no copy of
        #    the body in memory (the File API path held it twice, ~200 MB).
        file_size = await run_in_threadpool(_spooled_size, file)
        if file_size > MAX_VIDEO_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"File too large. Maximum size is {MAX_VIDEO_SIZE / 1024 / 1024:.0f}MB.",
            )

        # 5. Stream to Storage (resumable upload, fixed-size chunks)
        asset_id = uuid.uuid4().hex
        ext = VIDEO_MIME_EXTENSIONS.get(detected_mime, "mp4")
        file_path = f"user-uploads/{session_id}/{asset_id}.{ext}"
        gs_uri, signed_url = await run_in_threadpool(
            _firebase_upload_stream, file_path, file, detected_mime, safe_filename
        )
    except BaseException:
        await release_quota(user_id, "upload_video", reservation)
        raise

    # 6. Register the video in the project files, like photos (gallery, rooms).
    saved_id = await get_conversation_repository().save_file_metadata(session_id, {
        "url": signed_url,
        "type": "video",
        "name": safe_filename,
        "size": file_size,
        "uploadedBy": user_id,
        "mimeType": detected_mime,
        "metadata": {"source": "user_upload", "storage_path": file_path},
    }, file_id=asset_id, room_id=room_id)
    if saved_id is None:
        await run_in_threadpool(_delete_blob_best_effort, file_path)
        await release_quota(user_id, "upload_video", reservation)
        raise FileMetadataSaveError()

    emit_audit_event(
        action=AuditAction.FILE_UPLOAD,
        resource_type=AuditResourceType.FILE,
        resource_id=f"{session_id}/{asset_id}",
        user_id=user_id,
        metadata={
            "media_kind": "video",
            "mime_type": detected_mime,
            "size_bytes": file_size,
            "flow": "multipart",
        },
    )

    logger.info(
        "video_upload_completed",
        extra={"file_size_bytes": file_size, "mime_type": detected_mime},
    )

    return VideoMediaAsset(
        id=asset_id,
        url=signed_url,
        filename=safe_filename,
        mime_type=detected_mime,
        size_bytes=file_size,
        file_uri=gs_uri,
        file_path=file_path,
        room_id=room_id,
    )


# ── Resumable Large-File Upload (D1-B, quarantined upload-staging/) ─────────

@router.post("/signed/init", response_model=SignedUploadInitResponse)
@limiter.limit(UPLOAD_RATE_LIMIT)
async def signed_upload_init(
    request: Request,
    body: SignedUploadInitRequest,
    user_session: UserSession = Depends(verify_token),
) -> SignedUploadInitResponse:
    """Open a quarantined GCS resumable upload session for large files/videos."""
    charge_unattested(request, f"{signed_upload_init.__module__}.{signed_upload_init.__name__}", cost=2)
    return await init_signed_upload(
        request=request,
        body=body,
        user_session=user_session,
        check_target=_check_target,
    )


@router.post("/signed/complete", response_model=MediaAsset)
@limiter.limit(UPLOAD_RATE_LIMIT)
async def signed_upload_complete(
    request: Request,
    body: SignedUploadCompleteRequest,
    user_session: UserSession = Depends(verify_token),
) -> MediaAsset:
    """Validate a staged upload and promote it into the project's media storage."""
    return await complete_signed_upload(
        body=body,
        user_session=user_session,
        check_target=_check_target,
    )


@router.post("/signed/abort", status_code=204)
@limiter.limit(UPLOAD_RATE_LIMIT)
async def signed_upload_abort(
    request: Request,
    body: SignedUploadCompleteRequest,
    user_session: UserSession = Depends(verify_token),
) -> Response:
    """Cancel a pending staged upload, remove any staging object, and release quota."""
    await abort_signed_upload(
        body=body,
        user_session=user_session,
        check_target=_check_target,
    )
    return Response(status_code=204)
