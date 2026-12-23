"""Log text and validation errors stay bounded: size of a line, and time to redact it."""
from __future__ import annotations

import json
import logging
import sys
import time

import pytest
from fastapi.exceptions import RequestValidationError
from main import (
    MAX_MEDIA_METADATA_KEY_LENGTH,
    MAX_VALIDATION_LOC_LENGTH,
    ChatRequest,
    validation_exception_handler,
)
from pydantic import ValidationError
from src.core import logger as log_module
from src.core.logger import MAX_LOG_TEXT, JsonFormatter, _redact

_BODY = {"messages": [{"role": "user", "content": "ciao"}], "sessionId": "chat-1"}
_EDGE = MAX_LOG_TEXT // 2


@pytest.mark.parametrize("pattern", ["_EMAIL_RE", "_PHONE_RE", "_JWT_RE", "_UUID_RE"])
@pytest.mark.parametrize("unit", ["a", "a.", "1", " ", "Bearer ", "a-", "a@"])
def test_redaction_patterns_are_fast_on_long_text(pattern: str, unit: str) -> None:
    text = unit * (40_000 // len(unit))
    start = time.perf_counter()
    getattr(log_module, pattern).sub("", text)
    assert time.perf_counter() - start < 2  # normally milliseconds


@pytest.mark.parametrize(
    "email",
    ["a@b.com", "mario.rossi+casa@mail.example.co.uk", "m_r-1@sub-domain.example.it", "x" * 300 + "_mario@example.com",
     "mario@" + "d" * 70 + ".it"],
)
def test_emails_are_redacted(email: str) -> None:
    assert _redact(f"da <{email}>, ok") == "da <[EMAIL]>, ok"


@pytest.mark.parametrize("joint", ["+", "-", ".", "_", "..", ",", " "])
def test_emails_joined_to_each_other_are_both_redacted(joint: str) -> None:
    out = _redact(f"a@example.com{joint}mario@example.org")
    assert "mario" not in out and "a@" not in out


def test_the_full_stop_after_an_email_stays() -> None:
    assert _redact("Scrivi a mario@example.com. Grazie") == "Scrivi a [EMAIL]. Grazie"


def test_a_token_with_many_digits_is_redacted_whole() -> None:
    assert _redact("Bearer aaa.b1234567c.sig ok") == "Bearer [TOKEN] ok"


def test_long_text_keeps_its_start_and_its_end() -> None:
    out = _redact("inizio " + "riga di log\n" * 10_000 + " fine")
    assert out.startswith("inizio ")
    assert out.endswith(" fine")
    assert len(out) < MAX_LOG_TEXT + 100


def test_long_traceback_keeps_the_exception_line() -> None:
    try:
        raise ValueError("x " * MAX_LOG_TEXT + "causa finale")
    except ValueError:
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "errore", (), sys.exc_info())
    body = json.loads(JsonFormatter().format(record))
    assert body["exception"].startswith("Traceback")
    assert body["exception"].endswith("causa finale")


@pytest.mark.parametrize("shift", range(0, 45))
def test_personal_data_across_the_cut_is_not_left_in_part(shift: int) -> None:
    """Whatever point of the email, phone or token the cut falls on, no piece is written."""
    for secret in ("mariorossi@example.com", "header Bearer tokenaaa.tokenbbb.tokenccc", "+39 333 444 5556"):
        head = "; " * _EDGE
        cut_at_head = head[: _EDGE - shift] + secret + " ;" * MAX_LOG_TEXT
        cut_at_tail = "; " * MAX_LOG_TEXT + secret + (" ;" * _EDGE)[: _EDGE - shift]
        for text in (cut_at_head, cut_at_tail):
            out = _redact(text)
            for piece in ("mario", "rossi", "example", "token", "333", "444", "555"):
                assert piece not in out


async def _handle(body: dict) -> tuple[dict, str]:
    with pytest.raises(ValidationError) as caught:
        ChatRequest.model_validate(body)
    errors = [{**e, "loc": ("body", *e["loc"])} for e in caught.value.errors()]
    records: list[str] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    log = logging.getLogger("main")
    handler = _Capture()
    log.addHandler(handler)
    try:
        response = await validation_exception_handler(None, RequestValidationError(errors))  # type: ignore[arg-type]
    finally:
        log.removeHandler(handler)
    assert response.status_code == 422
    return json.loads(bytes(response.body)), records[0]


async def test_a_metadata_key_too_long_is_refused_with_a_short_location() -> None:
    key = "https://storage.example.com/" + "k" * MAX_MEDIA_METADATA_KEY_LENGTH
    body, logged = await _handle({**_BODY, "mediaMetadata": {key: {}}})
    loc = body["detail"]["errors"][0]["loc"]
    assert loc[:2] == ["body", "mediaMetadata"]
    assert all(len(part) <= MAX_VALIDATION_LOC_LENGTH + 1 for part in loc)
    assert "k" * (MAX_VALIDATION_LOC_LENGTH + 1) not in logged


async def test_a_short_location_is_unchanged() -> None:
    body, _ = await _handle({**_BODY, "messages": [{"role": "nobody", "content": "x"}]})
    assert body["detail"]["errors"][0]["loc"] == ["body", "messages", 0, "role"]


async def test_too_many_metadata_entries_are_one_error() -> None:
    body, _ = await _handle({**_BODY, "mediaMetadata": dict.fromkeys(map(str, range(1000)), 1)})
    assert [e["loc"] for e in body["detail"]["errors"]] == [["body", "mediaMetadata"]]


def test_metadata_accepts_every_file_of_a_turn_and_no_more() -> None:
    url = "https://storage.googleapis.com/bucket/user-uploads/" + "u" * 1400
    entries: dict[str, dict] = {f"{url}{i:02}": {"mimeType": "image/jpeg"} for i in range(20)}
    ChatRequest.model_validate({**_BODY, "mediaMetadata": entries})
    with pytest.raises(ValidationError):
        ChatRequest.model_validate({**_BODY, "mediaMetadata": {**entries, "one-more": {}}})
