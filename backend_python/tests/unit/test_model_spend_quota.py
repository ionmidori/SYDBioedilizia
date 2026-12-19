"""SYD-SEC-03: a daily cap on model spend per account (thresholds set by the
owner on 19 Dec 2026). Every chat turn counts against `chat_turn` (300 a day
registered, 40 a guest), every quote analysis against `save_quote` (15 a day,
guests never reach the quote). Before, only the 30/minute rate limit stood
between an account and a day of model calls.

The conftest stubs both reservations for the other tests; here they are driven
for real against a mocked reserve_quota / release_quota.
"""
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import main
import pytest
from httpx import ASGITransport, AsyncClient
from main import app
from src.auth.jwt_handler import verify_token
from src.schemas.internal import UserSession
from src.services.insight_engine import InsightAnalysis, InsightEngineError
from src.services.orchestrator_factory import get_orchestrator
from src.tools import quote_tools
from src.tools.quota import (
    QUOTA_LIMITS_ANONYMOUS,
    QUOTA_LIMITS_AUTHENTICATED,
    QuotaDecision,
    QuotaExceededError,
    QuotaReason,
    QuotaReservation,
    QuotaUnavailableError,
    quota_denial,
)
from tests.unit.firestore_fakes import FakeDb

_RESET = datetime(2026, 12, 20, 8, 10, tzinfo=UTC)  # 09:10 in Rome
REGISTERED = UserSession(uid="owner-uid", is_authenticated=True)
GUEST = UserSession(uid="anon-uid", is_authenticated=True, is_anonymous=True)
_RESERVED = QuotaReservation(QuotaDecision(True, 4, _RESET), _RESET)


def _refused(tool: str, reason: QuotaReason = QuotaReason.LIMIT_REACHED) -> Exception:
    period = "daily" if reason is QuotaReason.LIMIT_REACHED else None
    return quota_denial(tool, QuotaDecision(False, 0, _RESET, reason, period))


class TestThresholds:
    def test_the_owner_thresholds(self):
        assert (QUOTA_LIMITS_AUTHENTICATED["chat_turn"], QUOTA_LIMITS_ANONYMOUS["chat_turn"]) == (300, 40)
        assert (QUOTA_LIMITS_AUTHENTICATED["save_quote"], QUOTA_LIMITS_ANONYMOUS["save_quote"]) == (15, 0)

    def test_the_refusal_names_what_was_used_up(self):
        assert "limite giornaliero di messaggi in chat" in _refused("chat_turn").message
        assert "limite giornaliero di preparazioni del preventivo" in _refused("save_quote").message
        assert "domani dopo le 09:10" in _refused("chat_turn").message


# ─── Chat turns ──────────────────────────────────────────────────────────────

@pytest.fixture()
def chat(monkeypatch: pytest.MonkeyPatch):
    """/chat/stream with the session checks passing and an orchestrator that
    streams nothing: returns the orchestrator mock."""
    from src.core.config import settings

    monkeypatch.setattr(settings, "ENABLE_APP_CHECK", False)
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    fake = FakeDb()
    fake.put("users", REGISTERED.uid, {"chat_id": "my-chat"})
    monkeypatch.setattr("main.get_async_firestore_client", lambda: fake)
    orchestrator = MagicMock()
    orchestrator.stream_chat = MagicMock(side_effect=_empty_stream)
    app.dependency_overrides[verify_token] = lambda: REGISTERED
    app.dependency_overrides[get_orchestrator] = lambda: orchestrator
    yield orchestrator
    app.dependency_overrides.clear()


async def _empty_stream(*_args, **_kwargs):
    if False:  # pragma: no cover - an async generator that yields nothing
        yield ""


async def _post(session_id: str = "my-chat", event: str | None = None, **ensure_session):
    repo = MagicMock()
    repo.ensure_session = AsyncMock(**ensure_session)
    repo.save_message = AsyncMock()
    body: dict = {"sessionId": session_id, "messages": [{"id": "m1", "role": "user", "content": "ciao"}]}
    if event is not None:
        body["event"] = event
    with patch("src.repositories.conversation_repository.get_conversation_repository", return_value=repo):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/chat/stream", json=body)


