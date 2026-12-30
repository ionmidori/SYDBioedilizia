"""Helper model calls on photos and renders: their cost is logged (F-16) and the
render comparison cannot hold the quote (F-08)."""
import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.genai import errors as genai_errors
from google.genai import types
from src.api import gemini_imagen
from src.core import chat_timing
from src.core.config import settings
from src.services import transcription_service
from src.tools import quote_tools
from src.vision import architect, measure_room, photo_difference

PLAN = {"structuralSkeleton": "a", "materialPlan": "b", "furnishingStrategy": "c", "technicalNotes": "d"}


def _client(generate: AsyncMock) -> SimpleNamespace:
    return SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))


def _response(text: str) -> SimpleNamespace:
    part = SimpleNamespace(text=text)
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))],
        usage_metadata=SimpleNamespace(
            prompt_token_count=900, cached_content_token_count=0, thoughts_token_count=20, candidates_token_count=80
        ),
    )


async def _delta() -> str:
    return await quote_tools._structural_delta("uploads/a.jpg", "renders/b.png", "s1")


async def _difference() -> str:
    return await photo_difference.photo_difference(b"a", "image/jpeg", b"b", "image/jpeg")


async def _architect() -> object:
    return await architect.generate_architectural_prompt(b"jpeg", "Moderno")


async def _measure() -> object:
    return await measure_room.measure_room_from_photo(b"jpeg", "image/jpeg")


@pytest.fixture(autouse=True)
def _photos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_timing, "current_turn", lambda: None)  # logged at once, as after a turn
    monkeypatch.setattr(quote_tools, "download_session_media", AsyncMock(return_value=(b"x", "image/jpeg")))


@pytest.mark.parametrize(("module", "call", "service", "text"), [
    (quote_tools, _delta, "structural_delta", "- Posa pavimento"),
    (photo_difference, _difference, "photo_difference", "una finestra"),
    (architect, _architect, "architect", json.dumps(PLAN)),
])
async def test_the_call_logs_its_tokens_and_cost(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    module: object, call: Callable[[], Awaitable[object]], service: str, text: str,
) -> None:
    monkeypatch.setattr(module, "get_genai_client", lambda: _client(AsyncMock(return_value=_response(text))))
    with caplog.at_level(logging.INFO, logger=chat_timing.__name__):
        assert await call()
    (record,) = [r.__dict__ for r in caplog.records if r.__dict__.get("event") == "internal_llm_call_timing"]
    assert record["agent"] == service
    assert (record["prompt_tokens"], record["thoughts_tokens"], record["output_tokens"]) == (900, 20, 80)
    assert record["estimated_cost_usd"] > 0


@pytest.mark.parametrize("slow", ["model", "photos"])
async def test_a_slow_render_comparison_is_left_out(monkeypatch: pytest.MonkeyPatch, slow: str) -> None:
    async def never_ends(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(10)

    generate = AsyncMock(side_effect=never_ends if slow == "model" else None, return_value=_response("- Posa"))
    monkeypatch.setattr(quote_tools, "get_genai_client", lambda: _client(generate))
    if slow == "photos":
        monkeypatch.setattr(quote_tools, "download_session_media", never_ends)
    monkeypatch.setattr(quote_tools, "_DELTA_TIMEOUT_SECONDS", 0.05)
    async with asyncio.timeout(2):
        assert await _delta() == ""


@pytest.mark.parametrize("error", [
    genai_errors.UnknownApiResponseError("not json"),
    genai_errors.ServerError(503, {"error": {"message": "overloaded"}}),
])
async def test_a_failed_render_comparison_does_not_stop_the_quote(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr(quote_tools, "get_genai_client", lambda: _client(AsyncMock(side_effect=error)))
    assert await _delta() == ""


# ── Thinking on the photo helpers ────────────────────────────────────────────

MEASURES = json.dumps({
    "room_type": "bagno", "estimated_floor_mq": 5, "estimated_walls_mq": 20,
    "estimated_ceiling_mq": 5, "estimated_perimeter_ml": 9,
})


@pytest.mark.parametrize(("module", "call", "text"), [
    (measure_room, _measure, MEASURES),
    (photo_difference, _difference, "una finestra"),
    (quote_tools, _delta, "- Posa pavimento"),
])
@pytest.mark.parametrize(("level", "expected"), [
    ("low", types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)),
    (None, None),
])
async def test_the_photo_helpers_think_as_configured(
    monkeypatch: pytest.MonkeyPatch, module: object, call: Callable[[], Awaitable[object]], text: str,
    level: str | None, expected: types.ThinkingConfig | None,
) -> None:
    """Without a level the model thinks at its own default (medium), billed as output:
    2,825 thinking tokens for a two-token answer (production logs, Dec 2026)."""
    monkeypatch.setattr(settings, "THINKING_LEVEL_VISION", level)
    generate = AsyncMock(return_value=_response(text))
    monkeypatch.setattr(module, "get_genai_client", lambda: _client(generate))
    assert await call()
    assert generate.await_args is not None
    assert generate.await_args.kwargs["config"].thinking_config == expected


# ── Renders and voice dictation ──────────────────────────────────────────────

def _image_response(*, usage: types.GenerateContentResponseUsageMetadata | None) -> types.GenerateContentResponse:
    image = types.Part(inline_data=types.Blob(mime_type="image/jpeg", data=b"jpeg"))
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[image]))], usage_metadata=usage,
    )


