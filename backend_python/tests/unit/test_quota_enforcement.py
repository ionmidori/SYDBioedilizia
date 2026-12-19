"""Quota decisions, the errors they raise and the Italian "when" wording.

A quota that is used up is a 429 with the reset time; a quota service that cannot
answer is a 503 (retry shortly) — never a 500 and never a fake "limit reached".
"""
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.core.exceptions import PermissionDenied, QuotaExceeded, ServiceError
from src.tools import quota
from src.tools.quota import (
    QuotaDecision,
    QuotaExceededError,
    QuotaNotAvailableError,
    QuotaReason,
    QuotaUnavailableError,
    check_quota,
    enforce_quota,
    format_reset_it,
    quota_denial,
)
from src.utils.datetime_utils import utc_now

# 2026-10-16 is CEST (UTC+2); 2026-12-10 is CET (UTC+1).
NOW = datetime(2026, 10, 16, 10, 0, tzinfo=UTC)  # 12:00 in Rome


class TestFormatResetIt:
    def test_same_day_in_rome_time(self):
        # 10:30 UTC = 12:30 CEST
        assert format_reset_it(datetime(2026, 10, 16, 10, 30, tzinfo=UTC), now=NOW) == "oggi dopo le 12:30"

    def test_next_day_is_domani(self):
        # 07:10 UTC next day = 09:10 CEST
        assert format_reset_it(datetime(2026, 10, 17, 7, 10, tzinfo=UTC), now=NOW) == "domani dopo le 09:10"

    def test_later_date_is_spelled_out(self):
        assert format_reset_it(datetime(2026, 10, 23, 7, 10, tzinfo=UTC), now=NOW) == "il 23/10 dopo le 09:10"

    def test_day_is_judged_in_rome_not_in_utc(self):
        # 22:30 UTC on the 16th is 00:30 on the 17th in Rome: "domani", not "oggi".
        assert format_reset_it(datetime(2026, 10, 16, 22, 30, tzinfo=UTC), now=NOW) == "domani dopo le 00:30"

    def test_winter_time_uses_cet(self):
        winter_now = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
        assert format_reset_it(datetime(2026, 12, 10, 10, 30, tzinfo=UTC), now=winter_now) == "oggi dopo le 11:30"

    def test_naive_datetime_is_read_as_utc(self):
        assert format_reset_it(datetime(2026, 10, 16, 10, 30), now=NOW) == "oggi dopo le 12:30"


class TestQuotaExceededError:
    def test_is_a_429_with_reset_and_period_in_detail(self):
        reset = NOW + timedelta(hours=3)
        exc = QuotaExceededError("upload_video", reset, now=NOW)

        assert isinstance(exc, QuotaExceeded)
        assert exc.status_code == 429
        assert exc.error_code == "QUOTA_EXCEEDED"
        assert exc.detail == {"tool_name": "upload_video", "reset_at": reset.isoformat(), "period": "daily"}

    def test_message_names_the_resource_and_when_to_retry(self):
        exc = QuotaExceededError("upload_video", datetime(2026, 10, 17, 7, 10, tzinfo=UTC), now=NOW)
        assert exc.message == "Hai raggiunto il limite giornaliero di caricamenti video. Riprova domani dopo le 09:10."

    def test_photo_and_weekly_wording(self):
        exc = QuotaExceededError("upload_image", datetime(2026, 10, 23, 7, 10, tzinfo=UTC), period="weekly", now=NOW)
        assert exc.message == "Hai raggiunto il limite settimanale di caricamenti foto. Riprova il 23/10 dopo le 09:10."

    def test_unknown_tool_falls_back_to_its_name(self):
        exc = QuotaExceededError("brand_new_tool", NOW + timedelta(hours=1), now=NOW)
        assert "brand_new_tool" in exc.message


class TestQuotaUnavailableError:
    def test_is_a_503_that_carries_the_retry_time(self):
        retry_at = NOW + timedelta(minutes=5)
        exc = QuotaUnavailableError("upload_image", retry_at)

        assert isinstance(exc, ServiceError)
        assert exc.status_code == 503
        assert exc.error_code == "QUOTA_UNAVAILABLE"
        assert exc.detail == {"tool_name": "upload_image", "reset_at": retry_at.isoformat()}
        assert "limite" not in exc.message  # it is not a "limit reached"


