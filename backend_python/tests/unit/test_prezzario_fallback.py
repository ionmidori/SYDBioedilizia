"""Prezzario fallback of the admin draft (user decision, 3 Dec 2026).

A work the price book lacks is priced from the Prezzario Regionale Lazio 2023 when
the model gave its quantity and unit and the prezzario has an article in that unit;
otherwise it stays a manual work "(da valutare)". Never fails the quote.
"""
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.core.config import settings
from src.schemas.intervention_spec import PREZZARIO_SOURCE, PrezzarioLine, work_key
from src.services import prezzario_fallback
from src.services.insight_engine import InsightAnalysis, UnmappedWorkEstimate
from src.services.prezzario_fallback import MAX_LOOKUPS, normalize_unit, price_unmapped
from src.services.rag_service import NAMESPACE_PREZZARIO, RAGUnavailableError


def _hit(codice: str, unit: str, price: float, score: float = 0.9) -> dict:
    return {
        "id": codice,
        "score": score,
        "metadata": {"codice": codice, "unita_misura": unit, "prezzo_euro": price, "chunk_text": "..."},
    }


def _service(*results: list[dict] | Exception) -> MagicMock:
    svc = MagicMock()
    svc.search = AsyncMock(side_effect=list(results))
    return svc


def _estimate(work: str, qty: float | None = 12, unit: str | None = "mq") -> UnmappedWorkEstimate:
    return UnmappedWorkEstimate.model_validate({"work": work, "qty": qty, "unit": unit})


async def _price(requests: list[str], estimates: list[UnmappedWorkEstimate], svc: MagicMock) -> list[PrezzarioLine]:
    with patch.object(prezzario_fallback, "get_rag_service", return_value=svc):
        return await price_unmapped(requests, estimates)


VESPAIO = "Vespaio aerato sotto il pavimento"


async def test_a_match_in_the_same_unit_becomes_a_priced_line() -> None:
    svc = _service([_hit("A 3.01.15.f.", "m²", 25.62)])
    lines = await _price([VESPAIO], [_estimate(VESPAIO)], svc)

    assert lines == [PrezzarioLine(
        work=VESPAIO, codice="A 3.01.15.f.", unit="mq", unit_price=Decimal("25.62"), qty=12, score=0.9,
    )]
    assert lines[0].price_source == f"{PREZZARIO_SOURCE} · art. A 3.01.15.f."
    kwargs = svc.search.call_args.kwargs
    assert kwargs["namespace"] == NAMESPACE_PREZZARIO
    assert kwargs["min_score"] == settings.PREZZARIO_FALLBACK_MIN_SCORE
    assert kwargs["query"] == VESPAIO


async def test_the_first_hit_in_a_compatible_unit_wins() -> None:
    svc = _service([_hit("X.1", "a corpo", 900), _hit("X.2", "mq", 0), _hit("X.3", "mq", 18.5)])
    lines = await _price([VESPAIO], [_estimate(VESPAIO)], svc)
    assert [line.codice for line in lines] == ["X.3"]


@pytest.mark.parametrize("hit", [_hit("X", "kg", 3), _hit("X", "mq", 0), _hit("", "mq", 10)])
async def test_no_usable_hit_leaves_the_work_to_the_technician(hit: dict) -> None:
    assert await _price([VESPAIO], [_estimate(VESPAIO)], _service([hit])) == []


async def test_no_hit_leaves_the_work_to_the_technician() -> None:
    assert await _price([VESPAIO], [_estimate(VESPAIO)], _service([])) == []


@pytest.mark.parametrize(("qty", "unit"), [(None, "mq"), (12, None), (0, "mq")])
async def test_without_quantity_and_unit_nothing_is_looked_up(qty: float | None, unit: str | None) -> None:
    svc = _service()
    assert await _price([VESPAIO], [_estimate(VESPAIO, qty, unit)], svc) == []
    svc.search.assert_not_called()


