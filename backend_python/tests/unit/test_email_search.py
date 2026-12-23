"""The email searches of the RAG text: same matches as the plain
pattern below, in a time proportional to the text."""
from __future__ import annotations

import random
import re
import time

import pytest
from src.tools.rag_tools import _redact_pii

_PLAIN_RAG = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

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


@pytest.mark.parametrize("unit", ["a", "a.", "a@", "a@a.", "a-"])
def test_rag_text_is_masked_fast_when_long(unit: str) -> None:
    text = "a@" + unit * (80_000 // len(unit))
    start = time.perf_counter()
    _redact_pii(text)
    assert time.perf_counter() - start < 3  # normally milliseconds
