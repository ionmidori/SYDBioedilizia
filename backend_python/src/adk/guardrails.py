"""
ADK Model Armor Guardrails — before_model and after_model callbacks.

These callbacks integrate Google Cloud Model Armor into the ADK agent pipeline,
providing runtime security at the LLM interaction boundary.

Architecture:
    User Input → before_model_callback → (if safe) → LLM → after_model_callback → User

Callbacks:
    - model_armor_before_model: Input guardrail (OWASP LLM01 — Prompt Injection)
    - model_armor_after_model:  Output guardrail (OWASP LLM02 — Data Leak)

References:
    - https://google.github.io/adk-docs/callbacks/
    - https://docs.cloud.google.com/model-armor/sanitize-prompts-responses
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from src.adk.latency_plugin import llm_call_key
from src.adk.media_model_plugin import turn_user_message
from src.core.chat_timing import ScanResult, current_turn
from src.core.config import settings
from src.services.model_armor.armor_events import ArmorPhase, log_armor_event
from src.services.model_armor.model_armor_client import (
    THREAT_FILTERS,
    SanitizationVerdict,
    get_model_armor_service,
)

logger = logging.getLogger(__name__)

# The output scan is also there for sensitive data: that filter must have run too.
_OUTPUT_FILTERS = THREAT_FILTERS | {"sdp"}

# Standard rejection message when input is blocked
_INPUT_BLOCKED_MESSAGE = (
    "Mi dispiace, non posso elaborare questa richiesta. "
    "Il contenuto è stato identificato come potenzialmente non sicuro. "
    "Per favore, riformula la tua domanda."
)

# Standard rejection message when output is blocked
_OUTPUT_BLOCKED_MESSAGE = (
    "Mi dispiace, la risposta generata conteneva informazioni sensibili "
    "ed è stata filtrata per la tua sicurezza. "
    "Per favore, riprova con una domanda diversa."
)


# The callbacks run on the orchestrator AND on every sub-agent, so one user turn
# can reach several model calls (agent transfer, tool loops). A text already
# found clean in this invocation is not sent to Model Armor again; "temp:" state
# lives only for the current invocation.
_CLEAN_INPUT_KEY = "temp:model_armor_clean_input"


def _count_scan(phase: ArmorPhase, result: ScanResult) -> None:
    """Count a content check on the current chat turn."""
    turn = current_turn()
    if turn is not None:
        turn.add_scan(phase, result)


def _record_scan(
    callback_context: CallbackContext,
    phase: ArmorPhase,
    started: float,
    verdict: SanitizationVerdict,
    required: frozenset[str],
) -> None:
    """Attribute a Model Armor scan's duration and result to the current chat turn."""
    turn = current_turn()
    if turn is not None:
        ms = (time.perf_counter() - started) * 1000
        turn.add_guardrail(llm_call_key(callback_context), phase, ms)
    if verdict.error_class is None and verdict.is_blocked:
        log_armor_event("model_armor_blocked", phase=phase)
        _count_scan(phase, "blocked")
    elif verdict.error_class is None and not verdict.not_run(required):
        _count_scan(phase, "ok")
    else:
        _count_scan(phase, "failed")
        if settings.MODEL_ARMOR_FAIL_CLOSED:  # the text is refused: nothing went out unchecked
            _count_scan(phase, "blocked")


def _extract_last_user_text(llm_request: LlmRequest, callback_context: object = None) -> str:
    """Text of the user's message of this turn (`turn_user_message`).

    The session block that ADK sends as a user-role content (the agents' dynamic
    instruction, also right after a tool result) is never scanned in place of
    what the user typed."""
    message = turn_user_message(callback_context, llm_request)
    return next((p.text for p in (message.parts or []) if p.text), "") if message else ""


def _extract_response_text(llm_response: LlmResponse) -> str:
    """Extract text from an LlmResponse."""
    if not llm_response.content or not llm_response.content.parts:
        return ""
    texts = []
    for part in llm_response.content.parts:
        if hasattr(part, "text") and part.text:
            texts.append(part.text)
    return " ".join(texts)


def _make_blocked_response(message: str) -> LlmResponse:
    """Create an LlmResponse with a blocked message (skips LLM call)."""
    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[types.Part(text=message)],
        )
    )


def _refused_for_skipped_filters(
    verdict: SanitizationVerdict, agent_name: str, phase: ArmorPhase, required: frozenset[str]
) -> bool:
    """True if a required filter did not run and MODEL_ARMOR_FAIL_CLOSED is on.

    A filter that did not run is not a clean verdict: it is always logged (never
    the text), then treated like a scan that failed."""
    not_run = verdict.not_run(required)
    if not not_run:
        return False
    log_armor_event("model_armor_filter_skipped", phase=phase)
    logger.warning(
        "[ModelArmor] Filters did not run for agent=%s phase=%s filters=%s invocation=%s",
        agent_name,
        phase,
        not_run,
        verdict.invocation_result,
    )
    return settings.MODEL_ARMOR_FAIL_CLOSED


