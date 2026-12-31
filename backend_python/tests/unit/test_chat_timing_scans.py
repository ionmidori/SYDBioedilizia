"""A chat turn that answered without one content check that worked is reported.

Driven through the real guardrail callbacks: the count is right only if they feed it.
"""
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from src.adk.guardrails import model_armor_after_model, model_armor_before_model
from src.core import chat_timing
from src.core.chat_timing import TurnTiming, start_turn
from src.core.config import settings
from src.services.model_armor.model_armor_client import SanitizationVerdict

OK = SanitizationVerdict(False, "NO_MATCH_FOUND", {}, None)
BLOCKED = SanitizationVerdict(True, "MATCH_FOUND", {"pi_and_jailbreak": "MATCH_FOUND"}, None)
FAILED = SanitizationVerdict(False, "API_ERROR", {}, None, error_class="unavailable")
INCOMPLETE = SanitizationVerdict(False, "NO_MATCH_FOUND", {}, None, invocation_result="FAILURE")


@pytest.fixture(autouse=True)
def _turn_context(monkeypatch, caplog):
    monkeypatch.setattr(settings, "MODEL_ARMOR_FAIL_CLOSED", False)
    caplog.set_level(logging.INFO)
    token = chat_timing._current_turn.set(None)
    yield
    chat_timing._current_turn.reset(token)


@pytest.fixture
def turn(monkeypatch):
    """Run one turn through the callbacks, then emit it."""
    async def _turn(
        prompt: SanitizationVerdict | None, response: SanitizationVerdict | None,
        *, text: str = "Quanto costa?", output_tokens: int = 12,
    ) -> TurnTiming:
        service = None
        if prompt is not None:
            service = MagicMock()
            service.sanitize_prompt.return_value = prompt
            service.sanitize_response.return_value = response
        monkeypatch.setattr("src.adk.guardrails.get_model_armor_service", lambda: service)
        timing = start_turn("s1")
        message = types.Content(role="user", parts=[types.Part(text=text)] if text else [])
        ctx = SimpleNamespace(agent_name="triage", invocation_id="i1", state={}, user_content=message)
        timing.llm_started("i1:triage", agent="triage", model="model-x")
        refused = await model_armor_before_model(ctx, SimpleNamespace(contents=[message]))
        timing.llm_finished("i1:triage", output_tokens=0 if refused else output_tokens)
        if not refused and response is not None or prompt is None:
            reply = types.Content(role="model", parts=[types.Part(text="Dipende.")])
            await model_armor_after_model(ctx, LlmResponse(content=reply))
        timing.emit()
        return timing
    return _turn


def _reasons(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.reason for r in caplog.records if getattr(r, "event", "") == "model_armor_unprotected_turn"]


def _counts(caplog: pytest.LogCaptureFixture) -> tuple[int, int, int]:
    [line] = [r for r in caplog.records if getattr(r, "event", "") == "chat_turn_timing"]
    return line.scans_ok, line.scans_failed, line.scans_off


async def test_all_scans_failed_emits_failed(turn, caplog):
    await turn(FAILED, FAILED)
    assert _reasons(caplog) == ["failed"]
    assert _counts(caplog) == (0, 2, 0)


async def test_scans_whose_filters_did_not_run_count_as_failed(turn, caplog):
    await turn(INCOMPLETE, INCOMPLETE)
    assert _reasons(caplog) == ["failed"]
    skipped = [r.phase for r in caplog.records if getattr(r, "event", "") == "model_armor_filter_skipped"]
    assert skipped == ["input", "output"]


async def test_service_none_emits_off(turn, caplog):
    await turn(None, None)
    assert _reasons(caplog) == ["off"]
    assert _counts(caplog) == (0, 0, 2)


def test_no_callback_emits_missing(caplog):
    timing = start_turn("s1")
    timing.llm_started("k", agent="triage", model="model-x")
    timing.llm_finished("k", output_tokens=12)
    timing.emit()
    assert _reasons(caplog) == ["missing"]


async def test_one_ok_scan_emits_nothing(turn, caplog):
    await turn(OK, FAILED)
    assert _reasons(caplog) == []
    assert _counts(caplog) == (1, 1, 0)


async def test_blocked_input_emits_nothing(turn, caplog):
    timing = await turn(BLOCKED, OK)
    assert timing.llm_calls and _reasons(caplog) == []
    [event] = [r for r in caplog.records if getattr(r, "event", "") == "model_armor_blocked"]
    assert event.phase == "input"


async def test_blocked_output_emits_nothing(turn, caplog):
    await turn(FAILED, BLOCKED)
    assert _reasons(caplog) == []


async def test_an_answer_withheld_because_the_check_failed_emits_nothing(turn, caplog, monkeypatch):
    monkeypatch.setattr(settings, "MODEL_ARMOR_FAIL_CLOSED", True)
    withheld = SanitizationVerdict(True, "API_ERROR", {}, None, error_class="unavailable")
    await turn(OK, withheld, text="")
    assert _reasons(caplog) == []
    assert _counts(caplog) == (0, 1, 0)
    # Not an attack: nothing was found.
    assert not [r for r in caplog.records if getattr(r, "event", "") == "model_armor_blocked"]


async def test_turn_without_output_emits_nothing(turn, caplog):
    await turn(FAILED, None, output_tokens=0)
    assert _reasons(caplog) == []


def test_the_tokens_of_a_helper_model_are_not_a_reply(caplog):
    # A helper call (e.g. reading a photo) sends nothing to the client and has no callback.
    timing = start_turn("s1")
    timing.add_internal_llm(service="vision", model="model-x", duration_ms=1, output_tokens=12)
    timing.emit()
    assert _reasons(caplog) == []


async def test_a_photo_without_text_cut_before_the_reply_emits_nothing(turn, caplog):
    # The input check ran and had no text to scan: it is not a detached callback.
    await turn(OK, None, text="")
    assert _reasons(caplog) == []
