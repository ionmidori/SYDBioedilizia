"""
Phase 138 PR-6: a guest is asked to log in once, in the turn in which it
confirms a render or a quote, and never before. The prompt decides the moment,
the server decides the access:
- only the agents that ask for the confirmation (design, quote) can show the
  login card — not the router, which asked first in production (28 Oct);
- renders and quotes refuse a guest server side; a question about costs needs no
  account and gets no figures (user decision, 3 Dec 2026: no agent has a price
  tool — a price question is not a confirmation).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.adk import agents, tools
from src.adk.session_context import session_context_delta, session_context_instruction


def _tool_names(agent) -> set[str]:
    return {getattr(t, "name", None) or getattr(t, "__name__", "") for t in agent.tools}


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch):
    from src.core.config import settings

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "ALLOW_AUTH_BYPASS", False)


def test_only_the_agents_that_confirm_can_ask_for_the_login():
    assert "request_login" not in _tool_names(agents.syd_orchestrator)
    assert "request_login" in _tool_names(agents.design_agent)
    assert "request_login" in _tool_names(agents.quote_agent)
    assert "request_login" not in _tool_names(agents.triage_agent)


def test_guest_rule_gates_renders_and_quotes_only_and_keeps_the_order():
    block = session_context_instruction(
        MagicMock(state=session_context_delta(is_guest=True, phone_on_file=False, session_id="p"))
    )
    for name in ("generate_render", "suggest_quote_items"):
        assert name in block
    assert "submit_quote_request" not in block  # only the card's button sends (U1)
    free = block.split("Liberi per tutti")[1].split("\n")[0]
    for name in ("get_company_info", "check_service_area"):
        assert name in free, name
    for name in ("search_prezzario", "retrieve_price_by_code", "pricing_engine", "search_listino"):
        assert name not in block, name
    assert "senza cifre" in free
    assert "market_prices" not in block
    # 1) confirmation, 2) login and stop, 3) the tool after the login.
    assert block.index("CONFERMA") < block.index("request_login_adk") < block.index("DOPO IL LOGIN")


async def test_the_account_is_looked_up_once_per_turn():
    """Several gated calls in one turn: one Firebase lookup."""
    state: dict = {}
    lookup = AsyncMock(return_value=False)

    def ctx(invocation_id: str) -> MagicMock:
        c = MagicMock(user_id="uid-1", invocation_id=invocation_id)
        c.session.id = "sess-1"
        c.state = state
        return c

    with patch("src.tools.quote_tools.suggest_quote_items_wrapper", new=AsyncMock(return_value="ok")), \
         patch.object(tools, "is_anonymous_user", new=lookup):
        for _ in range(3):
            await tools.suggest_quote_items(session_id="sess-1", tool_context=ctx("inv-1"))
        assert lookup.await_count == 1
        await tools.suggest_quote_items(session_id="sess-1", tool_context=ctx("inv-2"))
    assert lookup.await_count == 2
