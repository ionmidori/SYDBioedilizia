"""The extra fields of a log line are masked and bounded like its message; numbers and ids stay."""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from src.core.logger import MAX_LOG_TEXT, JsonFormatter

EMAIL = "mario.rossi@example.com"
PHONE = "+39 333 444 5556"
REQUEST_ID = "0b0e7c1a-1234-4567-89ab-0123456789ab"  # what the middleware generates
TOKEN = "Bearer tokenaaa.tokenbbb.tokenccc"


def _reject_constant(name: str) -> None:
    raise AssertionError(f"{name} is not valid JSON")


def _line(**extra: object) -> dict[str, Any]:
    record = logging.LogRecord("t", logging.ERROR, __file__, 1, "x", (), None)
    record.__dict__.update(extra)
    return json.loads(JsonFormatter().format(record), parse_constant=_reject_constant)


def test_personal_data_in_an_extra_field_is_masked() -> None:
    body = _line(error=f"da {EMAIL}, tel {PHONE}; {TOKEN}")
    assert body["error"].startswith("da [EMAIL], tel")
    assert "[PHONE]" in body["error"] and "Bearer [TOKEN]" in body["error"]


@pytest.mark.parametrize(
    "value",
    [[EMAIL, PHONE], (TOKEN,), {EMAIL}, {"a": {"b": [{"c": f"{EMAIL} {TOKEN}"}]}}, {EMAIL: 1}, ValueError(EMAIL)],
    ids=["list", "tuple", "set", "nested", "key", "object"],
)
def test_personal_data_in_nested_values_is_masked(value: object) -> None:
    text = json.dumps(_line(detail=value))
    for piece in ("mario", "333 444", "tokenaaa"):
        assert piece not in text


def test_a_long_extra_text_is_bounded() -> None:
    assert len(_line(detail="riga di log\n" * 20_000)["detail"]) < MAX_LOG_TEXT + 100


def test_a_large_extra_container_is_bounded() -> None:
    body = _line(detail=[f"voce {EMAIL}"] * 20_000)
    assert len(json.dumps(body["detail"])) < 2 * MAX_LOG_TEXT
    assert "mario" not in body["detail"]


def test_numbers_and_flags_are_unchanged() -> None:
    values = {"status_code": 200, "duration_ms": 12345678.91, "epoch": 1798012345678, "ok": True, "none": None,
              "nested": {"bytes": 123456789, "ms": [1.5, 20260101]}}
    body = _line(**values)
    assert {k: body[k] for k in values} == values


def test_amounts_and_dates_keep_their_text() -> None:
    moment = datetime(2026, 12, 23, 10, 30, tzinfo=UTC)
    body = _line(total=Decimal("12345678.90"), at=moment)
    assert body["total"] == "12345678.90"
    assert body["at"] == str(moment)


def test_ids_with_many_digits_are_unchanged() -> None:
    ids = {
        "trace_id": "0123456789abcdef0123456789abcdef", "quote_number": "SYD-2026-0001", "reference": "SYD-2026-0001",
        "outbox_id": "submit_1234567890ab", "room_id": "12345678abcd", "sections": ["12345678abcd"],
        "file_path": "user-uploads/x/ab12345678cd.jpg", "path": "/internal/submit_1234567890ab",
        "claimed_by": "aB12345678cD", "skus": ["DEM-0012345"], "nested": {"room_ids": ["1234567890ab"]},
    }
    body = _line(**ids)
    assert {k: body[k] for k in ids} == ids


def test_an_email_in_an_id_field_is_masked() -> None:
    assert _line(record_id=EMAIL)["record_id"] == "[EMAIL]"


def test_a_phone_number_field_is_not_an_id() -> None:
    assert "333" not in _line(phone_number=PHONE)["phone_number"]


def test_the_fields_read_by_cloud_logging_are_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core import logger as log_module

    monkeypatch.setattr(log_module, "get_request_id", lambda: REQUEST_ID)
    monkeypatch.setattr(log_module, "get_session_ref", lambda: "12345678")
    body = _line(event="chat_turn_timing", cold_start=False)
    assert (body["severity"], body["request_id"], body["session_ref"]) == ("ERROR", REQUEST_ID, "12345678")
    assert (body["event"], body["cold_start"]) == ("chat_turn_timing", False)


def test_the_line_is_valid_json_for_any_value() -> None:
    loop: dict[object, object] = {("a", 1): float("nan")}
    loop["self"] = loop
    deep: list[object] = []
    for _ in range(5_000):
        deep = [deep]
    body = _line(loop=loop, deep=deep, inf=float("inf"))
    assert body["inf"] == "inf"
