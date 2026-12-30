"""Push-to-talk voice dictation endpoint (``POST /api/transcribe``).

Security & privacy design:
- Requires verified Firebase ID token (registered users + anonymous guests).
- Protected by App Check middleware + ``charge_unattested`` (iPhone TIER_ACCOUNT fallback).
- Rate-limited via ``slowapi`` (20/min) and metered via atomic Firestore daily quota
  (10/day guest, 40/day registered, 100/day shared guest network limit per SYD-SEC-06).
- Enforces fast Content-Length rejection, binary Magic Bytes validation, and chunked RAM read.
- Audio lives only in memory (never written to Firebase Storage/Firestore) and transcript
  text is never logged.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile
from src.auth.jwt_handler import verify_token
from src.core.client_ip import request_guest_network_key
from src.core.config import settings
from src.core.exceptions import AudioEmptyError, AudioTooLargeError, AudioValidationError
from src.core.rate_limit import limiter
from src.middleware.app_check import charge_unattested
from src.schemas.internal import UserSession
from src.schemas.transcription import TranscriptionResponse
from src.services.transcription_service import transcribe_audio
from src.tools.quota import release_quota, reserve_quota
from src.utils.security import validate_audio_magic_bytes

router = APIRouter(prefix="/api", tags=["transcription"])

# Per-minute burst guard (in-memory per Cloud Run instance); real daily cap is
# enforced across instances in Firestore (`src/tools/quota.py`).
TRANSCRIBE_RATE_LIMIT = "20/minute"
_READ_CHUNK_BYTES = 256 * 1024  # 256 KiB


def _reject_oversized_audio(request: Request, max_bytes: int) -> None:
    """Fast-fail on declared Content-Length before touching Firestore quota.

    Allows 2x headroom for multipart framing; real byte limit is strictly enforced
    during chunked reading in ``_safe_read_audio``.
    """
    raw = request.headers.get("content-length")
    if not raw:
        return
    try:
        declared = int(raw)
    except ValueError:
        declared = -1
    if declared < 0:
        raise AudioValidationError(message="Header Content-Length non valido.")
    if declared > max_bytes * 2:
        raise AudioTooLargeError()


async def _safe_read_audio(file: UploadFile, max_bytes: int) -> bytes:
    """Read uploaded audio in bounded chunks into RAM, aborting immediately past ``max_bytes``."""
    buf = bytearray()
    while chunk := await file.read(_READ_CHUNK_BYTES):
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise AudioTooLargeError()
    if not buf:
        raise AudioEmptyError()
    return bytes(buf)


@router.post("/transcribe", response_model=TranscriptionResponse)
@limiter.limit(TRANSCRIBE_RATE_LIMIT)
async def transcribe_audio_endpoint(
    request: Request,
    file: UploadFile = File(...),
    user_session: UserSession = Depends(verify_token),
) -> TranscriptionResponse:
    """Transcribe a short push-to-talk audio recording into Italian text."""
    # iPhone App Check fallback: strong accounts without device attestation keep
    # working at a reduced per-minute rate (matching /chat/stream).
    charge_unattested(
        request,
        f"{transcribe_audio_endpoint.__module__}.{transcribe_audio_endpoint.__name__}",
        cost=settings.APP_CHECK_FALLBACK_CHAT_EXTRA_COST,
    )

    _reject_oversized_audio(request, settings.TRANSCRIBE_MAX_BYTES)

    reservation = await reserve_quota(
        user_session.uid,
        "transcribe_audio",
        is_anonymous=user_session.is_guest,
        network=request_guest_network_key(request),
    )

    try:
        validated_mime = await validate_audio_magic_bytes(file)
        audio_bytes = await _safe_read_audio(file, settings.TRANSCRIBE_MAX_BYTES)
        result = await transcribe_audio(audio_bytes, validated_mime)
        return TranscriptionResponse(
            text=result.text,
            duration_ms=result.duration_ms,
            language=result.language,
        )
    except BaseException:
        await release_quota(user_session.uid, "transcribe_audio", reservation)
        raise
    finally:
        await file.close()