def _decision(*, allowed: bool, reason: QuotaReason, period: str | None = None) -> QuotaDecision:
    return QuotaDecision(
        allowed=allowed,
        remaining=0 if not allowed else 1,
        reset_at=NOW + timedelta(hours=2),
        reason=reason,
        period=period,
    )


class TestEnforceQuota:
    async def test_returns_the_decision_when_allowed(self):
        decision = _decision(allowed=True, reason=QuotaReason.OK)
        with patch.object(quota, "check_quota", new=AsyncMock(return_value=decision)):
            assert await enforce_quota("uid", "upload_video", is_anonymous=False) is decision

    async def test_raises_429_when_the_limit_is_reached(self):
        decision = _decision(allowed=False, reason=QuotaReason.LIMIT_REACHED, period="weekly")
        with patch.object(quota, "check_quota", new=AsyncMock(return_value=decision)), \
             pytest.raises(QuotaExceededError) as caught:
            await enforce_quota("uid", "upload_video", is_anonymous=False)

        assert caught.value.detail["period"] == "weekly"
        assert caught.value.detail["reset_at"] == decision.reset_at.isoformat()

    async def test_raises_503_when_the_quota_service_is_down(self):
        decision = _decision(allowed=False, reason=QuotaReason.UNAVAILABLE)
        with patch.object(quota, "check_quota", new=AsyncMock(return_value=decision)), \
             pytest.raises(QuotaUnavailableError):
            await enforce_quota("uid", "upload_video", is_anonymous=False)

    async def test_forwards_the_project_scope(self):
        check = AsyncMock(return_value=_decision(allowed=True, reason=QuotaReason.OK))
        with patch.object(quota, "check_quota", new=check):
            await enforce_quota("uid", "generate_render", project_id="p1", is_anonymous=False)
        check.assert_awaited_once_with("uid", "generate_render", "p1", is_anonymous=False)

    async def test_forwards_the_guest_tier(self):
        check = AsyncMock(return_value=_decision(allowed=True, reason=QuotaReason.OK))
        with patch.object(quota, "check_quota", new=check):
            await enforce_quota("uid", "upload_image", is_anonymous=True)
        check.assert_awaited_once_with("uid", "upload_image", None, is_anonymous=True)