async def test_an_estimate_of_no_request_is_ignored() -> None:
    """Only the works the analysis lists are priced: the line replaces exactly one of them."""
    svc = _service()
    assert await _price([VESPAIO], [_estimate("Controsoffitto in cartongesso")], svc) == []
    svc.search.assert_not_called()


async def test_the_estimate_matches_its_request_whatever_the_case_and_the_da_valutare_tag() -> None:
    request = f"{VESPAIO} (da valutare)"
    svc = _service([_hit("A.1", "mq", 20)])
    lines = await _price([request], [_estimate("vespaio aerato  sotto il pavimento")], svc)
    assert [line.work for line in lines] == [request]
    assert svc.search.call_args.kwargs["query"] == VESPAIO


async def test_an_outage_never_fails_the_quote() -> None:
    svc = _service(RAGUnavailableError("down"), [_hit("B.1", "ml", 40)])
    lines = await _price(
        [VESPAIO, "Battiscopa in legno"], [_estimate(VESPAIO), _estimate("Battiscopa in legno", 14, "ml")], svc,
    )
    assert [line.codice for line in lines] == ["B.1"]


async def test_at_most_a_few_lookups_per_analysis() -> None:
    works = [f"Lavoro {i}" for i in range(MAX_LOOKUPS + 3)]
    svc = MagicMock()
    svc.search = AsyncMock(return_value=[])
    await _price(works, [_estimate(w) for w in works], svc)
    assert svc.search.await_count == MAX_LOOKUPS


async def test_one_article_prices_one_work_only() -> None:
    """Two works on the same article would be merged into one line by the room aggregation."""
    svc = MagicMock()
    svc.search = AsyncMock(return_value=[_hit("A.1", "mq", 20)])
    lines = await _price(["Lavoro uno", "Lavoro due"], [_estimate("Lavoro uno"), _estimate("Lavoro due")], svc)
    assert [line.work for line in lines] == ["Lavoro uno"]


async def test_switched_off_it_looks_nothing_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "PREZZARIO_FALLBACK_ENABLED", False)
    svc = _service()
    assert await _price([VESPAIO], [_estimate(VESPAIO)], svc) == []
    svc.search.assert_not_called()


@pytest.mark.parametrize(("raw", "unit"), [
    ("mq", "mq"), ("m²", "mq"), ("M2", "mq"), ("m", "ml"), ("ml", "ml"), ("m.l.", "ml"),
    ("cad", "cad"), ("cad.", "cad"), ("n", "cad"), ("nr", "cad"), ("mc", "mc"), ("m³", "mc"), ("kg", "kg"),
    ("a corpo", None), ("", None), ("ora", None),
])
def test_units_are_normalized(raw: str, unit: str | None) -> None:
    assert normalize_unit(raw) == unit


def test_work_key_ignores_case_spaces_and_the_da_valutare_tag() -> None:
    assert work_key(f"  {VESPAIO.upper()}   (da valutare) ") == work_key(VESPAIO)


def test_a_bad_estimate_is_dropped_not_the_analysis() -> None:
    """Gemini may give an unknown unit or a negative quantity: the work stays manual."""
    analysis = InsightAnalysis.model_validate({"summary": "s", "unmapped_work_estimates": [
        {"work": "a", "qty": 3, "unit": "ore"}, {"work": "b", "qty": -1, "unit": "mq"},
        {"work": "c", "qty": 2, "unit": "ml"},
    ]})
    assert [e.work for e in analysis.unmapped_work_estimates] == ["c"]


@pytest.mark.parametrize("hit", [
    _hit("N/D", "mq", 20),  # the ingestion's code for an article without one
    _hit("A.1", "mq", 0.004),  # rounds to 0.00
    _hit("X" * 41, "mq", 20),  # longer than any article code
])
async def test_an_unusable_hit_never_fails_the_quote(hit: dict) -> None:
    assert await _price([VESPAIO], [_estimate(VESPAIO)], _service([hit])) == []


async def test_a_request_too_long_for_a_line_stays_manual() -> None:
    long_request = "Vespaio " + "a" * 400
    assert await _price([long_request], [_estimate(long_request)], _service([_hit("A.1", "mq", 20)])) == []
