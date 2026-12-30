"""PR-3 follow-up unit tests: finish_reason=MAX_TOKENS handling across capped
helpers and pre-validation memory-bounded multipart ChatMessage size checks.
"""
from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from main import MAX_MESSAGE_CHARS, ChatMessage
from pydantic import ValidationError
from src.adk.compaction import RoomAwareEventSummarizer
from src.core.chat_timing import is_max_tokens
from src.core.exceptions import TranscriptionServiceError
from src.schemas.quote import ManualWorkItem
from src.schemas.room import RoomBrief, RoomSchema
from src.services.quote_change_check import QuoteChange, asks_quote_change
from src.services.quote_room_scope import RoomScopeUnavailable, classify_room_scope
from src.services.room_brief import _ask_model
from src.services.transcription_service import transcribe_audio
from src.tools.quote_tools import _compare_with_render
from src.utils.datetime_utils import utc_now
from src.vision.architect import generate_architectural_prompt
from src.vision.measure_room import MeasurementError, measure_room_from_photo
from src.vision.photo_difference import photo_difference


def _max_tokens_response(text: str) -> SimpleNamespace:
    """Fake google-genai GenerateContentResponse truncated at MAX_TOKENS."""
    part = SimpleNamespace(text=text)
    candidate = SimpleNamespace(
        finish_reason=types.FinishReason.MAX_TOKENS,
        content=SimpleNamespace(parts=[part]),
    )
    usage = SimpleNamespace(
        prompt_token_count=100,
        cached_content_token_count=0,
        thoughts_token_count=50,
        candidates_token_count=1024,
        candidates_tokens_details=None,
    )
    return SimpleNamespace(text=text, candidates=[candidate], usage_metadata=usage)


def _fake_genai_client(response: object) -> MagicMock:
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=response)
    return client


# ── Free-text helpers must NEVER silently return truncated prose ──────────────