class TestChatTurns:
    async def test_an_accepted_turn_is_counted_in_its_tier(self, chat):
        reserve = AsyncMock(return_value=_RESERVED)
        with patch.object(main, "reserve_quota", new=reserve):
            resp = await _post()

        assert resp.status_code == 200
        reserve.assert_awaited_once_with(REGISTERED.uid, "chat_turn", is_anonymous=False)
        chat.stream_chat.assert_called_once()

    async def test_a_guest_turn_is_counted_in_the_guest_tier(self, chat):
        app.dependency_overrides[verify_token] = lambda: GUEST
        reserve = AsyncMock(return_value=_RESERVED)
        with patch.object(main, "reserve_quota", new=reserve):
            await _post(session_id="guest-chat")

        reserve.assert_awaited_once_with(GUEST.uid, "chat_turn", is_anonymous=True)

    async def test_the_daily_limit_refuses_the_turn_with_its_renewal_time(self, chat):
        with patch.object(main, "reserve_quota", new=AsyncMock(side_effect=_refused("chat_turn"))):
            resp = await _post()

        assert resp.status_code == 429
        body = resp.json()
        assert body["error_code"] == "QUOTA_EXCEEDED"
        assert "domani dopo le 09:10" in body["message"]
        assert "account gratuito" not in body["message"]  # already registered
        assert resp.headers.get("Retry-After")
        chat.stream_chat.assert_not_called()

    async def test_a_guest_at_the_limit_is_told_an_account_writes_more(self, chat):
        app.dependency_overrides[verify_token] = lambda: GUEST
        with patch.object(main, "reserve_quota", new=AsyncMock(side_effect=_refused("chat_turn"))):
            resp = await _post(session_id="guest-chat")

        assert resp.status_code == 429
        assert resp.json()["message"].endswith(
            "Con un account gratuito puoi scrivere fino a 300 messaggi al giorno."
        )

    async def test_an_unavailable_quota_store_refuses_the_turn(self, chat):
        failure = QuotaUnavailableError("chat_turn", _RESET)
        with patch.object(main, "reserve_quota", new=AsyncMock(side_effect=failure)):
            resp = await _post()

        assert resp.status_code == 503
        chat.stream_chat.assert_not_called()

    async def test_a_turn_refused_by_the_session_checks_spends_nothing(self, chat):
        """A stale chat id (409, the client retries in the right chat) is not a turn."""
        reserve = AsyncMock(return_value=_RESERVED)
        with patch.object(main, "reserve_quota", new=reserve):
            resp = await _post(session_id="not-my-chat")

        assert resp.status_code == 409
        reserve.assert_not_awaited()


class TestCardSignals:
    """The hidden turns the quote card sends by itself (fixed text) have their
    own allowance: a client at the chat limit still gets the confirmation of
    the button just pressed, and the signals are not an unlimited way around
    the chat limit either."""

    def test_their_allowance(self):
        assert (QUOTA_LIMITS_AUTHENTICATED["card_signal"], QUOTA_LIMITS_ANONYMOUS["card_signal"]) == (50, 10)

    async def test_a_signal_counts_against_its_own_allowance_not_the_chat_turns(self, chat):
        reserve = AsyncMock(return_value=_RESERVED)
        with patch.object(main, "reserve_quota", new=reserve):
            resp = await _post(event="quote_sent")

        assert resp.status_code == 200
        reserve.assert_awaited_once_with(REGISTERED.uid, "card_signal", is_anonymous=False)
        chat.stream_chat.assert_called_once()

    async def test_a_client_at_the_chat_limit_still_gets_the_confirmation(self, chat):
        async def reserve(_uid, tool, **_k):
            if tool == "chat_turn":
                raise _refused("chat_turn")
            return _RESERVED

        with patch.object(main, "reserve_quota", new=AsyncMock(side_effect=reserve)):
            refused = await _post()
            confirmed = await _post(event="quote_sent")

        assert refused.status_code == 429
        assert confirmed.status_code == 200

    async def test_signals_past_their_allowance_are_refused_without_the_account_hint(self, chat):
        app.dependency_overrides[verify_token] = lambda: GUEST
        with patch.object(main, "reserve_quota", new=AsyncMock(side_effect=_refused("card_signal"))):
            resp = await _post(session_id="guest-chat", event="card_confirmed")

        assert resp.status_code == 429
        assert "account gratuito" not in resp.json()["message"]
        chat.stream_chat.assert_not_called()


