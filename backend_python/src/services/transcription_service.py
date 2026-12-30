"""Async speech-to-text service backed by Vertex AI Gemini 3.5 Transcribe.

Privacy & GDPR invariants:
- Audio bytes live exclusively in RAM for the duration of the request (never persisted).
- Transcript text is NEVER logged in messages or structured ``extra`` fields.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

import httpx
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.genai import errors as genai_errors
from google.genai import types

from src.core.chat_timing import is_max_tokens, record_genai_usage
from src.core.config import settings
from src.core.exceptions import (
    AudioEmptyError,
    TranscriptionServiceError,
    TranscriptionTimeoutError,
)
from src.core.logger import get_logger
from src.core.models import (
    ModelRole,
    build_retry_options,
    get_max_output_tokens,
    get_model_id,
    get_transcribe_client,
)
from src.services.transcribe_vocabulary import get_transcribe_vocabulary

logger = get_logger(__name__)

_OVERALL_DEADLINE_BUFFER_SECONDS = 5.0


@dataclass(frozen=True)
class TranscriptionResult:
    """Normalized outcome of a single audio transcription request."""

    text: str
    duration_ms: int
    language: str


async def transcribe_audio(
    audio_bytes: bytes,
    mime_type: str,
    *,
    language: str = "it-IT",
) -> TranscriptionResult:
    """Transcribe an in-memory audio clip using ``ModelRole.TRANSCRIBE``.

    Args:
        audio_bytes: Raw validated audio bytes (non-empty).
        mime_type: Canonical validated audio MIME type (e.g. ``"audio/webm"``, ``"audio/mp4"``).
        language: BCP-47 language code for transcription (default ``"it-IT"``).

    Returns:
        ``TranscriptionResult`` with trimmed text (empty string if audio was silent).

    Raises:
        AudioEmptyError: If ``audio_bytes`` is empty.
        TranscriptionTimeoutError: If Vertex AI times out (504).
        TranscriptionServiceError: If Vertex AI returns an API/auth/transport error (502).
    """
    if not audio_bytes:
        raise AudioEmptyError()

    started_at = time.perf_counter()
    outcome = "error"
    transcript = ""
    model_id = get_model_id(ModelRole.TRANSCRIBE)
    retry_options = build_retry_options(ModelRole.TRANSCRIBE)
    timeout_ms = int(settings.TRANSCRIBE_TIMEOUT_SECONDS * 1000)
    overall_deadline = (
        settings.TRANSCRIBE_TIMEOUT_SECONDS * max(1, settings.TRANSCRIBE_RETRY_ATTEMPTS)
        + _OVERALL_DEADLINE_BUFFER_SECONDS
    )

    config = types.GenerateContentConfig(
        max_output_tokens=get_max_output_tokens(ModelRole.TRANSCRIBE),
        audio_transcription_config=types.AudioTranscriptionConfig(
            language_codes=[language],
            custom_vocabulary=list(get_transcribe_vocabulary()),
            mode=types.AudioTranscriptionConfigMode.SMART,
        ),
        http_options=types.HttpOptions(
            timeout=timeout_ms,
            retry_options=retry_options,
        ),
    )
    audio_part = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)

    try:
        client = get_transcribe_client()
        async with asyncio.timeout(overall_deadline):
            response = await client.aio.models.generate_content(
                model=model_id,
                contents=[audio_part],
                config=config,
            )
        record_genai_usage("transcription", model_id, (time.perf_counter() - started_at) * 1000, response)
        if is_max_tokens(response):
            outcome = "truncated"
            logger.warning(
                "[Transcribe] Vertex AI transcription truncated at max_output_tokens",
                extra={
                    "event": "voice_transcription_truncated",
                    "location": settings.TRANSCRIBE_LOCATION,
                },
            )
            raise TranscriptionServiceError()
        transcript = (response.text or "").strip()
        outcome = "ok" if transcript else "empty"
        latency_ms = max(0, round((time.perf_counter() - started_at) * 1000))
        return TranscriptionResult(text=transcript, duration_ms=latency_ms, language=language)
    except (TimeoutError, httpx.TimeoutException) as exc:
        outcome = "timeout"
        logger.warning(
            "[Transcribe] Vertex AI transcription timed out",
            extra={
                "event": "voice_transcription_timeout",
                "error_type": type(exc).__name__,
                "location": settings.TRANSCRIBE_LOCATION,
            },
        )
        raise TranscriptionTimeoutError() from exc
    except (genai_errors.APIError, GoogleAPIError, GoogleAuthError, httpx.HTTPError) as exc:
        outcome = "upstream_error"
        logger.error(
            "[Transcribe] Vertex AI transcription failed",
            extra={
                "event": "voice_transcription_error",
                "error_type": type(exc).__name__,
                "error_code": getattr(exc, "code", None),
                "location": settings.TRANSCRIBE_LOCATION,
            },
        )
        raise TranscriptionServiceError() from exc
    finally:
        latency_ms = max(0, round((time.perf_counter() - started_at) * 1000))
        logger.info(
            "voice_transcription",
            extra={
                "event": "voice_transcription",
                "mime_type": mime_type,
                "audio_bytes": len(audio_bytes),
                "location": settings.TRANSCRIBE_LOCATION,
                "latency_ms": latency_ms,
                "outcome": outcome,
                "has_text": bool(transcript),
            },
        )
