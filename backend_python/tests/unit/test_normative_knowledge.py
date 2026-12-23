"""data/knowledge/normative: what SYD answers about tax bonuses is the text of these chunks.

Figures checked against the 2026 guides of the Agenzia delle Entrate. For spending in 2026
every home has the same 96.000 euro ceiling (only the rate changes) and the Ecobonus has one
pair of rates, 50% / 36%, with no deduction for fossil-fuel boilers.
"""
import argparse
import importlib.util
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

_BACKEND = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("ingest_normative", _BACKEND / "scripts" / "ingest_normative.py")
assert _SPEC and _SPEC.loader
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)

BONUS_FILE = _BACKEND / "data" / "knowledge" / "normative" / "bonus_ristrutturazioni_2026.md"


@pytest.fixture(scope="module")
def chunks() -> list[str]:
    text = BONUS_FILE.read_text(encoding="utf-8")
    return [chunk["text"] for chunk in script.chunk_markdown(text, source_name=BONUS_FILE.name)]


def test_second_homes_have_the_same_spending_ceiling(chunks: list[str]) -> None:
    assert not [c for c in chunks if "48.000" in c]
    # The ceiling is retrieved together with both rates, or the model could tie it to one home only.
    with_ceiling = [c for c in chunks if "96.000" in c]
    assert with_ceiling
    assert all("50%" in c and "36%" in c for c in with_ceiling)


def test_ecobonus_has_the_2026_rates(chunks: list[str]) -> None:
    ecobonus = [c for c in chunks if "Sezione: 2. Ecobonus" in c]
    assert ecobonus
    assert not [c for c in ecobonus if "65%" in c]
    # A long section is split: each part must carry the rates, because it can be retrieved alone.
    assert all("50%" in c and "36%" in c for c in ecobonus)


def test_fossil_fuel_boilers_are_only_mentioned_as_excluded(chunks: list[str]) -> None:
    sentences = [s for c in chunks for s in re.split(r"(?<=[.:])\s", c) if "caldaie" in s]
    fossil = [s for s in sentences if "combustibili fossili" in s]
    assert fossil
    assert all("non" in s.split() for s in fossil)
    assert not [s for s in sentences if "condensazione" in s and "combustibili fossili" not in s]


def test_no_rate_is_given_for_2027(chunks: list[str]) -> None:
    lines = [line for c in chunks for line in c.splitlines() if "2027" in line]
    assert lines, "the text must say that its rates stop at 2026"
    assert not [line for line in lines if "%" in line]


@pytest.mark.parametrize("work", ["Cappotto", "Pannelli solari termici", "intero edificio"])
def test_ecobonus_lists_the_ceiling_of_the_main_works(chunks: list[str], work: str) -> None:
    lines = [line for c in chunks if "Sezione: 2. Ecobonus" in c for line in c.splitlines() if work in line]
    assert lines
    assert all("0.000 euro" in line for line in lines)


async def test_nothing_is_added_when_the_wipe_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chunk ids are random: adding after a failed wipe leaves the old figures beside the new ones."""
    rag = MagicMock()
    rag.create_index_if_missing.return_value = True
    rag.delete_namespace = AsyncMock(return_value=False)
    rag.upsert_documents = AsyncMock(return_value=True)
    monkeypatch.setattr(script, "RAGService", lambda: rag)
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    with pytest.raises(SystemExit):
        await script.main_async(argparse.Namespace(dir=str(BONUS_FILE.parent), wipe=True))

    rag.upsert_documents.assert_not_awaited()
