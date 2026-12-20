"""Loader for the curated SYD Bioedilizia custom vocabulary used by STT."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

MAX_VOCABULARY_TERMS = 100
MAX_TERM_LENGTH = 80
DEFAULT_VOCABULARY_PATH = Path(__file__).resolve().parent.parent / "data" / "transcribe_vocabulary.json"


def load_transcribe_vocabulary(path: Path | None = None) -> tuple[str, ...]:
    """Load, validate, trim, and deduplicate custom vocabulary terms from JSON.

    Raises:
        ValueError: If the JSON schema is invalid, a term exceeds
            ``MAX_TERM_LENGTH``, or the unique term count exceeds
            ``MAX_VOCABULARY_TERMS``.
    """
    source = path or DEFAULT_VOCABULARY_PATH
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Vocabulary file root must be a JSON object.")

    raw_terms = payload.get("terms")
    if not isinstance(raw_terms, list):
        raise ValueError("Vocabulary 'terms' field must be a list of strings.")

    seen: set[str] = set()
    cleaned: list[str] = []
    for entry in raw_terms:
        if not isinstance(entry, str):
            raise ValueError("Every vocabulary entry must be a string.")
        term = entry.strip()
        if not term:
            continue
        if len(term) > MAX_TERM_LENGTH:
            raise ValueError(f"Vocabulary term exceeds {MAX_TERM_LENGTH} characters: {term!r}")
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(term)

    if len(cleaned) > MAX_VOCABULARY_TERMS:
        raise ValueError(
            f"Vocabulary size ({len(cleaned)}) exceeds maximum recommended cap ({MAX_VOCABULARY_TERMS})."
        )
    return tuple(cleaned)


@lru_cache(maxsize=1)
def get_transcribe_vocabulary() -> tuple[str, ...]:
    """Return the cached default SYD Bioedilizia custom vocabulary tuple."""
    return load_transcribe_vocabulary()
