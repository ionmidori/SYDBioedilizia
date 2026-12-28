"""
ADK plugin that times every model call of a chat turn.

Registered once on the `App`, so it covers the router and every sub-agent
without touching their callbacks. Plugin callbacks run before the agent's own
callbacks: the measured `duration_ms` therefore includes the Model Armor input
scan, which the guardrail reports separately (`guardrail_in_ms`) so the pure
model time can be derived (`model_ms`).
"""
from __future__ import annotations

import httpx
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

from src.core.chat_timing import current_turn
from src.core.logger import get_logger

logger = get_logger(__name__)


def llm_call_key(callback_context: CallbackContext) -> str:
    """Key shared by the plugin and the guardrails for one in-flight model call."""
    return f"{callback_context.invocation_id}:{callback_context.agent_name}"


async def count_model_request(_request: httpx.Request) -> None:
    """httpx hook of the agents' model clients (`build_adk_model`): runs for every
    request, so the attempts google-genai repeats by itself are counted."""
    turn = current_turn()
    if turn is not None:
        turn.llm_request_sent()


def _warn_if_truncated(agent: str, response: LlmResponse) -> None:
    """The client got a cut answer: `LLM_MAX_OUTPUT_TOKENS` (or the model's limit) was hit."""
    if getattr(response, "finish_reason", None) != types.FinishReason.MAX_TOKENS:
        return
    usage = response.usage_metadata
    logger.warning(
        "llm_output_truncated",
        extra={
            "event": "llm_output_truncated",
            "agent": agent,
            "model": response.model_version,
            "thoughts_tokens": usage.thoughts_token_count if usage else None,
            "output_tokens": usage.candidates_token_count if usage else None,
        },
    )


class LatencyPlugin(BasePlugin):
    def __init__(self) -> None:
        super().__init__(name="syd_latency")

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> LlmResponse | None:
        turn = current_turn()
        if turn is not None:
            turn.llm_started(
                llm_call_key(callback_context),
                agent=callback_context.agent_name,
                model=llm_request.model or "unknown",
            )
        return None

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        if llm_response.partial is not True:
            _warn_if_truncated(callback_context.agent_name, llm_response)
        turn = current_turn()
        if turn is None:
            return None
        key = llm_call_key(callback_context)
        usage = llm_response.usage_metadata
        if llm_response.partial is True:
            turn.llm_chunk(
                key,
                prompt_tokens=usage.prompt_token_count if usage else None,
                cached_tokens=usage.cached_content_token_count if usage else None,
                thoughts_tokens=usage.thoughts_token_count if usage else None,
                output_tokens=usage.candidates_token_count if usage else None,
            )
            return None
        turn.llm_finished(
            key,
            prompt_tokens=usage.prompt_token_count if usage else None,
            cached_tokens=usage.cached_content_token_count if usage else None,
            thoughts_tokens=usage.thoughts_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
        )
        return None

    async def on_model_error_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest, error: Exception
    ) -> LlmResponse | None:
        """Also called by ADK with a CancelledError when the turn is cancelled."""
        turn = current_turn()
        if turn is not None:
            turn.llm_failed(llm_call_key(callback_context), error)
        return None