async def test_transcription_max_tokens_raises_instead_of_returning_truncated(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = _max_tokens_response("Vorrei rifare il bagno con piastrelle in gr")
    client = _fake_genai_client(response)

    with (
        caplog.at_level(logging.WARNING),
        patch("src.services.transcription_service.get_transcribe_client", return_value=client),
    ):
        with pytest.raises(TranscriptionServiceError):
            await transcribe_audio(b"fake-audio-bytes", "audio/webm")

    events = [getattr(r, "event", None) for r in caplog.records]
    assert "llm_output_truncated" in events
    assert "voice_transcription_truncated" in events


async def test_compare_with_render_max_tokens_discards_truncated_delta(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = _max_tokens_response("- Demolizione parete nord\n- Posa paviment")
    client = _fake_genai_client(response)

    with (
        caplog.at_level(logging.WARNING),
        patch(
            "src.tools.quote_tools.download_session_media",
            new=AsyncMock(return_value=(b"\xff\xd8\xff\xe0", "image/jpeg")),
        ),
        patch("src.tools.quote_tools.get_genai_client", return_value=client),
    ):
        delta = await _compare_with_render("photo.jpg", "render.jpg", "sess-1")

    assert delta == ""
    assert any(getattr(r, "event", None) == "llm_output_truncated" for r in caplog.records)


async def test_photo_difference_max_tokens_discards_truncated_note(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = _max_tokens_response("Si vede anche una finestra sul lato oves")
    client = _fake_genai_client(response)

    with (
        caplog.at_level(logging.WARNING),
        patch(
            "src.vision.photo_difference.prepare_vision_image",
            new=AsyncMock(return_value=(b"\xff\xd8\xff\xe0", "image/jpeg")),
        ),
        patch("src.vision.photo_difference.get_genai_client", return_value=client),
    ):
        note = await photo_difference(b"ref", "image/jpeg", b"other", "image/jpeg")

    assert note == ""
    assert any(getattr(r, "event", None) == "llm_output_truncated" for r in caplog.records)


# ── Structured JSON helpers log llm_output_truncated & handle broken JSON ─────


async def test_measure_room_max_tokens_raises_measurement_error_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = _max_tokens_response('{"room_type": "bagno", "estimated_floor_mq": 6.5')
    client = _fake_genai_client(response)

    with (
        caplog.at_level(logging.WARNING),
        patch(
            "src.vision.measure_room.prepare_vision_image",
            new=AsyncMock(return_value=(b"\xff\xd8\xff\xe0", "image/jpeg")),
        ),
        patch("src.vision.measure_room.get_genai_client", return_value=client),
    ):
        with pytest.raises(MeasurementError):
            await measure_room_from_photo(b"img", "image/jpeg")

    assert any(getattr(r, "event", None) == "llm_output_truncated" for r in caplog.records)


async def test_room_brief_max_tokens_raises_validation_error_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = _max_tokens_response('{"work_scope": "rifacimento bagn')
    client = _fake_genai_client(response)
    now = utc_now()
    room = RoomSchema(room_id="r1", label="Bagno", room_type="bagno", brief=RoomBrief(), created_at=now, updated_at=now)

    with (
        caplog.at_level(logging.WARNING),
        patch("src.services.room_brief.get_genai_client", return_value=client),
    ):
        with pytest.raises(ValidationError):
            await _ask_model(room, [{"role": "user", "content": "Rifaccio il bagno"}])

    assert any(getattr(r, "event", None) == "llm_output_truncated" for r in caplog.records)


async def test_quote_change_check_max_tokens_fails_open_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = _max_tokens_response('{"verdict": "chang')
    client = _fake_genai_client(response)

    with (
        caplog.at_level(logging.WARNING),
        patch("src.services.quote_change_check.get_genai_client", return_value=client),
    ):
        verdict = await asks_quote_change(
            words="Aggiungi la pittura delle pareti",
            last_reply="",
            items=[],
            rooms=[],
            manual=[ManualWorkItem(work="Posa pavimento bagno", origin="client_request")],
        )

    assert verdict is QuoteChange.CHANGE
    assert any(getattr(r, "event", None) == "llm_output_truncated" for r in caplog.records)


async def test_quote_room_scope_max_tokens_raises_unavailable_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = _max_tokens_response('{"messages": [{"index": 0, "kind": "roo')
    client = _fake_genai_client(response)

    with (
        caplog.at_level(logging.WARNING),
        patch("src.services.quote_room_scope.get_genai_client", return_value=client),
    ):
        with pytest.raises(RoomScopeUnavailable):
            await classify_room_scope(
                messages=["Rifaccio le piastrelle"],
                rooms=["Bagno"],
                last_reply="",
                recent=[],
                photo_rooms=(),
            )

    assert any(getattr(r, "event", None) == "llm_output_truncated" for r in caplog.records)


async def test_architect_max_tokens_falls_back_cleanly_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = _max_tokens_response('{"structuralSkeleton": "Mantenere pareti", "materialPla')
    client = _fake_genai_client(response)

    with (
        caplog.at_level(logging.WARNING),
        patch(
            "src.vision.architect.prepare_vision_image",
            new=AsyncMock(return_value=(b"\xff\xd8\xff\xe0", "image/jpeg")),
        ),
        patch("src.vision.architect.get_genai_client", return_value=client),
    ):
        result = await generate_architectural_prompt(
            image_bytes=b"img",
            mime_type="image/jpeg",
            target_style="moderno",
            keep_elements=["finestra"],
            user_instructions="pavimento in gres",
        )

    assert result.structural_skeleton
    assert any(getattr(r, "event", None) == "llm_output_truncated" for r in caplog.records)


# ── Compaction uses shared is_max_tokens with candidates[0] fallback ──────────


class _CandidateFallbackLlm(BaseLlm):
    """Yields a response whose MAX_TOKENS finish_reason is only on candidates[0]."""

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        del llm_request, stream
        resp = LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text="## Bagno\n- troncato")]),
            finish_reason=None,
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100, candidates_token_count=4096
            ),
        )
        # Simulate a response object exposing candidates[0].finish_reason only.
        object.__setattr__(
            resp,
            "candidates",
            [SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],
        )
        yield resp


async def test_compaction_detects_max_tokens_via_candidates_fallback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    summarizer = RoomAwareEventSummarizer(timeout_seconds=5.0, llm=_CandidateFallbackLlm(model="summarizer"))
    events = [
        Event(author="user", content=types.Content(role="user", parts=[types.Part(text="ciao")])),
    ]
    with caplog.at_level(logging.WARNING):
        result = await summarizer.maybe_summarize_events(events=events)

    assert result is None
    assert any(getattr(r, "outcome", None) == "truncated" for r in caplog.records)
    assert is_max_tokens(_max_tokens_response("x")) is True


# ── ChatMessage pre-validation memory bound on multipart content lists ────────


class _ExplodingStr:
    """Raises AssertionError if str() is ever called on it."""

    def __str__(self) -> str:
        raise AssertionError("str() must not be called on oversized multipart content")


def test_chat_message_rejects_oversized_multipart_list_without_materializing_str() -> None:
    # First element already exceeds MAX_MESSAGE_CHARS; the second element would
    # fail the test if validation tried to materialize str(v) over the whole list.
    huge_text = "a" * (MAX_MESSAGE_CHARS + 10)
    with pytest.raises(ValidationError, match="maximum length"):
        ChatMessage(role="user", content=[{"type": "text", "text": huge_text}, _ExplodingStr()])
