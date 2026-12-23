"""The email searches of the RAG text and of the agent's reply: same matches as the plain
patterns below, in a time proportional to the text."""
from __future__ import annotations

import random
import re
import time

import pytest
from src.adk import filters
from src.adk.filters import _MASKED_REPLY, StreamingOutputGuard, filter_agent_output
from src.tools.rag_tools import _redact_pii

_PLAIN_RAG = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PLAIN_REPLY = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE | re.DOTALL)

COMPANY = "sydbioedilizia@gmail.com"
_CASES = [
    "", "nessuna email", "a@b", "a@b.c", "@b.it", "a@.it", "a@@b.it",
    "Scrivi a mario@example.com.", "Scrivi a mario@example.com...", "MARIO.Rossi@Example.COM",
    "mario+casa@mail.example.co.uk", "%x@b.it", "..mario@b.it", "-a@b.it-", "a@b-c.it",
    "a@b.it+c@d.it", "a@b.it-c@d.it", "a@b.it.c@d.it", "a@b.it,c@d.it", "a@b.it;c@d.it", "a@b@c.it", "a@b.it@c.it",
    "èmario@b.it", "èmario.rossi@b.it", "mario@b.itè", "mario@b.it_x", "mario@b.it1", "a@b.it1c@d.it", "a@b.it\nc@d.it",
    f"{COMPANY}+mario@example.com", f"{COMPANY}.evil.io", f"<{COMPANY}>",
]
_RANDOM = random.Random(7)
_CASES += ["".join(_RANDOM.choices("ab1.@+-_% èZ", weights=[6, 6, 1, 4, 4, 1, 1, 1, 1, 1, 1, 1], k=30))
           for _ in range(5_000)]


def test_rag_text_masks_the_same_emails_as_the_plain_pattern() -> None:
    for text in _CASES:
        assert _redact_pii(text) == _PLAIN_RAG.sub("[EMAIL_REDACTED]", text), text


def test_the_reply_search_finds_the_same_emails_as_the_plain_pattern() -> None:
    for text in _CASES:
        found = [m.span() for m in filters._find_emails(text)]
        assert found == [m.span() for m in _PLAIN_REPLY.finditer(text)], text


@pytest.mark.parametrize("unit", ["a", "a.", "a@", "a@a.", "a-"])
def test_rag_text_is_masked_fast_when_long(unit: str) -> None:
    text = "a@" + unit * (80_000 // len(unit))
    start = time.perf_counter()
    _redact_pii(text)
    assert time.perf_counter() - start < 3  # normally milliseconds


@pytest.mark.parametrize("unit", ["a", "a.", "a@", "a@a.", "a-"])
def test_the_reply_search_is_fast_when_long(unit: str) -> None:
    text = "a@" + unit * (40_000 // len(unit))
    start = time.perf_counter()
    list(filters._EMAIL_PATTERN.finditer(text))
    assert time.perf_counter() - start < 3  # normally milliseconds


@pytest.mark.parametrize("joint", ["+", "-", ".", ",", " "])
async def test_another_email_joined_to_the_company_one_is_masked(joint: str) -> None:
    assert await filter_agent_output(f"Scrivi a {COMPANY}{joint}mario@example.com") == _MASKED_REPLY


@pytest.mark.parametrize("size", [1, 3, 7])
def test_streaming_shows_the_company_email_and_hides_the_others(size: int) -> None:
    def stream(text: str) -> tuple[str, bool]:
        guard = StreamingOutputGuard()
        shown = "".join(guard.feed(text[i:i + size]) for i in range(0, len(text), size))
        return shown + guard.finish(), guard.tripped

    ok = f"Puoi scriverci a {COMPANY}. Ti rispondiamo entro un giorno lavorativo, anche per un sopralluogo."
    assert stream(ok) == (ok, False)
    shown, tripped = stream("Il cliente si chiama Mario, la sua email è mario.rossi@example.com, scrivigli pure.")
    assert tripped
    assert "@" not in shown and "rossi" not in shown
