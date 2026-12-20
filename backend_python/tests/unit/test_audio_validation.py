"""Unit tests for audio media policy, magic-bytes validation, STT exceptions, and quota invariants."""

from __future__ import annotations

from io import BytesIO

import pytest
from src.core.exceptions import (
    AppException,
    AudioEmptyError,
    AudioTooLargeError,
    AudioValidationError,
    ServiceError,
    TranscriptionServiceError,
    TranscriptionTimeoutError,
)
from src.core.media_policy import (
    ALLOWED_AUDIO_MIMES,
    CANONICAL_AUDIO_MIME,
    MAX_AUDIO_SIZE,
    MIN_AUDIO_BYTES,
)
from src.tools import quota
from src.utils.security import (
    detect_audio_type,
    normalize_mime_type,
    validate_audio_magic_bytes,
)
from starlette.datastructures import Headers, UploadFile


def _make_upload(payload: bytes, content_type: str | None, filename: str = "voice.webm") -> UploadFile:
    headers = Headers({"content-type": content_type}) if content_type is not None else Headers({})
    return UploadFile(file=BytesIO(payload), filename=filename, headers=headers)


# ── MIME normalization ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("audio/webm;codecs=opus", "audio/webm"),
        ("AUDIO/MP4; codecs=mp4a.40.2", "audio/mp4"),
        ("  audio/ogg ; codecs=opus  ", "audio/ogg"),
        ("audio/x-m4a", "audio/x-m4a"),
        ("", ""),
        (None, ""),
    ],
)
def test_normalize_mime_strips_codec_parameters(raw: str | None, expected: str):
    assert normalize_mime_type(raw) == expected


# ── Binary signature detection ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (b"\x1a\x45\xdf\xa3" + b"\x00" * 16, "audio/webm"),
        (b"OggS" + b"\x00" * 16, "audio/ogg"),
        (b"RIFF\x24\x00\x00\x00WAVEfmt ", "audio/wav"),
        (b"\x00\x00\x00\x1cftypM4A \x00\x00\x00\x00", "audio/mp4"),
        (b"\x00\x00\x00\x20ftypisom\x00\x00\x00\x00", "audio/mp4"),
        (b"\xff\xf1\x50\x80\x00\x1f\xfc" + b"\x00" * 10, "audio/aac"),
        (b"\xff\xf9\x50\x80\x00\x1f\xfc" + b"\x00" * 10, "audio/aac"),
    ],
)
def test_detect_audio_type_valid_containers(header: bytes, expected: str):
    assert detect_audio_type(header) == expected


@pytest.mark.parametrize(
    "spoofed_header",
    [
        b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00",  # Windows PE/EXE
        b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n",  # PDF
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00",  # JPEG
        b"RIFF\x00\x00\x00\x00WEBP\x00\x00\x00\x00",  # WebP (RIFF but NOT WAVE)
        b"<html><body>not audio</body></html>",  # HTML
        b"\x00\x00\x00\x08ftypM4A \x00\x00\x00\x00",  # Invalid ISO BMFF box size < 16
        b"\xff\xfb\x90\x00\x00\x00\x00\x00\x00\x00\x00\x00",  # MP3 (layer bits != 00)
        b"\x1a\x45\xdf",  # Too short
    ],
)
def test_detect_audio_type_rejects_spoofed_files(spoofed_header: bytes):
    assert detect_audio_type(spoofed_header) is None


# ── UploadFile validation ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("payload", "content_type", "expected_canonical"),
    [
        (b"\x1a\x45\xdf\xa3" + b"\x01" * 28, "audio/webm;codecs=opus", "audio/webm"),
        (b"\x00\x00\x00\x1cftypM4A \x00\x00\x00\x00" + b"\x02" * 16, "audio/x-m4a", "audio/mp4"),
        (b"\x00\x00\x00\x20ftypisom\x00\x00\x00\x00" + b"\x02" * 16, "audio/mp4;codecs=mp4a.40.2", "audio/mp4"),
        (b"OggS" + b"\x03" * 28, "audio/ogg; codecs=opus", "audio/ogg"),
        (b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x04" * 16, "audio/x-wav", "audio/wav"),
    ],
)
async def test_validate_audio_magic_bytes_accepts_safari_and_chrome_headers(
    payload: bytes, content_type: str, expected_canonical: str
):
    upload = _make_upload(payload, content_type)
    canonical = await validate_audio_magic_bytes(upload)
    assert canonical == expected_canonical
    # File pointer must be reset to 0 so the caller can read the full payload.
    assert await upload.read() == payload


