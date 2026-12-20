"""Unit tests for the async Vertex AI Gemini 3.5 Transcribe service."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.auth.exceptions import GoogleAuthError
from google.genai import errors as genai_errors
from google.genai import types
from src.core.config import settings
from src.core.exceptions import (
    AudioEmptyError,
    TranscriptionServiceError,
    TranscriptionTimeoutError,
)
from src.core.models import ModelRole, get_model_id
from src.services.transcribe_vocabulary import get_transcribe_vocabulary
from src.services.transcription_service import TranscriptionResult, transcribe_audio

SAMPLE_WEBM = b"\x1a\x45\xdf\xa3" + b"\x01" * 40


def _mock_client(response: object | None = None, side_effect: Exception | None = None) -> MagicMock:
    client = MagicMock()
    if side_effect is not None:
        client.aio.models.generate_content = AsyncMock(side_effect=side_effect)
    else:
        client.aio.models.generate_content = AsyncMock(return_value=response)
    return client


async def test_transcribe_audio_success_passes_smart_mode_language_and_vocabulary():
    client = _mock_client(SimpleNamespace(text="  Vorrei rifare il massetto del bagno  "))

    with patch("src.services.transcription_service.get_transcribe_client", return_value=client):
        result = await transcribe_audio(SAMPLE_WEBM, "audio/webm")

    assert isinstance(result, TranscriptionResult)
    assert result.text == "Vorrei rifare il massetto del bagno"
    assert result.language == "it-IT"
    assert isinstance(result.duration_ms, int)
    assert result.duration_ms >= 0

    client.aio.models.generate_content.assert_awaited_once()
    call_kwargs = client.aio.models.generate_content.await_args.kwargs
    assert call_kwargs["model"] == get_model_id(ModelRole.TRANSCRIBE)

    contents = call_kwargs["contents"]
    assert len(contents) == 1
    assert contents[0] == types.Part.from_bytes(data=SAMPLE_WEBM, mime_type="audio/webm")

    config: types.GenerateContentConfig = call_kwargs["config"]
    audio_cfg = config.audio_transcription_config
    assert audio_cfg is not None
    assert audio_cfg.language_codes == ["it-IT"]
    assert audio_cfg.mode == types.AudioTranscriptionConfigMode.SMART
    assert audio_cfg.custom_vocabulary == list(get_transcribe_vocabulary())
    # Must stay unset: incompatible with SMART mode and custom_vocabulary.
    assert audio_cfg.word_timestamp is None
    assert audio_cfg.diarization is None

    assert config.http_options is not None
    assert config.http_options.timeout == int(settings.TRANSCRIBE_TIMEOUT_SECONDS * 1000)
    assert config.http_options.retry_options is not None
    assert config.http_options.retry_options.attempts == settings.TRANSCRIBE_RETRY_ATTEMPTS
    assert set(config.http_options.retry_options.http_status_codes or []) == {408, 429, 500, 502, 503, 504}


@pytest.mark.parametrize("raw_text", [None, "", "   \n\t  "])
async def test_transcribe_audio_empty_transcript_returns_empty_string_cleanly(raw_text: str | None):
    client = _mock_client(SimpleNamespace(text=raw_text))

    with patch("src.services.transcription_service.get_transcribe_client", return_value=client):
        result = await transcribe_audio(SAMPLE_WEBM, "audio/webm")

    assert result.text == ""
    assert result.language == "it-IT"
    assert result.duration_ms >= 0


async def test_transcribe_audio_empty_bytes_raises_audio_empty_error():
    client = _mock_client(SimpleNamespace(text="ignored"))

    with (
        patch("src.services.transcription_service.get_transcribe_client", return_value=client),
        pytest.raises(AudioEmptyError),
    ):
        await transcribe_audio(b"", "audio/webm")

    client.aio.models.generate_content.assert_not_awaited()


@pytest.mark.parametrize("exc", [TimeoutError("deadline"), httpx.ReadTimeout("read timeout")])
async def test_transcribe_audio_timeout_raises_transcription_timeout_error(exc: Exception):
    client = _mock_client(side_effect=exc)

    with (
        patch("src.services.transcription_service.get_transcribe_client", return_value=client),
        pytest.raises(TranscriptionTimeoutError) as exc_info,
    ):
        await transcribe_audio(SAMPLE_WEBM, "audio/mp4")

    assert exc_info.value.status_code == 504
    assert exc_info.value.error_code == "TRANSCRIPTION_TIMEOUT"


@pytest.mark.parametrize(
    "exc",
    [
        genai_errors.ServerError(503, {"error": {"code": 503, "message": "unavailable"}}),
        genai_errors.ClientError(429, {"error": {"code": 429, "message": "resource exhausted"}}),
        ServiceUnavailable("upstream down"),
        GoogleAuthError("adc failed"),
        httpx.ConnectError("connection reset"),
    ],
)
async def test_transcribe_audio_api_error_raises_transcription_service_error(exc: Exception):
    client = _mock_client(side_effect=exc)

    with (
        patch("src.services.transcription_service.get_transcribe_client", return_value=client),
        pytest.raises(TranscriptionServiceError) as exc_info,
    ):
        await transcribe_audio(SAMPLE_WEBM, "audio/webm")

    assert exc_info.value.status_code == 502
    assert exc_info.value.error_code == "TRANSCRIPTION_FAILED"


async def test_transcribe_audio_never_logs_transcript_text(caplog: pytest.LogCaptureFixture):
    sensitive_text = "Il mio codice fiscale è RSSMRA80A01H501U e abito in via Roma 12"
    client = _mock_client(SimpleNamespace(text=sensitive_text))

    with (
        caplog.at_level(logging.DEBUG),
        patch("src.services.transcription_service.get_transcribe_client", return_value=client),
    ):
        result = await transcribe_audio(SAMPLE_WEBM, "audio/webm")

    assert result.text == sensitive_text

    # GDPR invariant: zero transcript text or PII anywhere in log messages or extra attributes.
    for record in caplog.records:
        assert "RSSMRA80A01H501U" not in record.getMessage()
        assert sensitive_text not in record.getMessage()
        for value in record.__dict__.values():
            assert "RSSMRA80A01H501U" not in str(value)
            assert sensitive_text not in str(value)

    telemetry_records = [r for r in caplog.records if getattr(r, "event", None) == "voice_transcription"]
    assert len(telemetry_records) == 1
    rec = telemetry_records[0]
    assert getattr(rec, "mime_type", None) == "audio/webm"
    assert getattr(rec, "audio_bytes", None) == len(SAMPLE_WEBM)
    assert getattr(rec, "location", None) == settings.TRANSCRIBE_LOCATION
    assert getattr(rec, "outcome", None) == "ok"
    assert getattr(rec, "has_text", None) is True
    assert isinstance(getattr(rec, "latency_ms", None), int)
