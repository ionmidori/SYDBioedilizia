"""Prezzario fallback of the admin draft (user decision, 3 Dec 2026).

A work the SYD price book lacks used to reach the team as manual work
"(da valutare)", with no price. When the model gave its quantity and unit
(`InsightAnalysis.unmapped_work_estimates`), the code now looks it up in the
Prezzario Regionale Lazio 2023 (Pinecone namespace "prezzario") and prices it:
the line counts in the draft's total and carries its source for the team.

Only the admin draft uses it: the client never gets a price from the chat.
Called once per analysed unit (`quote_tools._analyse`); the result is stored on
the spec, so every re-expansion stays deterministic and offline. Fail-safe: an
outage, a weak match or an article in another unit leaves the work manual.
"""
import asyncio
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, get_args

from pydantic import ValidationError

from src.core.config import settings
from src.core.logger import get_logger
from src.schemas.intervention_spec import PrezzarioLine, PrezzarioUnit, untagged_work, work_key
from src.services.insight_engine import UnmappedWorkEstimate
from src.services.rag_service import NAMESPACE_PREZZARIO, RAGUnavailableError, get_rag_service

logger = get_logger(__name__)

# Lookups per analysed unit: each is one Pinecone search (bounded by RAG_TIMEOUT_SECONDS).
MAX_LOOKUPS = 5
# Candidates per work: the first one in the estimate's unit, with a price, is used.
_TOP_K = 3

# Units of the prezzario articles (as extracted from the PDF) → the estimate's unit.
_UNITS: Mapping[str, PrezzarioUnit] = {
    "mq": "mq", "m2": "mq", "m²": "mq", "m^2": "mq",
    "m": "ml", "ml": "ml", "m.l": "ml", "mt": "ml",
    "cad": "cad", "cadauno": "cad", "n": "cad", "nr": "cad", "num": "cad", "pz": "cad",
    "mc": "mc", "m3": "mc", "m³": "mc", "m^3": "mc",
    "kg": "kg",
}
if set(_UNITS.values()) != set(get_args(PrezzarioUnit)):  # pragma: no cover - import-time guard
    raise RuntimeError("Every prezzario unit needs its aliases")


def normalize_unit(raw: str) -> PrezzarioUnit | None:
    """The unit of a prezzario article as an estimate's unit; None for any other
    ("a corpo", hours...): such an article never prices a work."""
    return _UNITS.get(raw.strip().casefold().rstrip("."))


# What the ingestion stores when an article has no code (`scripts/ingest_prezzario.py`).
_NO_CODE = frozenset({"", "n/d", "nd", "n.d.", "-"})


def _price(value: object) -> Decimal | None:
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return price if price.is_finite() and price > 0 else None


def _line(work: str, qty: float, unit: PrezzarioUnit, hits: Sequence[dict[str, Any]]) -> PrezzarioLine | None:
    """The first hit in the estimate's unit, with a code and a price."""
    for hit in hits:
        metadata = hit.get("metadata") or {}
        codice = str(metadata.get("codice") or "").strip()
        price = _price(metadata.get("prezzo_euro"))
        if codice.casefold() in _NO_CODE or price is None:
            continue
        if normalize_unit(str(metadata.get("unita_misura") or "")) != unit:
            continue
        try:
            return PrezzarioLine(
                work=work, codice=codice, unit=unit, unit_price=price, qty=qty,
                score=max(0.0, float(hit.get("score") or 0)),
            )
        except ValidationError:
            # A long request or code, a price that rounds to 0.00: this hit prices nothing.
            logger.info("[PrezzarioFallback] Unusable prezzario hit skipped.")
    return None


async def _lookup(work: str, qty: float, unit: PrezzarioUnit) -> PrezzarioLine | None:
    try:
        hits = await get_rag_service().search(
            # No rerank: on the prezzario it gave no unit-match gain (eval 2026-06-28, RAG_RERANK_ENABLED);
            # the score is then e5's cosine similarity, the scale of PREZZARIO_FALLBACK_MIN_SCORE.
            query=untagged_work(work), top_k=_TOP_K, namespace=NAMESPACE_PREZZARIO, rerank=False,
            min_score=settings.PREZZARIO_FALLBACK_MIN_SCORE,
        )
    except RAGUnavailableError:
        logger.warning("[PrezzarioFallback] Prezzario unavailable: the work stays manual.")
        return None
    return _line(work, qty, unit, hits)


def _to_price(requests: Sequence[str], estimates: Sequence[UnmappedWorkEstimate]) -> list[tuple[str, float, PrezzarioUnit]]:
    """(request, qty, unit) of the requests with a usable estimate, once each, at most MAX_LOOKUPS."""
    by_key = {work_key(e.work): e for e in estimates if e.qty and e.unit}
    out: list[tuple[str, float, PrezzarioUnit]] = []
    seen: set[str] = set()
    for request in requests:
        key = work_key(request)
        estimate = by_key.get(key)
        if estimate is None or key in seen or not key:
            continue
        seen.add(key)
        if estimate.qty and estimate.unit:
            out.append((request, estimate.qty, estimate.unit))
    return out[:MAX_LOOKUPS]


async def price_unmapped(requests: Sequence[str], estimates: Sequence[UnmappedWorkEstimate]) -> list[PrezzarioLine]:
    """The `requests` (works outside the price book) priced from the prezzario, in
    order; a request without a usable estimate or article is left out (manual work).
    One article prices one work only: two works on it would merge into one line."""
    if not settings.PREZZARIO_FALLBACK_ENABLED:
        return []
    wanted = _to_price(requests, estimates)
    if not wanted:
        return []
    found = await asyncio.gather(*(_lookup(work, qty, unit) for work, qty, unit in wanted))
    lines: list[PrezzarioLine] = []
    for line in found:
        if line is not None and all(line.codice != kept.codice for kept in lines):
            lines.append(line)
    logger.info("[PrezzarioFallback] Works priced from the prezzario.",
                extra={"looked_up": len(wanted), "priced": len(lines)})
    return lines
