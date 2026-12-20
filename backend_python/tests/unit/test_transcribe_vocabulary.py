"""Unit tests for the SYD Bioedilizia custom STT vocabulary and loader."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from src.services.transcribe_vocabulary import (
    MAX_VOCABULARY_TERMS,
    get_transcribe_vocabulary,
    load_transcribe_vocabulary,
)


def test_vocabulary_loads_non_empty_tuple_within_recommended_cap():
    terms = get_transcribe_vocabulary()
    assert isinstance(terms, tuple)
    assert 0 < len(terms) <= MAX_VOCABULARY_TERMS == 100


def test_vocabulary_has_no_duplicates_or_blank_entries():
    terms = get_transcribe_vocabulary()
    seen: set[str] = set()
    for term in terms:
        stripped = term.strip()
        assert stripped == term
        assert len(stripped) > 0
        assert len(stripped) <= 80
        lowered = stripped.casefold()
        assert lowered not in seen, f"Duplicate vocabulary term: {term!r}"
        seen.add(lowered)


def test_vocabulary_contains_core_syd_renovation_terms():
    terms = set(get_transcribe_vocabulary())
    required = {
        "SYD Bioedilizia",
        "massetto",
        "cartongesso",
        "gres porcellanato",
        "battiscopa",
        "controsoffitto",
        "piatto doccia",
        "cappotto termico",
        "rasatura",
        "tramezzo",
    }
    missing = required - terms
    assert not missing, f"Missing core terms: {sorted(missing)}"


def test_get_transcribe_vocabulary_is_cached():
    first = get_transcribe_vocabulary()
    second = get_transcribe_vocabulary()
    assert first is second


def test_loader_rejects_oversized_vocabulary(tmp_path: Path):
    oversized = tmp_path / "vocab.json"
    oversized.write_text(
        json.dumps(
            {
                "version": "1.0.0",
                "language": "it-IT",
                "terms": [f"termine-{i}" for i in range(MAX_VOCABULARY_TERMS + 1)],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exceeds"):
        load_transcribe_vocabulary(oversized)


def test_loader_deduplicates_and_trims_terms(tmp_path: Path):
    vocab_file = tmp_path / "vocab.json"
    vocab_file.write_text(
        json.dumps(
            {
                "version": "1.0.0",
                "language": "it-IT",
                "terms": ["  massetto ", "Massetto", "", "   ", "cartongesso"],
            }
        ),
        encoding="utf-8",
    )
    assert load_transcribe_vocabulary(vocab_file) == ("massetto", "cartongesso")


def test_loader_rejects_invalid_schema(tmp_path: Path):
    bad_file = tmp_path / "bad.json"
    bad_file.write_text(json.dumps({"terms": "not-a-list"}), encoding="utf-8")
    with pytest.raises(ValueError, match="must be a list"):
        load_transcribe_vocabulary(bad_file)
