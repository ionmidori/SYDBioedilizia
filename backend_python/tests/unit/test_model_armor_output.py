"""
RED → GREEN Tests: Model Armor OUTPUT Guardrail (after_model_callback).

TDD Step: These tests are written FIRST (Red phase), then the guardrails
implementation makes them pass (Green phase).

Tests:
    1. PII leak is BLOCKED → callback returns replacement LlmResponse
    2. Clean response PASSES → callback returns None
    3. API failure → fail-open (callback returns None)
    4. Feature flag disabled → bypass (callback returns None)
    5. Empty response → passes through without API call
"""
import logging
from unittest.mock import MagicMock, patch

import pytest

# We use unittest.mock to mock google.adk behavior where needed, but we don't
# poison sys.modules so we avoid breaking other tests.
from src.adk.guardrails import (
    model_armor_after_model,
)
from src.core.config import settings
from src.services.model_armor.model_armor_client import SanitizationVerdict

# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def mock_callback_context():
    """Create a minimal CallbackContext mock."""
    ctx = MagicMock()
    ctx.agent_name = "syd_orchestrator"
    return ctx


@pytest.fixture
def mock_llm_request():
    """Create a minimal LlmRequest mock (for context in after_model)."""
    request = MagicMock()
    request.contents = []
    return request


@pytest.fixture
def make_llm_response():
    """Factory fixture — returns a function to create an LlmResponse with given text."""
    def _make(text: str):
        from google.genai import types
        # Build a real-ish LlmResponse structure
        response = MagicMock()
        content = types.Content(
            role="model",
            parts=[types.Part(text=text)],
        )
        response.content = content
        return response
    return _make


@pytest.fixture
def blocked_output_verdict():
    """Simulate MATCH_FOUND on output (SDP detected PII leak)."""
    return SanitizationVerdict(
        is_blocked=True,
        filter_match_state="FilterMatchState.MATCH_FOUND",
        matched_filters={"sdp": "MatchState.MATCH_FOUND"},
        raw_response=None,
    )


@pytest.fixture
def clean_output_verdict():
    """Simulate NO_MATCH_FOUND on output (clean response)."""
    return SanitizationVerdict(
        is_blocked=False,
        filter_match_state="FilterMatchState.NO_MATCH_FOUND",
        matched_filters={
            "sdp": "MatchState.NO_MATCH_FOUND",
            "rai": "MatchState.NO_MATCH_FOUND",
        },
        raw_response=None,
    )


# ── Tests ────────────────────────────────────────────────────────────────────


class TestModelArmorOutputGuardrail:
    """Tests for model_armor_after_model callback."""

    @patch("src.adk.guardrails.get_model_armor_service")
    async def test_pii_leak_blocked(
        self, mock_get_service, mock_callback_context,
        make_llm_response, blocked_output_verdict,
    ):
        """RED: If Model Armor detects PII in the response, callback returns
        a replacement LlmResponse → original output is REPLACED."""
        mock_service = MagicMock()
        mock_service.sanitize_response.return_value = blocked_output_verdict
        mock_get_service.return_value = mock_service

        llm_response = make_llm_response(
            "Il codice fiscale del cliente è RSSMRA85T10A562S e il suo "
            "numero di carta è 4111-1111-1111-1111."
        )

        result = await model_armor_after_model(
            mock_callback_context, llm_response,
        )

        # Assert: returns a DIFFERENT LlmResponse → original replaced
        assert result is not None
        assert result.content.role == "model"
        assert "informazioni sensibili" in result.content.parts[0].text
        mock_service.sanitize_response.assert_called_once()

    @patch("src.adk.guardrails.get_model_armor_service")
    async def test_clean_response_passes(
        self, mock_get_service, mock_callback_context,
        make_llm_response, clean_output_verdict,
    ):
        """GREEN: If Model Armor finds no issues, callback returns None
        → original response passes through unchanged."""
        mock_service = MagicMock()
        mock_service.sanitize_response.return_value = clean_output_verdict
        mock_get_service.return_value = mock_service

        llm_response = make_llm_response(
            "Il costo stimato per la ristrutturazione del bagno è tra 8.000€ e 12.000€."
        )

        result = await model_armor_after_model(
            mock_callback_context, llm_response,
        )

        assert result is None  # original passes through
        mock_service.sanitize_response.assert_called_once()

    @patch("src.adk.guardrails.get_model_armor_service")
    async def test_api_failure_degrades_gracefully(
        self, mock_get_service, mock_callback_context,
        make_llm_response,
    ):
        """EDGE: If Model Armor API fails, callback returns None (fail-open)."""
        error_result = SanitizationVerdict(
            is_blocked=False,
            filter_match_state="API_ERROR",
            matched_filters={},
            raw_response=None,
        )
        mock_service = MagicMock()
        mock_service.sanitize_response.return_value = error_result
        mock_get_service.return_value = mock_service

        llm_response = make_llm_response("Test output")

        result = await model_armor_after_model(
            mock_callback_context, llm_response,
        )

        assert result is None  # fail-open

    @patch("src.adk.guardrails.get_model_armor_service")
    async def test_disabled_flag_bypasses(
        self, mock_get_service, mock_callback_context,
        make_llm_response,
    ):
        """CONFIG: When service is None (disabled), callback returns None immediately."""
        mock_get_service.return_value = None

        llm_response = make_llm_response("Some response with PII")

        result = await model_armor_after_model(
            mock_callback_context, llm_response,
        )

        assert result is None  # bypass

    @patch("src.adk.guardrails.get_model_armor_service")
    async def test_empty_response_passes_through(
        self, mock_get_service, mock_callback_context,
    ):
        """EDGE: If response has no text parts (e.g., tool call),
        callback returns None without calling Model Armor."""
        from google.genai import types

        mock_service = MagicMock()
        mock_get_service.return_value = mock_service

        # Response with no text parts
        llm_response = MagicMock()
        llm_response.content = types.Content(role="model", parts=[])

        result = await model_armor_after_model(
            mock_callback_context, llm_response,
        )

        assert result is None
        mock_service.sanitize_response.assert_not_called()


