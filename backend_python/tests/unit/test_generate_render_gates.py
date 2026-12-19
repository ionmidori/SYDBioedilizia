"""
H3 (security audit 2026-10-03): generate_render must enforce the guest block
and the render quota server-side — the AUTH_GATE in the prompt is not a control.
"""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.adk import tools
from src.auth import user_lookup
from src.tools.quota import QuotaDecision, QuotaReason, QuotaReservation, quota_denial

_RESET = datetime(2026, 10, 4, 9, 30, tzinfo=UTC)


@pytest.fixture()
def tool_context() -> MagicMock:
    ctx = MagicMock()
    ctx.session.id = "sess-1"
    ctx.user_id = "uid-1"
    ctx.save_artifact = AsyncMock(return_value=1)
    ctx.state = {}
    return ctx


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch):
    from src.core.config import settings

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "ALLOW_AUTH_BYPASS", False)


async def _render(
    tool_context,
    *,
    anonymous: bool,
    allowed: bool,
    result: dict | None = None,
    reason: QuotaReason | None = None,
):
    """Run the tool with the quota mocked. Returns the result, the generator
    mock, the reserve mock and the release mock."""
    wrapper = AsyncMock(return_value=result or {"status": "success", "imageUrl": "https://x/render.png"})
    decision = QuotaDecision(
        allowed,
        0,
        _RESET,
        reason or (QuotaReason.OK if allowed else QuotaReason.LIMIT_REACHED),
        None if allowed or reason is QuotaReason.UNAVAILABLE else "daily",
    )
    if allowed:
        reserve = AsyncMock(return_value=QuotaReservation(decision, _RESET, _RESET))
    else:
        reserve = AsyncMock(side_effect=quota_denial("generate_render", decision))
    release = AsyncMock()
    with patch("src.tools.generate_render.generate_render_wrapper", new=wrapper), \
         patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=anonymous)), \
         patch.object(tools, "reserve_quota", new=reserve), \
         patch.object(tools, "release_quota", new=release), \
         patch.object(tools, "latest_uploaded_photo_url", new=AsyncMock(return_value=None)):
        out = await tools.generate_render(prompt="bagno", session_id="sess-1", tool_context=tool_context)
    return out, wrapper, reserve, release


@pytest.mark.asyncio
async def test_anonymous_user_is_blocked_before_generation(tool_context):
    out, wrapper, reserve, _ = await _render(tool_context, anonymous=True, allowed=True)
    assert out["status"] == "error"
    assert "LOGIN_REQUIRED" in out["error"]
    wrapper.assert_not_awaited()
    reserve.assert_not_awaited()  # a guest spends no quota


@pytest.mark.asyncio
async def test_exhausted_quota_blocks_generation(tool_context):
    out, wrapper, _, release = await _render(tool_context, anonymous=False, allowed=False)
    assert out["status"] == "error"
    # 09:30 UTC is 11:30 in Rome (CEST): the user is told local time, not UTC.
    assert "11:30" in out["error"]
    assert "UTC" not in out["error"]
    assert "render" in out["error"]
    wrapper.assert_not_awaited()
    release.assert_not_awaited()  # nothing was counted


@pytest.mark.asyncio
async def test_unavailable_quota_service_is_not_reported_as_a_used_up_limit(tool_context):
    out, wrapper, _, release = await _render(
        tool_context, anonymous=False, allowed=False, reason=QuotaReason.UNAVAILABLE
    )
    assert out["status"] == "error"
    assert "limite" not in out["error"]
    assert "Riprova tra qualche minuto" in out["error"]
    wrapper.assert_not_awaited()
    release.assert_not_awaited()


@pytest.mark.asyncio
async def test_feature_not_in_the_tier_is_refused_without_generating(tool_context):
    out, wrapper, _, _ = await _render(
        tool_context, anonymous=False, allowed=False, reason=QuotaReason.NOT_AVAILABLE
    )
    assert out == {"status": "error", "error": "Questa funzione non è disponibile per il tuo account."}
    wrapper.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_use_is_reserved_before_generating_and_kept_on_success(tool_context):
    """SYD-SEC-07: the use is counted (in the transaction that checks the
    limits) before the render starts, so renders asked together cannot all pass
    on the same count; a successful render keeps it."""
    out, wrapper, reserve, release = await _render(tool_context, anonymous=False, allowed=True)
    assert out["status"] == "success"
    reserve.assert_awaited_once_with("uid-1", "generate_render", is_anonymous=False)
    wrapper.assert_awaited_once()
    release.assert_not_awaited()


@pytest.mark.asyncio
async def test_reservation_happens_before_the_generator_runs(tool_context):
    calls: list[str] = []
    reservation = QuotaReservation(QuotaDecision(True, 1, _RESET), _RESET, _RESET)

    async def reserve(*_a, **_k):
        calls.append("reserve")
        return reservation

    async def wrapper(**_k):
        calls.append("render")
        return {"status": "success", "imageUrl": "https://x/render.png"}

    with patch("src.tools.generate_render.generate_render_wrapper", new=wrapper), \
         patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)), \
         patch.object(tools, "reserve_quota", new=reserve), \
         patch.object(tools, "release_quota", new=AsyncMock()), \
         patch.object(tools, "latest_uploaded_photo_url", new=AsyncMock(return_value=None)):
        await tools.generate_render(prompt="bagno", session_id="sess-1", tool_context=tool_context)
    assert calls == ["reserve", "render"]


