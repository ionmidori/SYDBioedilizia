"""Events of the content checks: a closed set of classes, never the text of an error."""
import logging
from unittest.mock import MagicMock, patch

import pytest
import requests
from google.api_core.exceptions import (
    BadRequest,
    DeadlineExceeded,
    Forbidden,
    GatewayTimeout,
    InternalServerError,
    InvalidArgument,
    NotFound,
    PermissionDenied,
    ResourceExhausted,
    RetryError,
    ServiceUnavailable,
    TooManyRequests,
    Unauthenticated,
)
from google.auth.exceptions import RefreshError, TransportError
from src.services.model_armor import document_scan
from src.services.model_armor.armor_events import classify_error
from src.services.model_armor.model_armor_client import ModelArmorService, SanitizationVerdict

SECRET = "mario@example.com"


def _service(error: Exception) -> ModelArmorService:
    client = MagicMock()
    client.sanitize_user_prompt.side_effect = error
    client.sanitize_model_response.side_effect = error
    with patch.object(ModelArmorService, "_create_client", return_value=client):
        return ModelArmorService(project_id="p", location="europe-west1", template_id="t")


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", "") == name]


@pytest.mark.parametrize(("exc", "expected"), [
    (ResourceExhausted("x"), "quota"), (PermissionDenied("x"), "permission"),
    (Unauthenticated("x"), "permission"), (NotFound("x"), "not_found"),
    (InvalidArgument("x"), "invalid_input"), (DeadlineExceeded("x"), "timeout"),
    (ServiceUnavailable("x"), "unavailable"), (RuntimeError("x"), "unexpected"),
    # The REST transport raises the HTTP classes, not their gRPC subclasses.
    (TooManyRequests("x"), "quota"), (Forbidden("x"), "permission"), (BadRequest("x"), "invalid_input"),
    (GatewayTimeout("x"), "timeout"), (InternalServerError("x"), "unavailable"),
    # Below the API: credentials and network.
    (RefreshError("x"), "permission"), (TransportError("x"), "unavailable"),
    (requests.ReadTimeout("x"), "timeout"), (requests.ConnectTimeout("x"), "timeout"),
    (requests.ConnectionError("x"), "unavailable"),
])
def test_classify_error(exc, expected):
    assert classify_error(exc) == expected


def test_retry_error_uses_its_cause():
    assert classify_error(RetryError("x", cause=ResourceExhausted("y"))) == "quota"


def test_retry_error_without_a_cause_is_a_timeout():
    assert classify_error(RetryError("x", cause=None)) == "timeout"


@pytest.mark.parametrize(("method", "content", "phase"), [
    ("sanitize_prompt", "ciao", "input"), ("sanitize_response", "ciao", "output"), ("sanitize_pdf", b"%PDF", "pdf"),
])
@pytest.mark.parametrize(("error", "error_class"), [
    (InvalidArgument(SECRET), "invalid_input"), (ServiceUnavailable(SECRET), "unavailable"),
    (RefreshError(SECRET), "permission"),
])
def test_event_never_carries_the_error_text(caplog, method, content, phase, error, error_class):
    verdict = getattr(_service(error), method)(content)

    [record] = _events(caplog, "model_armor_scan_failed")
    assert record.phase == phase and record.error_class == error_class
    assert verdict.error_class == error_class
    assert SECRET not in caplog.text


def test_a_bug_is_reported_as_unexpected_and_never_raises(caplog):
    verdict = _service(RuntimeError("boom")).sanitize_prompt("ciao")

    assert verdict.filter_match_state == "UNEXPECTED_ERROR" and verdict.error_class == "unexpected"
    [record] = _events(caplog, "model_armor_scan_failed")
    assert record.error_class == "unexpected"


# ── Documents ────────────────────────────────────────────────────────────────


def _scan(**fields) -> None:
    service = MagicMock()
    service.sanitize_pdf.return_value = SanitizationVerdict(
        **{"is_blocked": False, "filter_match_state": "NO_MATCH_FOUND", "matched_filters": {},
           "raw_response": None, **fields}
    )
    document_scan._scan_sync(service, b"%PDF")


def test_an_attack_in_a_document_is_a_blocked_event(caplog):
    _scan(matched_filters={"pi_and_jailbreak": "MATCH_FOUND"}, is_blocked=True)
    [record] = _events(caplog, "model_armor_blocked")
    assert record.phase == "pdf"


def test_an_incomplete_document_scan_is_a_skipped_filter_event(caplog):
    _scan(invocation_result="PARTIAL", executed_filters=("csam",))
    [record] = _events(caplog, "model_armor_filter_skipped")
    assert record.phase == "pdf"


def test_a_document_to_split_is_not_an_event(caplog):
    # Too many images for one scan: it is split and scanned part by part, as designed.
    _scan(skipped_filters=("pi_and_jailbreak",))
    assert _events(caplog, "model_armor_filter_skipped") == []