RENDER_USAGE = types.GenerateContentResponseUsageMetadata(
    prompt_token_count=1000, thoughts_token_count=100, candidates_token_count=1140,
    candidates_tokens_details=[
        types.ModalityTokenCount(modality=types.MediaModality.TEXT, token_count=20),
        types.ModalityTokenCount(modality=types.MediaModality.IMAGE, token_count=1120),
    ],
)


async def _t2i() -> dict:
    return await gemini_imagen.generate_image_t2i(prompt="cucina")


async def _i2i() -> dict:
    return await gemini_imagen.generate_image_i2i(source_image_bytes=b"jpeg", prompt="cucina")


def _usage_lines(caplog: pytest.LogCaptureFixture) -> list[dict]:
    return [r.__dict__ for r in caplog.records if r.__dict__.get("event") == "internal_llm_call_timing"]


@pytest.mark.parametrize(("call", "service"), [(_t2i, "render_t2i"), (_i2i, "render_i2i")])
async def test_a_render_logs_the_cost_of_its_image(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    call: Callable[[], Awaitable[dict]], service: str,
) -> None:
    monkeypatch.setattr(settings, "MODEL_IMAGE", "gemini-3.1-flash-image")
    monkeypatch.setattr(
        gemini_imagen, "_get_client", lambda: _client(AsyncMock(return_value=_image_response(usage=RENDER_USAGE)))
    )
    with caplog.at_level(logging.INFO, logger=chat_timing.__name__):
        assert (await call())["success"]
    (record,) = _usage_lines(caplog)
    assert (record["agent"], record["output_tokens"]) == (service, 1140)
    # 1000 in @ $0.50, 100 thoughts + 20 text @ $3, 1120 image tokens @ $60 (per 1M).
    assert record["estimated_cost_usd"] == pytest.approx(0.0005 + 0.00036 + 0.0672, abs=1e-6)


def _listed(modality: types.MediaModality, tokens: int) -> types.ModalityTokenCount:
    return types.ModalityTokenCount(modality=modality, token_count=tokens)


@pytest.mark.parametrize(("details", "cost"), [
    pytest.param(None, 0.0672, id="no breakdown"),
    pytest.param([], 0.0672, id="empty breakdown"),
    pytest.param([_listed(types.MediaModality.TEXT, 20)], 0.06606, id="only the text listed"),
    pytest.param([_listed(types.MediaModality.TEXT, 1120)], 0.00336, id="a refusal, all text"),
])
async def test_output_not_listed_as_something_else_is_priced_as_picture(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    details: list[types.ModalityTokenCount] | None, cost: float,
) -> None:
    """With the detail missing, the text rate would hide 95% of the price."""
    usage = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=1000, candidates_token_count=1120, candidates_tokens_details=details
    )
    monkeypatch.setattr(settings, "MODEL_IMAGE", "gemini-3.1-flash-image")
    monkeypatch.setattr(
        gemini_imagen, "_get_client", lambda: _client(AsyncMock(return_value=_image_response(usage=usage)))
    )
    with caplog.at_level(logging.INFO, logger=chat_timing.__name__):
        await _t2i()
    (record,) = _usage_lines(caplog)
    assert record["estimated_cost_usd"] == pytest.approx(0.0005 + cost, abs=1e-6)


@pytest.mark.parametrize("call", [_t2i, _i2i])
async def test_a_render_without_usage_is_still_delivered(
    monkeypatch: pytest.MonkeyPatch, call: Callable[[], Awaitable[dict]]
) -> None:
    monkeypatch.setattr(gemini_imagen, "_get_client", lambda: _client(AsyncMock(return_value=_image_response(usage=None))))
    assert (await call())["success"]


async def test_a_dictation_logs_its_cost_and_never_its_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    generate = AsyncMock(return_value=_response("rifare il massetto"))
    monkeypatch.setattr(settings, "MODEL_TRANSCRIBE", "gemini-3.5-transcribe")
    monkeypatch.setattr(transcription_service, "get_transcribe_client", lambda: _client(generate))
    with caplog.at_level(logging.INFO):
        await transcription_service.transcribe_audio(b"webm-bytes", "audio/webm")
    (record,) = _usage_lines(caplog)
    assert record["agent"] == "transcription"
    assert record["estimated_cost_usd"] == pytest.approx((900 * 2.0 + 100 * 12.0) / 1_000_000, abs=1e-6)
    assert not [r for r in caplog.records if "massetto" in str(r.__dict__)]


def test_record_genai_usage_logs_truncation_on_max_tokens(caplog: pytest.LogCaptureFixture) -> None:
    truncated = SimpleNamespace(
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],
        usage_metadata=SimpleNamespace(
            prompt_token_count=500, cached_content_token_count=0, thoughts_token_count=300, candidates_token_count=1024
        ),
    )
    normal = SimpleNamespace(
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],
        usage_metadata=SimpleNamespace(
            prompt_token_count=500, cached_content_token_count=0, thoughts_token_count=50, candidates_token_count=100
        ),
    )
    with caplog.at_level(logging.WARNING, logger=chat_timing.__name__):
        chat_timing.record_genai_usage("quote_change_check", "gemini-3.5-flash-lite", 120.0, normal)
        chat_timing.record_genai_usage("quote_change_check", "gemini-3.5-flash-lite", 150.0, truncated)

    warnings = [r.__dict__ for r in caplog.records if r.__dict__.get("event") == "llm_output_truncated"]
    assert len(warnings) == 1
    assert warnings[0]["agent"] == "quote_change_check"
    assert warnings[0]["model"] == "gemini-3.5-flash-lite"
    assert (warnings[0]["thoughts_tokens"], warnings[0]["output_tokens"]) == (300, 1024)