# ─── Quote analyses ──────────────────────────────────────────────────────────

async def _quote(*, reserve: AsyncMock, analyze: AsyncMock, release: AsyncMock | None = None,
                 user_id: str | None = "u1") -> tuple[str, AsyncMock]:
    history = [{"role": "user", "content": "preventivo per il bagno"}]
    release = release or AsyncMock()
    with patch.object(quote_tools, "ConversationRepository") as repo, \
         patch.object(quote_tools, "get_insight_engine") as get_engine, \
         patch.object(quote_tools, "get_async_firestore_client"), \
         patch.object(quote_tools, "reserve_quota", new=reserve), \
         patch.object(quote_tools, "release_quota", new=release):
        repo.return_value.get_context = AsyncMock(return_value=history)
        get_engine.return_value.analyze_project_for_quote = analyze
        out = await quote_tools.suggest_quote_items_wrapper(session_id="s1", project_id="p1", user_id=user_id)
    return out, release


class TestQuoteAnalyses:
    async def test_the_analysis_is_counted_before_the_model_runs(self):
        calls: list[str] = []

        async def reserve(*args, **kwargs):
            calls.append("reserve")
            return _RESERVED

        async def analyze(*_a, **_k):
            calls.append("analyze")
            return InsightAnalysis(suggestions=[], summary="Bagno.")

        reserve_mock = AsyncMock(side_effect=reserve)
        _, release = await _quote(reserve=reserve_mock, analyze=AsyncMock(side_effect=analyze))

        assert calls == ["reserve", "analyze"]
        reserve_mock.assert_awaited_once_with("u1", "save_quote", is_anonymous=False)
        release.assert_not_awaited()  # an analysis came out: the use is kept

    async def test_the_daily_limit_refuses_without_calling_the_model(self):
        analyze = AsyncMock()
        out, _ = await _quote(reserve=AsyncMock(side_effect=_refused("save_quote")), analyze=analyze)

        assert "limite giornaliero di preparazioni del preventivo" in out
        assert "domani dopo le 09:10" in out
        analyze.assert_not_awaited()

    async def test_an_unavailable_quota_store_refuses_without_calling_the_model(self):
        analyze = AsyncMock()
        failure = QuotaUnavailableError("save_quote", _RESET)
        out, _ = await _quote(reserve=AsyncMock(side_effect=failure), analyze=analyze)

        assert out == failure.message
        analyze.assert_not_awaited()

    async def test_a_failed_analysis_gives_the_use_back(self):
        analyze = AsyncMock(side_effect=InsightEngineError("model down"))
        out, release = await _quote(reserve=AsyncMock(return_value=_RESERVED), analyze=analyze)

        assert out == quote_tools.ANALYSIS_FAILED_REPLY
        release.assert_awaited_once_with("u1", "save_quote", _RESERVED)

    async def test_no_user_is_not_part_of_any_tier(self):
        reserve, analyze = AsyncMock(), AsyncMock()
        out, _ = await _quote(reserve=reserve, analyze=analyze, user_id=None)

        assert out == "Questa funzione non è disponibile per il tuo account."
        reserve.assert_not_awaited()
        analyze.assert_not_awaited()

    async def test_a_client_at_the_limit_is_refused_before_any_other_work(self):
        """No quick model check, no room created, no analysis: the refusal only."""
        decision = QuotaDecision(False, 0, _RESET, QuotaReason.LIMIT_REACHED, "daily")
        current = MagicMock(items=[], rooms=[], manual_work=[])
        change, reserve, analyze = AsyncMock(), AsyncMock(), AsyncMock()
        with patch.object(quote_tools, "check_quota", new=AsyncMock(return_value=decision)) as check, \
             patch.object(quote_tools, "read_current_quote", new=AsyncMock(return_value=current)), \
             patch.object(quote_tools, "asks_quote_change", new=change), \
             patch.object(quote_tools, "_route_unassigned", new=AsyncMock()) as route:
            out, _ = await _quote(reserve=reserve, analyze=analyze)

        assert "limite giornaliero di preparazioni del preventivo" in out
        check.assert_awaited_once_with("u1", "save_quote", is_anonymous=False)
        change.assert_not_awaited()
        route.assert_not_awaited()
        reserve.assert_not_awaited()
        analyze.assert_not_awaited()

    async def test_an_unexpected_error_before_anything_is_saved_gives_the_use_back(self):
        """The client is told to retry: the use goes back (any error, not only the model's)."""
        analyze = AsyncMock(return_value=InsightAnalysis(suggestions=[], summary="Bagno."))
        with patch.object(quote_tools, "_analyse", new=AsyncMock(side_effect=KeyError("boom"))):
            out, release = await _quote(reserve=AsyncMock(return_value=_RESERVED), analyze=analyze)

        assert out == quote_tools.UNEXPECTED_ERROR_REPLY
        release.assert_awaited_once_with("u1", "save_quote", _RESERVED)

    async def test_an_error_after_the_draft_was_saved_keeps_the_use(self):
        analyze = AsyncMock(return_value=InsightAnalysis(suggestions=[], summary="Bagno."))
        saved = MagicMock(quote_number="PRV-1")
        type(saved).outcome = property(lambda _self: (_ for _ in ()).throw(RuntimeError("after the save")))
        save = AsyncMock(return_value=saved)
        with patch.object(quote_tools, "save_ai_draft", new=save), \
             patch.object(quote_tools, "gather_dossier_inputs", new=AsyncMock(return_value=None)), \
             patch.object(quote_tools, "_single_unit_reply", return_value=None):
            out, release = await _quote(reserve=AsyncMock(return_value=_RESERVED), analyze=analyze)

        assert out == quote_tools.UNEXPECTED_ERROR_REPLY
        save.assert_awaited_once()  # the error came after the draft was saved
        release.assert_not_awaited()

    async def test_an_answer_without_analysis_spends_nothing(self):
        """A quote exists and the message changes nothing: answered before any
        analysis, so no use is counted."""
        current = MagicMock(items=[], rooms=[], manual_work=[])
        reserve, analyze = AsyncMock(), AsyncMock()
        with patch.object(quote_tools, "read_current_quote", new=AsyncMock(return_value=current)), \
             patch.object(quote_tools, "asks_quote_change",
                          new=AsyncMock(return_value=quote_tools.QuoteChange.NO_CHANGE)):
            await _quote(reserve=reserve, analyze=analyze)

        reserve.assert_not_awaited()
        analyze.assert_not_awaited()


def test_the_quote_prompt_knows_the_refusals_the_tool_returns():
    """The quote agent relays a refusal and stops: its rule quotes the words of
    each refusal text, so they cannot drift apart."""
    from src.prompts.components.modes import MODE_B_SURVEYOR

    rule = next(line for line in MODE_B_SURVEYOR.splitlines() if "limite giornaliero" in line)
    assert "limite giornaliero di preparazioni del preventivo" in _refused("save_quote").message
    assert "verifica della quota" in QuotaUnavailableError("save_quote", _RESET).message.lower()
    assert "non è disponibile per il tuo account" in _refused("save_quote", QuotaReason.NOT_AVAILABLE).message
    for words in ("limite giornaliero di preparazioni del preventivo", "verifica della quota",
                  "non è disponibile per il suo account", "non richiamare il tool", "request_login_adk"):
        assert words in rule


def test_a_refused_quote_is_a_quota_exceeded_error():
    """The text the tool returns comes from the same error the HTTP routes raise."""
    assert isinstance(_refused("save_quote"), QuotaExceededError)
