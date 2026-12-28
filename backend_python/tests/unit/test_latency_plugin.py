"""Unit tests for LatencyPlugin: streaming usage, failed calls and repeated attempts."""
import asyncio
import logging
from types import SimpleNamespace

import httpx
import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import errors, types
from src.adk import latency_plugin
from src.adk.latency_plugin import LatencyPlugin
from src.adk.model_factory import build_adk_model
from src.core import chat_timing
from src.core.chat_timing import start_turn
from src.core.config import settings
from src.core.models import ModelRole


@pytest.fixture(autouse=True)
def _fresh_turn():
    token = chat_timing._current_turn.set(None)
    chat_timing._first_turn_served = True
    yield
    chat_timing._current_turn.reset(token)


async def test_latency_plugin_preserves_thoughts_tokens_from_partial_chunk():
    turn = start_turn("s-thoughts")
    plugin = LatencyPlugin()
    ctx = SimpleNamespace(agent_name="quote", invocation_id="inv-thoughts")

    await plugin.before_model_callback(
        callback_context=ctx,
        llm_request=SimpleNamespace(model="gemini-3.8-flash"),
    )
    partial_usage = SimpleNamespace(
        prompt_token_count=10000,
        cached_content_token_count=4000,
        thoughts_token_count=420,
        candidates_token_count=10,
    )
    await plugin.after_model_callback(
        callback_context=ctx,
        llm_response=SimpleNamespace(partial=True, usage_metadata=partial_usage),
    )
    final_usage = SimpleNamespace(
        prompt_token_count=10000,
        cached_content_token_count=4000,
        thoughts_token_count=None,
        candidates_token_count=80,
    )
    await plugin.after_model_callback(
        callback_context=ctx,
        llm_response=SimpleNamespace(partial=False, usage_metadata=final_usage),
    )

    assert len(turn.llm_calls) == 1
    call = turn.llm_calls[0]
    assert call.thoughts_tokens == 420
    assert call.output_tokens == 80
    assert call.estimated_cost_usd > 0


async def test_latency_plugin_does_not_clobber_thoughts_tokens_with_zero():
    turn = start_turn("s-thoughts-zero")
    plugin = LatencyPlugin()
    ctx = SimpleNamespace(agent_name="quote", invocation_id="inv-thoughts-zero")

    await plugin.before_model_callback(
        callback_context=ctx,
        llm_request=SimpleNamespace(model="gemini-3.8-flash"),
    )
    partial_usage = SimpleNamespace(
        prompt_token_count=10000,
        cached_content_token_count=4000,
        thoughts_token_count=420,
        candidates_token_count=10,
    )
    await plugin.after_model_callback(
        callback_context=ctx,
        llm_response=SimpleNamespace(partial=True, usage_metadata=partial_usage),
    )
    final_usage = SimpleNamespace(
        prompt_token_count=10000,
        cached_content_token_count=0,
        thoughts_token_count=0,
        candidates_token_count=80,
    )
    await plugin.after_model_callback(
        callback_context=ctx,
        llm_response=SimpleNamespace(partial=False, usage_metadata=final_usage),
    )

    assert len(turn.llm_calls) == 1
    call = turn.llm_calls[0]
    assert call.thoughts_tokens == 420
    assert call.cached_tokens == 4000
    assert call.output_tokens == 80


@pytest.mark.parametrize(
    ("error", "status"),
    [
        pytest.param(errors.ServerError(503, {}), "error", id="the model refused the call"),
        # ADK runs the same callback, for cleanup, when the turn is cancelled.
        pytest.param(asyncio.CancelledError(), "unfinished", id="the turn was cancelled"),
    ],
)
async def test_a_call_that_never_answered_is_recorded(error: BaseException, status: str):
    turn = start_turn("s-error")
    plugin = LatencyPlugin()
    ctx = SimpleNamespace(agent_name="quote", invocation_id="inv-error")
    request = SimpleNamespace(model="gemini-3.8-flash")
    await plugin.before_model_callback(callback_context=ctx, llm_request=request)
    turn.llm_request_sent()

    handled = await plugin.on_model_error_callback(callback_context=ctx, llm_request=request, error=error)

    assert handled is None, "timing never changes the outcome of the call"
    (call,) = turn.llm_calls
    assert (call.status, call.error_type) == (status, type(error).__name__)
    assert call.duration_ms is not None


async def test_attempts_repeated_by_the_sdk_are_counted(monkeypatch: pytest.MonkeyPatch):
    """google-genai repeats a refused request by itself: the call looked slow, with no reason."""
    monkeypatch.setattr(settings, "LLM_RETRY_ATTEMPTS_QUOTE", 3)
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    answers = iter([
        httpx.Response(503, json={"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}}),
        httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": "Ciao"}]}}]}),
    ])

    async def answer(_transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        response = next(answers)
        response.request = request
        return response

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answer)
    model = build_adk_model(ModelRole.QUOTE)
    assert model.retry_options is not None
    model.retry_options.initial_delay = model.retry_options.jitter = 0.01
    turn = start_turn("s-attempts")
    turn.llm_started("k", agent="quote", model=model.model)

    request = LlmRequest(
        model=model.model, contents=[types.Content(role="user", parts=[types.Part(text="Ciao")])]
    )
    replies = [r async for r in model.generate_content_async(request)]
    turn.llm_finished("k")

    assert replies[-1].content is not None
    assert turn.llm_calls[0].as_log()["attempts"] == 2


@pytest.mark.parametrize(("finish_reason", "expected"), [
    (types.FinishReason.MAX_TOKENS, [("quote", "gemini-x", 4000, 96)]),
    (types.FinishReason.STOP, []),
    (None, []),
])
async def test_an_answer_cut_by_the_output_cap_is_reported(
    caplog: pytest.LogCaptureFixture, finish_reason: types.FinishReason | None, expected: list
) -> None:
    ctx = SimpleNamespace(agent_name="quote", invocation_id="inv-cut")
    usage = SimpleNamespace(
        prompt_token_count=10, cached_content_token_count=0, thoughts_token_count=4000, candidates_token_count=96
    )
    response = SimpleNamespace(partial=False, usage_metadata=usage, finish_reason=finish_reason, model_version="gemini-x")

    with caplog.at_level(logging.WARNING, logger=latency_plugin.__name__):
        await LatencyPlugin().after_model_callback(callback_context=ctx, llm_response=response)

    records = [r.__dict__ for r in caplog.records if r.__dict__.get("event") == "llm_output_truncated"]
    assert [(r["agent"], r["model"], r["thoughts_tokens"], r["output_tokens"]) for r in records] == expected
