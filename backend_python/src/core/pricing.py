"""Vertex AI Gemini token pricing estimates (USD per 1M tokens).

Used purely for telemetry and KPI dashboards — never for billing or invoices.
Vertex AI `prompt_token_count` includes `cached_content_token_count`, so
uncached prompt tokens are `max(0, prompt - cached)`. Thinking tokens
(`thoughts_token_count`) are billed at the output token rate.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelTokenRates:
    input_per_1m: float
    cached_input_per_1m: float
    output_per_1m: float
    image_output_per_1m: float | None = None  # image models bill their pictures apart


# Match by model version/tier (more specific first) without hardcoding `gemini-*`
# literals (guarded by tests/unit/test_model_registry.py).
# Vertex AI Standard rates of the `global` endpoint, the one production uses, valid from
# 2027-01-01 (cloud.google.com/vertex-ai/generative-ai/pricing, read 2026-12-29).
# Regional endpoints cost 10% more.
# - 3.5-flash-lite: $0.30 / $0.03 cached / $2.50 output
# - 3.8-flash: $1.50 / $0.15 cached / $7.50 output (half of it until 2026-12-31)
# - 4-hydrogen: $1.50 / $0.075 cached / $7.50 output (cache writes are not counted)
# Without a cached price here, the input rate is used:
# - 3.1-flash-image: $0.50 / $3.00 text and thinking / $60.00 image
# - 3.5-transcribe: $2.00 / $12.00 output (runs on `eu`; no regional price listed)
_TIER_RATES: tuple[tuple[str, ModelTokenRates], ...] = (
    ("3.1-flash-image", ModelTokenRates(0.50, 0.50, 3.00, image_output_per_1m=60.00)),
    ("3.5-transcribe", ModelTokenRates(2.00, 2.00, 12.00)),
    ("3.5-flash-lite", ModelTokenRates(0.30, 0.03, 2.50)),
    ("flash-lite", ModelTokenRates(0.30, 0.03, 2.50)),
    ("3.8-flash", ModelTokenRates(1.50, 0.15, 7.50)),
    ("4-hydrogen", ModelTokenRates(1.50, 0.075, 7.50)),
    ("flash", ModelTokenRates(1.50, 0.15, 7.50)),
    ("pro", ModelTokenRates(1.25, 0.125, 10.00)),
)
_DEFAULT_RATES = ModelTokenRates(1.50, 0.15, 7.50)


def _rates_for_model(model: str) -> ModelTokenRates:
    # Strip full Vertex resource paths (e.g. projects/.../models/...) before tier match.
    normalized = model.lower().strip(" /").rsplit("/", 1)[-1]
    for tier, rates in _TIER_RATES:
        if tier in normalized:
            return rates
    return _DEFAULT_RATES


def estimate_llm_cost_usd(
    model: str,
    *,
    prompt_tokens: int | None,
    cached_tokens: int | None,
    thoughts_tokens: int | None,
    output_tokens: int | None,
    image_output_tokens: int | None = None,
) -> float:
    """Return estimated USD cost for one Gemini call, rounded to 6 decimals.

    ``image_output_tokens`` is the part of ``output_tokens`` that is picture. None
    on an image model means "not broken down": all of it is priced as picture.
    """
    prompt = max(0, prompt_tokens or 0)
    cached = min(prompt, max(0, cached_tokens or 0))
    uncached_prompt = prompt - cached
    output = max(0, output_tokens or 0)
    thoughts = max(0, thoughts_tokens or 0)
    if uncached_prompt == 0 and cached == 0 and output == 0 and thoughts == 0:
        return 0.0

    rates = _rates_for_model(model)
    image_rate = rates.image_output_per_1m or 0.0
    image = 0
    if rates.image_output_per_1m is not None:
        image = output if image_output_tokens is None else min(output, max(0, image_output_tokens))
    usd = (
        uncached_prompt * rates.input_per_1m
        + cached * rates.cached_input_per_1m
        + (output - image + thoughts) * rates.output_per_1m
        + image * image_rate
    ) / 1_000_000.0
    return round(usd, 6)