@pytest.mark.asyncio
async def test_failed_render_gives_the_use_back(tool_context):
    _, _, reserve, release = await _render(tool_context, anonymous=False, allowed=True, result={"status": "error"})
    release.assert_awaited_once_with("uid-1", "generate_render", reserve.return_value)


@pytest.mark.asyncio
async def test_a_crash_in_the_generator_gives_the_use_back(tool_context):
    reservation = QuotaReservation(QuotaDecision(True, 1, _RESET), _RESET, _RESET)
    release = AsyncMock()
    with patch("src.tools.generate_render.generate_render_wrapper", new=AsyncMock(side_effect=RuntimeError("boom"))), \
         patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)), \
         patch.object(tools, "reserve_quota", new=AsyncMock(return_value=reservation)), \
         patch.object(tools, "release_quota", new=release), \
         patch.object(tools, "latest_uploaded_photo_url", new=AsyncMock(return_value=None)):
        out = await tools.generate_render(prompt="bagno", session_id="sess-1", tool_context=tool_context)
    assert out["status"] == "error"
    release.assert_awaited_once_with("uid-1", "generate_render", reservation)


@pytest.mark.asyncio
async def test_an_image_generated_but_not_saved_keeps_the_use(tool_context):
    """The image model ran (paid for) and only the upload failed: no use back,
    and the internal flag does not reach the model."""
    out, _, _, release = await _render(
        tool_context, anonymous=False, allowed=True,
        result={"status": "error", "error": "Non sono riuscito", "image_generated": True},
    )
    assert out["status"] == "error"
    assert "image_generated" not in out
    release.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_cancelled_turn_keeps_the_use(tool_context):
    """The client left or the turn limit hit while the render was being saved:
    the image may already be in the gallery, so the use is not given back."""
    reservation = QuotaReservation(QuotaDecision(True, 1, _RESET), _RESET, _RESET)
    release = AsyncMock()
    with patch("src.tools.generate_render.generate_render_wrapper",
               new=AsyncMock(side_effect=asyncio.CancelledError())), \
         patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)), \
         patch.object(tools, "reserve_quota", new=AsyncMock(return_value=reservation)), \
         patch.object(tools, "release_quota", new=release), \
         patch.object(tools, "latest_uploaded_photo_url", new=AsyncMock(return_value=None)), \
         pytest.raises(asyncio.CancelledError):
        await tools.generate_render(prompt="bagno", session_id="sess-1", tool_context=tool_context)
    release.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_repeated_call_in_the_same_turn_spends_nothing(tool_context):
    tool_context.invocation_id = "inv-1"
    first = {"status": "success", "imageUrl": "https://x/render.png"}
    tool_context.state[tools._RENDER_DONE_KEY] = {"invocation_id": "inv-1", "result": first}
    out, wrapper, reserve, _ = await _render(tool_context, anonymous=False, allowed=True)
    assert out is first
    wrapper.assert_not_awaited()
    reserve.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_unknown_room_spends_nothing(tool_context):
    reserve = AsyncMock()
    with patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)), \
         patch.object(tools, "reserve_quota", new=reserve):
        out = await tools.generate_render(
            prompt="bagno", session_id="sess-1", tool_context=tool_context, room_id="not a room!"
        )
    assert out["status"] == "error"
    reserve.assert_not_awaited()



# ─── is_anonymous_user ────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_data", "expected"),
    [([], True), ([MagicMock(provider_id="google.com")], False)],
)
async def test_is_anonymous_user_reads_linked_providers(provider_data, expected):
    user = MagicMock(provider_data=provider_data)
    with patch.object(user_lookup, "init_firebase"), \
         patch.object(user_lookup.auth, "get_user", return_value=user):
        assert await user_lookup.is_anonymous_user("uid-1") is expected


@pytest.mark.asyncio
async def test_is_anonymous_user_fails_closed_on_lookup_error():
    with patch.object(user_lookup, "init_firebase"), \
         patch.object(user_lookup.auth, "get_user", side_effect=RuntimeError("network")):
        assert await user_lookup.is_anonymous_user("uid-1") is True


@pytest.mark.asyncio
async def test_quote_tool_blocks_anonymous_users(tool_context):
    """The quote tool is premium too: an anonymous user gets LOGIN_REQUIRED and
    nothing is generated."""
    wrapper = AsyncMock(return_value="ok")
    with patch("src.tools.quote_tools.suggest_quote_items_wrapper", new=wrapper), \
         patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=True)):
        out = await tools.suggest_quote_items(session_id="sess-1", tool_context=tool_context)
    assert out.startswith("LOGIN_REQUIRED")
    wrapper.assert_not_awaited()


@pytest.mark.asyncio
async def test_quote_tool_runs_for_registered_user(tool_context):
    wrapper = AsyncMock(return_value="ok")
    with patch("src.tools.quote_tools.suggest_quote_items_wrapper", new=wrapper), \
         patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)):
        out = await tools.suggest_quote_items(session_id="sess-1", tool_context=tool_context)
    assert out == "ok"
    wrapper.assert_awaited_once()