class TestCheckQuotaReasons:
    """The reason is what lets callers tell "limit reached" from "Firestore down"."""

    @pytest.fixture(autouse=True)
    def _production(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(quota.settings, "ENV", "production")

    def _db_returning(self, snapshot: MagicMock) -> MagicMock:
        db = MagicMock()
        db.collection.return_value.document.return_value.get = AsyncMock(return_value=snapshot)
        return db

    async def test_daily_limit_reached(self):
        snap = MagicMock(exists=True)
        snap.to_dict.return_value = {"count": 2, "window_start": utc_now() - timedelta(hours=1)}

        with patch.object(quota, "get_async_firestore_client", return_value=self._db_returning(snap)):
            decision = await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        assert (decision.allowed, decision.reason, decision.period) == (False, QuotaReason.LIMIT_REACHED, "daily")

    async def test_ok_decision_has_no_period(self):
        snap = MagicMock(exists=False)

        with patch.object(quota, "get_async_firestore_client", return_value=self._db_returning(snap)):
            decision = await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        assert (decision.allowed, decision.reason, decision.period) == (True, QuotaReason.OK, None)

    async def test_check_log_names_the_tool_and_limits_but_not_the_user(self, caplog: pytest.LogCaptureFixture):
        # Without a project the quota doc id is "<uid>_<tool>": the uid must not reach the logs.
        snap = MagicMock(exists=False)

        with caplog.at_level("INFO", logger=quota.__name__), \
             patch.object(quota, "get_async_firestore_client", return_value=self._db_returning(snap)):
            await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        checks = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[Quota] Checking")]
        assert checks == ["[Quota] Checking generate_render (auth). Limit: 2/day, 7/week"]
        assert all("authenticatedUser123" not in r.getMessage() for r in caplog.records)

    @pytest.mark.parametrize(
        "stored",
        [
            {"bypass_quota": True},
            {"override_limit": 1, "count": 1, "window_start": utc_now() - timedelta(hours=1)},
            {"count": 2, "window_start": utc_now() - timedelta(hours=1)},
        ],
        ids=["bypass", "override-and-daily-limit", "daily-limit"],
    )
    async def test_override_and_limit_logs_do_not_name_the_user(self, caplog: pytest.LogCaptureFixture, stored):
        snap = MagicMock(exists=True)
        snap.to_dict.return_value = stored

        with caplog.at_level("INFO", logger=quota.__name__), \
             patch.object(quota, "get_async_firestore_client", return_value=self._db_returning(snap)):
            await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        assert caplog.records
        assert all("authenticatedUser123" not in r.getMessage() for r in caplog.records)

    async def test_weekly_limit_log_does_not_name_the_user(self, caplog: pytest.LogCaptureFixture):
        snap = MagicMock(exists=True)
        snap.to_dict.return_value = {"count": 7, "window_start": utc_now() - timedelta(hours=1)}

        with caplog.at_level("INFO", logger=quota.__name__), \
             patch.object(quota, "get_async_firestore_client", return_value=self._db_returning(snap)):
            decision = await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        assert decision.period == "weekly"
        assert all("authenticatedUser123" not in r.getMessage() for r in caplog.records)

    async def test_increment_failure_log_does_not_name_the_user(self, caplog: pytest.LogCaptureFixture):
        db = MagicMock()  # its calls cannot be awaited: every Firestore write fails

        with caplog.at_level("INFO", logger=quota.__name__), \
             patch.object(quota, "get_async_firestore_client", return_value=db):
            await quota.increment_quota("authenticatedUser123", "generate_render")

        assert any("Error incrementing generate_render" in r.getMessage() for r in caplog.records)
        assert all("authenticatedUser123" not in r.getMessage() for r in caplog.records)

    async def test_client_initialisation_failure_is_unavailable_too(self):
        # Credentials / network problems surface when the client is created.
        with patch.object(quota, "get_async_firestore_client", side_effect=ValueError("bad credentials")):
            decision = await check_quota("authenticatedUser123", "upload_video", is_anonymous=False)

        assert (decision.allowed, decision.reason) == (False, QuotaReason.UNAVAILABLE)

    async def test_firestore_failure_is_unavailable_not_limit_reached(self):
        db = MagicMock()
        db.collection.return_value.document.return_value.get = AsyncMock(side_effect=RuntimeError("firestore down"))

        before = utc_now()
        with patch.object(quota, "get_async_firestore_client", return_value=db):
            decision = await check_quota("authenticatedUser123", "upload_video", is_anonymous=False)

        assert decision.allowed is False
        assert decision.reason is QuotaReason.UNAVAILABLE
        assert decision.period is None
        assert before + timedelta(minutes=4) < decision.reset_at < before + timedelta(minutes=6)


class TestFeatureNotAvailable:
    """A tier limit of 0 means "not for this account" — not "come back tomorrow"."""

    @pytest.fixture(autouse=True)
    def _production(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(quota.settings, "ENV", "production")

    @pytest.mark.parametrize("has_window", [False, True])
    async def test_zero_limit_is_not_available_with_or_without_a_window(self, has_window):
        snap = MagicMock(exists=has_window)
        snap.to_dict.return_value = {"count": 0, "window_start": utc_now() - timedelta(hours=1)}
        db = MagicMock()
        db.collection.return_value.document.return_value.get = AsyncMock(return_value=snap)

        with patch.object(quota, "get_async_firestore_client", return_value=db):
            # "guest_abc" is not a Firebase UID: anonymous tier, generate_render limit 0
            decision = await check_quota("guest_abc", "generate_render", is_anonymous=False)

        assert (decision.allowed, decision.reason, decision.period) == (False, QuotaReason.NOT_AVAILABLE, None)

    def test_denial_is_a_403_with_its_own_code_and_no_promise_to_retry(self):
        decision = QuotaDecision(False, 0, NOW + timedelta(hours=24), QuotaReason.NOT_AVAILABLE)

        error = quota_denial("upload_video", decision)

        assert isinstance(error, QuotaNotAvailableError)
        assert isinstance(error, PermissionDenied)
        assert (error.status_code, error.error_code) == (403, "FEATURE_NOT_AVAILABLE")
        assert "Riprova" not in error.message
        assert error.detail == {"tool_name": "upload_video"}  # no reset_at → no Retry-After


class TestUploadQuota:
    """SYD-SEC-02: photo and PDF uploads have a daily limit, and a guest is in
    the guest tier even though its Firebase uid looks like a registered one."""

    @pytest.fixture(autouse=True)
    def _production(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(quota.settings, "ENV", "production")

    # A Firebase anonymous uid: same shape as a registered one.
    _ANON_UID = "aB3dE5gH7jK9mN1pQ3sT5vX7z9"

    @staticmethod
    def _db(count: int | None) -> MagicMock:
        snap = MagicMock(exists=count is not None)
        snap.to_dict.return_value = {"count": count, "window_start": utc_now() - timedelta(hours=1)}
        db = MagicMock()
        db.collection.return_value.document.return_value.get = AsyncMock(return_value=snap)
        return db

    def test_every_metered_tool_has_a_limit_in_both_tiers(self):
        # A tool missing from a table falls back to "unlimited".
        assert set(quota.QUOTA_LIMITS_ANONYMOUS) == set(quota.QUOTA_LIMITS_AUTHENTICATED)
        for tool in ("upload_image", "upload_document", "upload_video"):
            assert tool in quota.QUOTA_LIMITS_AUTHENTICATED

    @pytest.mark.parametrize(
        ("tool", "is_anonymous", "limit"),
        [
            ("upload_image", False, 15),
            ("upload_document", False, 5),
            ("upload_image", True, 5),
            ("upload_document", True, 2),
            ("upload_video", True, 1),
        ],
    )
    async def test_the_limit_stops_the_next_upload(self, tool, is_anonymous, limit):
        uid = self._ANON_UID
        with patch.object(quota, "get_async_firestore_client", return_value=self._db(limit - 1)):
            last = await check_quota(uid, tool, is_anonymous=is_anonymous)
        with patch.object(quota, "get_async_firestore_client", return_value=self._db(limit)):
            over = await check_quota(uid, tool, is_anonymous=is_anonymous)

        assert (last.allowed, last.remaining) == (True, 1)
        assert (over.allowed, over.reason, over.period) == (False, QuotaReason.LIMIT_REACHED, "daily")

    async def test_a_guest_with_a_firebase_shaped_uid_gets_the_guest_tier(self):
        with patch.object(quota, "get_async_firestore_client", return_value=self._db(None)):
            guest = await check_quota(self._ANON_UID, "generate_render", is_anonymous=True)
            registered = await check_quota(self._ANON_UID, "generate_render", is_anonymous=False)

        assert (guest.allowed, guest.reason) == (False, QuotaReason.NOT_AVAILABLE)
        assert registered.allowed is True


def _txn_db(data: dict | None) -> tuple[MagicMock, MagicMock]:
    """A Firestore client whose quota document holds `data` (None: no document),
    with a transaction mock that google's async_transactional can drive."""
    snap = MagicMock(exists=data is not None)
    snap.to_dict.return_value = data
    db = MagicMock()
    db.collection.return_value.document.return_value.get = AsyncMock(return_value=snap)
    txn = MagicMock()
    txn._max_attempts = 1
    txn._read_only = False
    txn._id = b"mock-txn-id"
    txn._clean_up = MagicMock()
    txn._begin = AsyncMock()
    txn._commit = AsyncMock()
    txn._rollback = AsyncMock()
    txn.set = MagicMock()
    txn.update = MagicMock()
    db.transaction.return_value = txn
    return db, txn


class TestReserveQuota:
    """SYD-SEC-02: the use is counted in the same transaction that checks the
    limit, so uploads sent together cannot all pass on the same count."""

    @pytest.fixture(autouse=True)
    def _production(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(quota.settings, "ENV", "production")

    _UID = "aB3dE5gH7jK9mN1pQ3sT5vX7z9"

    async def _reserve(self, data: dict | None, *, tool: str = "upload_image", is_anonymous: bool = False):
        db, txn = _txn_db(data)
        with patch.object(quota, "get_async_firestore_client", return_value=db):
            reservation = await quota.reserve_quota(self._UID, tool, is_anonymous=is_anonymous)
        return reservation, db, txn

    async def test_first_use_creates_the_window_with_one_use(self):
        before = utc_now()
        res, db, txn = await self._reserve(None)

        assert (res.decision.allowed, res.decision.remaining) == (True, 14)
        written = txn.set.call_args.args[1]
        assert written["count"] == 1 and written["tool_name"] == "upload_image"
        assert res.window_start == written["window_start"] and res.window_start >= before
        db.transaction.assert_called_once_with(max_attempts=quota._RESERVE_MAX_ATTEMPTS)
        assert quota._RESERVE_MAX_ATTEMPTS > 20  # above the upload rate limit

    async def test_a_use_in_the_window_is_counted_in_the_transaction(self):
        start = utc_now() - timedelta(hours=1)
        res, _, txn = await self._reserve({"count": 3, "window_start": start})

        assert (res.decision.allowed, res.decision.remaining) == (True, 11)
        assert txn.update.call_args.args[1]["count"] == 4
        assert res.window_start == start

    async def test_the_limit_refuses_and_counts_nothing(self):
        db, txn = _txn_db({"count": 5, "window_start": utc_now() - timedelta(hours=1)})
        with patch.object(quota, "get_async_firestore_client", return_value=db), \
             pytest.raises(QuotaExceededError):
            await quota.reserve_quota(self._UID, "upload_image", is_anonymous=True)  # guest: 5/day

        txn.update.assert_not_called()
        txn.set.assert_not_called()

    async def test_an_expired_window_starts_again_from_one(self):
        res, _, txn = await self._reserve({"count": 15, "window_start": utc_now() - timedelta(hours=25)})

        assert (res.decision.allowed, res.decision.remaining) == (True, 14)
        assert txn.update.call_args.args[1]["count"] == 1

    async def test_an_admin_bypass_counts_nothing(self):
        res, _, txn = await self._reserve({"bypass_quota": True, "count": 99})

        assert res.decision.allowed is True
        assert res.window_start is None
        txn.update.assert_not_called()

    async def test_an_override_of_zero_is_not_available(self):
        db, _ = _txn_db({"override_limit": 0})
        with patch.object(quota, "get_async_firestore_client", return_value=db), \
             pytest.raises(QuotaNotAvailableError):
            await quota.reserve_quota(self._UID, "upload_image", is_anonymous=False)

    async def test_a_store_failure_refuses_the_upload(self):
        db = MagicMock()
        db.collection.return_value.document.return_value.get = AsyncMock(side_effect=RuntimeError("down"))
        db.transaction.return_value = _txn_db(None)[1]
        with patch.object(quota, "get_async_firestore_client", return_value=db), \
             pytest.raises(QuotaUnavailableError):
            await quota.reserve_quota(self._UID, "upload_image", is_anonymous=False)

    async def test_a_tool_with_a_weekly_limit_is_not_reserved(self):
        with pytest.raises(ValueError):
            await quota.reserve_quota(self._UID, "generate_render", is_anonymous=False)


class TestReleaseQuota:
    """A failed upload gives back its use, and only that use."""

    _UID = TestReserveQuota._UID
    _START = utc_now() - timedelta(hours=1)

    @staticmethod
    def _reservation(window_start: datetime | None) -> quota.QuotaReservation:
        return quota.QuotaReservation(QuotaDecision(True, 1, utc_now()), window_start)

    async def _release(self, data: dict | None, window_start: datetime | None) -> MagicMock:
        db, txn = _txn_db(data)
        with patch.object(quota, "get_async_firestore_client", return_value=db):
            await quota.release_quota(self._UID, "upload_image", self._reservation(window_start))
        return txn

    async def test_gives_one_use_back_to_the_window_it_was_counted_in(self):
        txn = await self._release({"count": 3, "window_start": self._START}, self._START)
        assert txn.update.call_args.args[1] == {"count": 2}

    async def test_a_new_window_gets_no_extra_use(self):
        later = self._START + timedelta(hours=24, minutes=1)
        txn = await self._release({"count": 1, "window_start": later}, self._START)
        txn.update.assert_not_called()

    async def test_nothing_counted_nothing_given_back(self):
        with patch.object(quota, "get_async_firestore_client") as client:
            await quota.release_quota(self._UID, "upload_image", self._reservation(None))
        client.assert_not_called()

    async def test_never_below_zero_and_never_raises(self):
        txn = await self._release({"count": 0, "window_start": self._START}, self._START)
        txn.update.assert_not_called()

        with patch.object(quota, "get_async_firestore_client", side_effect=RuntimeError("down")):
            await quota.release_quota(self._UID, "upload_image", self._reservation(self._START))
