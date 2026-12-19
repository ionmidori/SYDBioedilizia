"""The "limiti" section of get_company_info: the allowances a customer may know,
built from the quota tables, and what this customer has left, read without
counting a use. Nothing an abuser can use: no per-minute limits, no admin
overrides, no word on what happens when the quota store fails."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.adk import tools
from src.adk.company_context import LIMITS_SLUG, company_facts_block
from src.adk.session_context import SESSION_CONTEXT_STATE_KEY
from src.prompts.components.company import COMPANY_INFO_PROTOCOL
from src.services.company_info import seed_info
from src.tools import quota
from src.tools.company_tools import (
    CUSTOMER_UPLOADS,
    LIMITS_LEFT_LABEL,
    LIMITS_LEFT_UNAVAILABLE,
    RENDER_TOOL,
    SECTION_UNKNOWN,
    company_section,
    customer_limits,
    is_limits_section,
)
from src.tools.quota import (
    QUOTA_LIMITS_ANONYMOUS,
    QUOTA_LIMITS_AUTHENTICATED,
    QUOTA_LIMITS_WEEKLY,
    QuotaUsage,
    read_quota_usage,
)

UID = "u" * 28  # the shape of a Firebase uid
NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)  # 11:00 in Rome


def _db(docs: dict[str, dict]) -> MagicMock:
    """A Firestore client whose usage_quotas documents are `docs` (by id)."""
    def document(doc_id: str) -> MagicMock:
        snap = MagicMock()
        snap.exists = doc_id in docs
        snap.to_dict.return_value = docs.get(doc_id)
        ref = MagicMock()
        ref.get = AsyncMock(return_value=snap)
        return ref

    db = MagicMock()
    db.collection.return_value.document.side_effect = document
    return db


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setattr(quota.settings, "ENV", "production")
    with patch.object(quota, "utc_now", return_value=NOW):
        yield


async def _usage(docs: dict[str, dict], tool: str, *, guest: bool = False) -> QuotaUsage:
    with patch.object(quota, "get_async_firestore_client", return_value=_db(docs)):
        return await read_quota_usage(UID, tool, is_anonymous=guest)


# ── read_quota_usage ─────────────────────────────────────────────────────────

@pytest.mark.usefixtures("production")
class TestReadQuotaUsage:
    async def test_no_use_yet_leaves_the_whole_allowance(self):
        assert await _usage({}, "upload_image") == QuotaUsage(15, 15, None)

    async def test_a_guest_reads_the_guest_tier(self):
        assert await _usage({}, "upload_image", guest=True) == QuotaUsage(5, 5, None)

    async def test_uses_in_the_window_are_subtracted_with_the_renewal_time(self):
        start = NOW - timedelta(hours=3)
        docs = {f"{UID}_upload_image": {"count": 4, "window_start": start}}
        assert await _usage(docs, "upload_image") == QuotaUsage(15, 11, start + timedelta(hours=24))

    async def test_never_below_zero(self):
        docs = {f"{UID}_upload_document": {"count": 9, "window_start": NOW - timedelta(hours=1)}}
        assert (await _usage(docs, "upload_document")).remaining == 0

    async def test_an_expired_window_gives_the_allowance_back(self):
        docs = {f"{UID}_upload_image": {"count": 15, "window_start": NOW - timedelta(hours=25)}}
        assert await _usage(docs, "upload_image") == QuotaUsage(15, 15, None)

    async def test_nothing_is_written(self):
        db = _db({f"{UID}_upload_image": {"count": 2, "window_start": NOW}})
        with patch.object(quota, "get_async_firestore_client", return_value=db):
            await read_quota_usage(UID, "upload_image", is_anonymous=False)
        db.transaction.assert_not_called()
        ref = db.collection.return_value.document.return_value
        for write in ("set", "update", "delete"):
            getattr(ref, write).assert_not_called()

    async def test_an_override_is_the_limit_and_bypass_is_no_limit(self):
        override = {f"{UID}_upload_image": {"override_limit": 30, "count": 1, "window_start": NOW}}
        assert await _usage(override, "upload_image") == QuotaUsage(30, 29, NOW + timedelta(hours=24))
        bypass = {f"{UID}_upload_image": {"bypass_quota": True}}
        assert await _usage(bypass, "upload_image") == QuotaUsage(None, None, None)

    async def test_a_tool_outside_the_tier_is_zero(self):
        assert await _usage({}, RENDER_TOOL, guest=True) == QuotaUsage(0, 0, None)

    async def test_the_weekly_render_limit_lowers_what_is_left_when_it_binds(self):
        week_start = NOW - timedelta(days=2)
        docs = {f"{UID}_{RENDER_TOOL}_weekly": {"count": QUOTA_LIMITS_WEEKLY[RENDER_TOOL], "window_start": week_start}}
        usage = await _usage(docs, RENDER_TOOL)
        assert usage == QuotaUsage(QUOTA_LIMITS_AUTHENTICATED[RENDER_TOOL], 0, week_start + timedelta(days=7))

    async def test_both_render_limits_used_up_renew_at_the_later_reset(self):
        day_start, week_start = NOW - timedelta(hours=2), NOW - timedelta(days=1)
        docs = {
            f"{UID}_{RENDER_TOOL}": {"count": QUOTA_LIMITS_AUTHENTICATED[RENDER_TOOL], "window_start": day_start},
            f"{UID}_{RENDER_TOOL}_weekly": {"count": QUOTA_LIMITS_WEEKLY[RENDER_TOOL], "window_start": week_start},
        }
        usage = await _usage(docs, RENDER_TOOL)
        assert usage.remaining == 0 and usage.reset_at == week_start + timedelta(days=7)

    async def test_the_weekly_limit_is_skipped_under_an_override_like_check_quota(self):
        docs = {
            f"{UID}_{RENDER_TOOL}": {"override_limit": 5},
            f"{UID}_{RENDER_TOOL}_weekly": {"count": 99, "window_start": NOW},
        }
        assert await _usage(docs, RENDER_TOOL) == QuotaUsage(5, 5, None)

    async def test_store_errors_are_raised_for_the_caller(self):
        with patch.object(quota, "get_async_firestore_client", side_effect=RuntimeError("down")), \
             pytest.raises(RuntimeError):
            await read_quota_usage(UID, "upload_image", is_anonymous=False)


async def test_dev_mode_reads_no_limit(monkeypatch):
    monkeypatch.setattr(quota.settings, "ENV", "development")
    with patch.object(quota, "get_async_firestore_client") as client:
        assert await read_quota_usage(UID, "upload_image", is_anonymous=False) == QuotaUsage(None, None, None)
    client.assert_not_called()


# ── customer_limits ──────────────────────────────────────────────────────────

def test_the_limits_come_from_the_quota_tables_for_both_tiers():
    text = customer_limits(guest=True, usage=None)
    guest, registered = text.split("Utente registrato")
    for tool, label in CUSTOMER_UPLOADS:
        assert f"- {label}: {QUOTA_LIMITS_ANONYMOUS[tool]} al giorno" in guest
        assert f"- {label}: {QUOTA_LIMITS_AUTHENTICATED[tool]} al giorno" in registered
    assert "Render e preventivo: solo con un account gratuito" in guest
    assert (
        f"- Render: {QUOTA_LIMITS_AUTHENTICATED[RENDER_TOOL]} al giorno, "
        f"al massimo {QUOTA_LIMITS_WEEKLY[RENDER_TOOL]} a settimana"
    ) in registered


@pytest.mark.parametrize("guest", [True, False])
def test_nothing_an_abuser_can_use(guest):
    usage = {tool: QuotaUsage(None, None, None) for tool, _ in CUSTOMER_UPLOADS}
    text = customer_limits(guest=guest, usage=usage).lower()
    for word in ("minuto", "/minute", "override", "bypass", "app check", "503", "fail", "ip ", "sessione"):
        assert word not in text


def test_what_is_left_with_the_renewal_time_only_when_something_was_used():
    usage = {
        "upload_image": QuotaUsage(15, 12, NOW + timedelta(hours=3)),
        "upload_document": QuotaUsage(5, 5, None),
        "upload_video": QuotaUsage(1, 0, NOW + timedelta(hours=20)),
        RENDER_TOOL: QuotaUsage(2, 2, None),
    }
    left = customer_limits(guest=False, usage=usage, now=NOW).splitlines()[-1]
    assert left == (
        f"{LIMITS_LEFT_LABEL}: Foto: 12 su 15 (si rinnovano oggi dopo le 14:00); "
        "Documenti PDF: 5 su 5; Video: 0 su 1 (si rinnovano domani dopo le 07:00); Render: 2 su 2"
    )


def test_a_guest_has_no_render_left_line():
    usage = {tool: QuotaUsage(1, 1, None) for tool, _ in CUSTOMER_UPLOADS}
    assert "Render:" not in customer_limits(guest=True, usage=usage).splitlines()[-1]


def test_an_account_with_other_limits_reads_like_a_missing_figure():
    """An admin's bypass (no limit) or override (a limit of its own, raised or
    blocked) is never shown: the customer only ever sees the published limits."""
    usage = {
        "upload_image": QuotaUsage(None, None, None),
        "upload_document": QuotaUsage(0, 0, None),
        "upload_video": QuotaUsage(30, 29, None),
    }
    left = customer_limits(guest=True, usage=usage).splitlines()[-1]
    for label in ("Foto", "Documenti PDF", "Video"):
        assert f"{label}: {LIMITS_LEFT_UNAVAILABLE}" in left
    assert "30" not in left and "limite" not in left


def test_an_unknown_tier_gives_the_limits_but_no_figures():
    usage = {tool: QuotaUsage(1, 1, None) for tool, _ in CUSTOMER_UPLOADS}
    lines = customer_limits(guest=None, usage=usage).splitlines()
    assert "Foto: 15 al giorno" in "\n".join(lines) and not any(line.startswith("Questo utente") for line in lines)
    assert lines[-1] == f"{LIMITS_LEFT_LABEL}: {LIMITS_LEFT_UNAVAILABLE}"


def test_no_figure_read_is_the_unavailable_line_never_an_empty_one():
    assert customer_limits(guest=False, usage={}).splitlines()[-1] == f"{LIMITS_LEFT_LABEL}: {LIMITS_LEFT_UNAVAILABLE}"


def test_unreadable_usage_says_so_and_gives_no_figure():
    assert customer_limits(guest=False, usage=None).splitlines()[-1] == f"{LIMITS_LEFT_LABEL}: {LIMITS_LEFT_UNAVAILABLE}"


# ── the section in the index ─────────────────────────────────────────────────

def test_the_scheda_index_and_the_unknown_answer_list_the_limits_section():
    assert f"- {LIMITS_SLUG} · " in company_facts_block(seed_info())
    out = company_section(seed_info(), "piscine")
    assert out.startswith(f"{SECTION_UNKNOWN}:") and LIMITS_SLUG in out


@pytest.mark.parametrize("asked", ["limiti", " Limiti ", "Limiti di caricamento", "limiti_di_caricamento_e_render"])
def test_the_limits_section_is_found_by_slug_or_title(asked):
    assert is_limits_section(asked)


# ── get_company_info wiring ──────────────────────────────────────────────────

def _ctx(user_id: str = UID, *, guest: bool | None = False) -> SimpleNamespace:
    """A tool context whose session state carries the tier of the verified
    token, as the orchestrator writes it (None: not written)."""
    state = {} if guest is None else {SESSION_CONTEXT_STATE_KEY: {"is_guest": guest}}
    return SimpleNamespace(user_id=user_id, state=state, invocation_id="inv-1")


@pytest.mark.usefixtures("production")
class TestGetCompanyInfoLimits:
    async def test_a_guest_gets_the_limits_and_upload_and_chat_figures_only(self):
        read = AsyncMock(return_value=QuotaUsage(5, 3, None))
        with patch.object(tools, "read_quota_usage", new=read):
            out = await tools.get_company_info("limiti", _ctx(guest=True))
        assert out.startswith("SEZIONE: Limiti") and "Questo utente è un ospite." in out
        asked = [call.args for call in read.await_args_list]
        assert asked == [(UID, tool) for tool, _ in CUSTOMER_UPLOADS] + [(UID, "chat_turn")]  # no render, no quote
        assert all(call.kwargs == {"is_anonymous": True} for call in read.await_args_list)

    async def test_a_registered_user_also_gets_the_render_figure(self):
        read = AsyncMock(return_value=QuotaUsage(2, 1, None))
        with patch.object(tools, "read_quota_usage", new=read):
            out = await tools.get_company_info("limiti", _ctx(guest=False))
        asked = [call.args for call in read.await_args_list]
        assert (UID, RENDER_TOOL) in asked and (UID, "save_quote") in asked and (UID, "chat_turn") in asked
        assert "Render: 1 su 2" in out.splitlines()[-1]

    async def test_a_store_error_keeps_the_limits_without_figures(self):
        with patch.object(tools, "read_quota_usage", new=AsyncMock(side_effect=RuntimeError("down"))):
            out = await tools.get_company_info("limiti", _ctx())
        assert "Foto: 15 al giorno" in out
        assert out.splitlines()[-1] == f"{LIMITS_LEFT_LABEL}: {LIMITS_LEFT_UNAVAILABLE}"

    async def test_no_user_no_figures(self):
        read = AsyncMock()
        with patch.object(tools, "read_quota_usage", new=read):
            out = await tools.get_company_info("limiti", _ctx(user_id=""))
        read.assert_not_awaited()
        assert out.endswith(LIMITS_LEFT_UNAVAILABLE)

    async def test_the_tier_comes_from_the_verified_token_never_from_an_account_lookup(self):
        """A failed lookup would say "guest" (fail-closed, right for the premium
        gate): a registered customer would get the guest tier's figures."""
        lookup = AsyncMock(return_value=True)
        read = AsyncMock(return_value=QuotaUsage(15, 9, None))
        with patch.object(tools, "is_anonymous_user", new=lookup), patch.object(tools, "read_quota_usage", new=read):
            out = await tools.get_company_info("limiti", _ctx(guest=False))
        lookup.assert_not_awaited()
        assert "Questo utente è registrato." in out
        assert all(call.kwargs == {"is_anonymous": False} for call in read.await_args_list)

    async def test_no_tier_in_the_session_no_figures(self):
        read = AsyncMock()
        with patch.object(tools, "read_quota_usage", new=read):
            out = await tools.get_company_info("limiti", _ctx(guest=None))
        read.assert_not_awaited()
        assert out.endswith(LIMITS_LEFT_UNAVAILABLE)

    async def test_the_tool_has_no_argument_for_the_user(self):
        declaration = tools.get_company_info_adk._get_declaration()
        assert set(declaration.parameters_json_schema["properties"]) == {"sezione"}


def test_the_prompt_rule_cites_the_section_and_its_fixed_texts():
    rule = " ".join(COMPANY_INFO_PROTOCOL.split())
    assert f'get_company_info(sezione="{LIMITS_SLUG}")' in rule
    assert f'"{LIMITS_LEFT_LABEL}"' in rule
    assert LIMITS_LEFT_UNAVAILABLE.split(":")[0] in rule
    assert "non chiamare request_login_adk" in rule and "non sono prezzi" in rule