@pytest.mark.parametrize("payload", [b"", b"\x1a\x45\xdf\xa3" + b"\x00" * (MIN_AUDIO_BYTES - 5)])
async def test_validate_audio_magic_bytes_rejects_empty_or_truncated(payload: bytes):
    upload = _make_upload(payload, "audio/webm;codecs=opus")
    with pytest.raises(AudioEmptyError) as exc_info:
        await validate_audio_magic_bytes(upload)
    assert exc_info.value.status_code == 400
    assert exc_info.value.error_code == "AUDIO_EMPTY"


async def test_validate_audio_magic_bytes_rejects_mime_mismatch():
    upload = _make_upload(b"\x1a\x45\xdf\xa3" + b"\x00" * 20, "audio/ogg")
    with pytest.raises(AudioValidationError) as exc_info:
        await validate_audio_magic_bytes(upload)
    assert exc_info.value.status_code == 400
    assert exc_info.value.error_code == "AUDIO_INVALID_FORMAT"


async def test_validate_audio_magic_bytes_rejects_missing_or_disallowed_mime():
    for bad_mime in (None, "", "application/octet-stream", "video/webm"):
        upload = _make_upload(b"\x1a\x45\xdf\xa3" + b"\x00" * 20, bad_mime)
        with pytest.raises(AudioValidationError) as exc_info:
            await validate_audio_magic_bytes(upload)
        assert exc_info.value.status_code == 400
        assert exc_info.value.error_code == "AUDIO_INVALID_FORMAT"


async def test_validate_audio_magic_bytes_rejects_spoofed_executable():
    upload = _make_upload(b"MZ\x90\x00" + b"\x00" * 28, "audio/webm")
    with pytest.raises(AudioValidationError) as exc_info:
        await validate_audio_magic_bytes(upload)
    assert exc_info.value.status_code == 400
    assert exc_info.value.error_code == "AUDIO_INVALID_FORMAT"


# ── Policy, Exceptions, and Quota Invariants ─────────────────────────────────


def test_media_policy_audio_constants_are_consistent():
    assert MAX_AUDIO_SIZE == 5 * 1024 * 1024
    assert MIN_AUDIO_BYTES == 12
    assert set(CANONICAL_AUDIO_MIME.keys()) == set(ALLOWED_AUDIO_MIMES)


def test_stt_domain_exceptions_match_api_error_contract():
    assert issubclass(AudioValidationError, AppException)
    assert (AudioValidationError().status_code, AudioValidationError().error_code) == (400, "AUDIO_INVALID_FORMAT")

    assert issubclass(AudioEmptyError, AppException)
    assert (AudioEmptyError().status_code, AudioEmptyError().error_code) == (400, "AUDIO_EMPTY")

    assert issubclass(AudioTooLargeError, AppException)
    assert (AudioTooLargeError().status_code, AudioTooLargeError().error_code) == (413, "AUDIO_TOO_LARGE")

    assert issubclass(TranscriptionServiceError, ServiceError)
    assert (TranscriptionServiceError().status_code, TranscriptionServiceError().error_code) == (
        502,
        "TRANSCRIPTION_FAILED",
    )

    assert issubclass(TranscriptionTimeoutError, ServiceError)
    assert (TranscriptionTimeoutError().status_code, TranscriptionTimeoutError().error_code) == (
        504,
        "TRANSCRIPTION_TIMEOUT",
    )


def test_transcribe_quota_invariants():
    assert quota.QUOTA_LIMITS_AUTHENTICATED["transcribe_audio"] == 100
    assert quota.QUOTA_LIMITS_ANONYMOUS["transcribe_audio"] == 100
    assert quota.QUOTA_LIMITS_GUEST_NETWORK["transcribe_audio"] == 1000
    assert quota._TOOL_LABELS["transcribe_audio"] == "dettature vocali"
    assert set(quota.QUOTA_LIMITS_ANONYMOUS) == set(quota.QUOTA_LIMITS_AUTHENTICATED)