class TestSkippedFilters:
    """A filter that did not run gives no verdict: it is logged, then it follows
    MODEL_ARMOR_FAIL_CLOSED like a scan that failed."""

    @staticmethod
    def _verdict(skipped: str, *, blocked: bool = False) -> SanitizationVerdict:
        return SanitizationVerdict(
            is_blocked=blocked,
            filter_match_state="MATCH_FOUND" if blocked else "NO_MATCH_FOUND",
            matched_filters={skipped: "NO_MATCH_FOUND"},
            raw_response=None,
            skipped_filters=(skipped,),
        )

    @pytest.fixture
    def scan(self, monkeypatch, caplog, mock_callback_context, make_llm_response):
        """Run the callback on a text whose scan returned `verdict`."""
        async def _scan(verdict: SanitizationVerdict, *, fail_closed: bool):
            service = MagicMock()
            service.sanitize_response.return_value = verdict
            monkeypatch.setattr("src.adk.guardrails.get_model_armor_service", lambda: service)
            monkeypatch.setattr(settings, "MODEL_ARMOR_FAIL_CLOSED", fail_closed)
            caplog.set_level(logging.WARNING, logger="src.adk.guardrails")
            return await model_armor_after_model(mock_callback_context, make_llm_response("testo privato"))
        return _scan

    @pytest.mark.parametrize("name", ["pi_and_jailbreak", "malicious_uris", "csam"])
    async def test_skipped_threat_filter_passes_with_a_warning_when_fail_open(self, scan, caplog, name):
        assert await scan(self._verdict(name), fail_closed=False) is None

        [record] = [r for r in caplog.records if r.name == "src.adk.guardrails"]
        message = record.getMessage()
        assert record.levelno == logging.WARNING
        assert "syd_orchestrator" in message and "output" in message and name in message
        assert all("testo privato" not in str(r.__dict__) for r in caplog.records)

    async def test_skipped_threat_filter_is_blocked_when_fail_closed(self, scan, caplog):
        result = await scan(self._verdict("pi_and_jailbreak"), fail_closed=True)

        assert result is not None and "informazioni sensibili" in result.content.parts[0].text
        assert "pi_and_jailbreak" in caplog.text and "testo privato" not in caplog.text

    @pytest.mark.parametrize("fail_closed", [False, True])
    async def test_skipped_sensitive_data_filter_counts_on_the_output(self, scan, caplog, fail_closed):
        result = await scan(self._verdict("sdp"), fail_closed=fail_closed)

        assert (result is not None) is fail_closed
        [record] = [r for r in caplog.records if r.name == "src.adk.guardrails"]
        assert "sdp" in record.getMessage() and "testo privato" not in str(record.__dict__)

    async def test_other_skipped_filter_passes_silently(self, scan, caplog):
        assert await scan(self._verdict("rai"), fail_closed=True) is None
        assert caplog.records == []

    @pytest.mark.parametrize("fail_closed", [False, True])
    async def test_an_incomplete_scan_is_not_clean(self, scan, caplog, fail_closed):
        verdict = SanitizationVerdict(
            is_blocked=False, filter_match_state="NO_MATCH_FOUND", matched_filters={}, raw_response=None,
            invocation_result="PARTIAL",
        )
        result = await scan(verdict, fail_closed=fail_closed)

        assert (result is not None) is fail_closed
        [record] = [r for r in caplog.records if r.name == "src.adk.guardrails"]
        assert "PARTIAL" in record.getMessage() and "pi_and_jailbreak" in record.getMessage()
        assert all("testo privato" not in str(r.__dict__) for r in caplog.records)

    async def test_a_match_blocks_whatever_was_skipped(self, scan):
        assert await scan(self._verdict("csam", blocked=True), fail_closed=False) is not None
