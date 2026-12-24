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
from src.core import chat_timing
from src.tools import quote_tools
from src.vision import architect, photo_difference

PLAN = {"structuralSkeleton": "a", "materialPlan": "b", "furnishingStrategy": "c", "technicalNotes": "d"}


def _client(generate: AsyncMock) -> SimpleNamespace:
    return SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))


def _response(text: str) -> SimpleNamespace:
    part = SimpleNamespace(text=text, code_execution_result=None)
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