async def model_armor_before_model(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> LlmResponse | None:
    """Input guardrail: blocks prompt injection and harmful input.

    ADK calls this BEFORE sending the request to the LLM.
    - Return LlmResponse → LLM call is SKIPPED, this response is used instead.
    - Return None → LLM call proceeds normally.

    Args:
        callback_context: ADK callback context with agent info.
        llm_request: The outgoing LLM request to inspect.

    Returns:
        LlmResponse if input is blocked, None to proceed.
    """
    service = get_model_armor_service()
    if service is None:
        # Model Armor disabled or misconfigured — pass through
        _count_scan("input", "off")
        return None

    user_text = _extract_last_user_text(llm_request, callback_context)
    if not user_text:
        # No text to scan (e.g., image-only input)
        _count_scan("input", "skipped")
        return None

    digest = hashlib.sha256(user_text.encode("utf-8")).hexdigest()
    if callback_context.state.get(_CLEAN_INPUT_KEY) == digest:
        return None

    agent_name = callback_context.agent_name
    logger.info(
        "[ModelArmor] Scanning input for agent=%s text_len=%d",
        agent_name,
        len(user_text),
    )

    started = time.perf_counter()
    # The Model Armor client is synchronous: run it off the event loop so a scan
    # never stalls the other chat streams served by this instance.
    verdict = await asyncio.to_thread(service.sanitize_prompt, user_text)
    _record_scan(callback_context, "input", started, verdict, THREAT_FILTERS)

    if verdict.is_blocked:
        logger.warning(
            "[ModelArmor] INPUT BLOCKED for agent=%s filters=%s state=%s",
            agent_name,
            verdict.matched_filters,
            verdict.filter_match_state,
        )
        return _make_blocked_response(_INPUT_BLOCKED_MESSAGE)
    if _refused_for_skipped_filters(verdict, agent_name, "input", THREAT_FILTERS):
        return _make_blocked_response(_INPUT_BLOCKED_MESSAGE)

    logger.debug(
        "[ModelArmor] Input clean for agent=%s state=%s",
        agent_name,
        verdict.filter_match_state,
    )
    callback_context.state[_CLEAN_INPUT_KEY] = digest
    return None


async def model_armor_after_model(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
    **kwargs,
) -> LlmResponse | None:
    """Output guardrail: catches PII/sensitive data leaks in model responses.

    ADK calls this AFTER receiving a response from the LLM.
    - Return LlmResponse → original response is REPLACED with this one.
    - Return None → original response passes through unchanged.

    Args:
        callback_context: ADK callback context with agent info.
        llm_response: The raw LLM response to inspect.

    Returns:
        Replacement LlmResponse if output is blocked, None to pass through.
    """
    # Token streaming: ADK runs this callback on every partial chunk too. Scan
    # only the final aggregated response (one call per model turn, on the whole
    # text); a block then retracts what was streamed (see redact_chunk).
    if llm_response.partial is True:
        return None

    service = get_model_armor_service()
    if service is None:
        # Model Armor disabled or misconfigured — pass through
        _count_scan("output", "off")
        return None

    response_text = _extract_response_text(llm_response)
    if not response_text:
        # No text to scan (e.g., tool call response)
        _count_scan("output", "skipped")
        return None

    agent_name = callback_context.agent_name
    logger.info(
        "[ModelArmor] Scanning output for agent=%s text_len=%d",
        agent_name,
        len(response_text),
    )

    started = time.perf_counter()
    verdict = await asyncio.to_thread(service.sanitize_response, response_text)
    _record_scan(callback_context, "output", started, verdict, _OUTPUT_FILTERS)

    if verdict.is_blocked:
        logger.warning(
            "[ModelArmor] OUTPUT BLOCKED for agent=%s filters=%s state=%s",
            agent_name,
            verdict.matched_filters,
            verdict.filter_match_state,
        )
        return _make_blocked_response(_OUTPUT_BLOCKED_MESSAGE)
    if _refused_for_skipped_filters(verdict, agent_name, "output", _OUTPUT_FILTERS):
        return _make_blocked_response(_OUTPUT_BLOCKED_MESSAGE)

    logger.debug(
        "[ModelArmor] Output clean for agent=%s state=%s",
        agent_name,
        verdict.filter_match_state,
    )
    return None
