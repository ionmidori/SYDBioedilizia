"""Regression guards for SYD prompt efficiency, compaction threshold, and removed Perplexity tool."""
from __future__ import annotations

from src.adk import tools
from src.adk.agents import design_agent, quote_agent
from src.core.config import Settings, settings


def test_compaction_threshold_stays_above_quote_base_prompt():
    assert settings.ADK_COMPACTION_TOKEN_THRESHOLD == 28000
    assert settings.ADK_COMPACTION_EVENT_RETENTION == 12


def test_market_prices_and_perplexity_are_removed():
    from src.adk.agents import DESIGN_AGENT_INSTRUCTION

    assert not hasattr(tools, "get_market_prices")
    assert not hasattr(tools, "market_prices_adk")
    assert "get_market_prices" not in DESIGN_AGENT_INSTRUCTION
    for agent in (design_agent, quote_agent):
        assert all(getattr(t, "name", "") != "market_prices" for t in agent.tools)
    assert "PERPLEXITY_API_KEY" not in Settings.model_fields
