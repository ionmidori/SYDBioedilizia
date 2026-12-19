"""
Unit Tests - Quota System
===========================
Tests for quota management and rate limiting with tiered limits.
"""
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.tools.quota import check_quota, reserve_quota
from src.utils.datetime_utils import utc_now


@pytest.fixture
def mock_async_firestore():
    """Mock Async Firestore client."""
    mock_client = MagicMock() # Client itself is sync

    # Mock collection -> document -> get/set/update
    mock_collection = MagicMock()
    # DocumentReference itself is sync, methods are async
    mock_doc_ref = MagicMock()
    mock_snapshot = MagicMock()

    # Configure chain
    mock_client.collection.return_value = mock_collection
    mock_collection.document.return_value = mock_doc_ref

    # Default snapshot state (exists=False)
    mock_snapshot.exists = False

    # Async methods
    mock_doc_ref.get = AsyncMock(return_value=mock_snapshot)
    mock_doc_ref.set = AsyncMock()
    mock_doc_ref.update = AsyncMock()

    # Transaction support: db.transaction() must return a proper mock for
    # google.cloud.firestore_v1.async_transaction._AsyncTransactional which calls:
    #   transaction._clean_up()      (sync)
    #   await transaction._begin()   (async)
    #   await self.to_wrap(txn, ...) (the decorated function)
    #   await transaction._commit()  (async)
    # On error: await transaction._rollback() (async)
    mock_txn = MagicMock()
    mock_txn._max_attempts = 1
    mock_txn._read_only = False
    mock_txn._id = b"mock-txn-id"
    mock_txn._clean_up = MagicMock()       # synchronous
    mock_txn._begin = AsyncMock()          # async (begins the transaction)
    mock_txn._commit = AsyncMock()         # async (commits the transaction)
    mock_txn._rollback = AsyncMock()       # async (rollback on error)
    # transaction.set/update are synchronous (queue writes; commit happens separately)
    mock_txn.set = MagicMock()
    mock_txn.update = MagicMock()
    mock_client.transaction.return_value = mock_txn

    return mock_client

@pytest.mark.asyncio
class TestQuotaCheckDevelopment:
    """Test quota checks in development environment."""

    async def test_development_env_bypasses_quota(self, mock_env_development):
        """GIVEN development environment
        WHEN check_quota is called
        THEN should return unlimited quota without checking database
        """
        # Act: No need to mock Firestore since dev mode returns early
        decision = await check_quota("test-user", "generate_render", is_anonymous=False)

        # Assert: Development mode returns unlimited
        assert decision.allowed is True
        assert decision.remaining == 9999
        assert decision.reset_at > utc_now() + timedelta(days=360)


@pytest.mark.asyncio
class TestQuotaCheckProduction:
    """Test quota checks in production environment."""

    async def test_first_use_allowed(self, mock_env_production, mock_async_firestore):
        """GIVEN production environment with no prior usage
        WHEN check_quota is called for the first time
        THEN should allow the operation and return limit - 1
        """
        # Arrange: Mock Firestore to return non-existent document
        mock_snapshot = MagicMock()
        mock_snapshot.exists = False
        mock_async_firestore.collection.return_value.document.return_value.get.return_value = mock_snapshot

        with patch('src.tools.quota.get_async_firestore_client', return_value=mock_async_firestore):
            decision = await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        # Assert
        assert decision.allowed is True
        # authenticatedUser123 is authenticated, so limit is 2 from QUOTA_LIMITS_AUTHENTICATED
        assert decision.remaining == 1  # 2 - 1 = 1
        assert decision.reset_at > utc_now()

    async def test_within_quota_allowed(self, mock_env_production, mock_async_firestore):
        """GIVEN authenticated user has used 0 out of 2 renders
        WHEN check_quota is called
        THEN should allow the operation
        """
        # Arrange: Mock existing quota document for authenticated user
        now = utc_now()
        mock_snapshot = MagicMock()
        mock_snapshot.exists = True
        mock_snapshot.to_dict.return_value = {
            "count": 0,  # No renders used yet
            "window_start": now - timedelta(hours=1)
        }
        mock_async_firestore.collection.return_value.document.return_value.get.return_value = mock_snapshot

        with patch('src.tools.quota.get_async_firestore_client', return_value=mock_async_firestore):
            decision = await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        # Assert
        assert decision.allowed is True
        assert decision.remaining == 2  # Authenticated limit is 2, 0 used

    async def test_quota_exceeded(self, mock_env_production, mock_async_firestore):
        """GIVEN user has exhausted quota (2/2 renders used)
        WHEN check_quota is called
        THEN should deny the operation
        """
        # Arrange
        now = utc_now()
        mock_snapshot = MagicMock()
        mock_snapshot.exists = True
        mock_snapshot.to_dict.return_value = {
            "count": 2,
            "window_start": now - timedelta(hours=1)
        }
        mock_async_firestore.collection.return_value.document.return_value.get.return_value = mock_snapshot

        with patch('src.tools.quota.get_async_firestore_client', return_value=mock_async_firestore):
            decision = await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        # Assert
        assert decision.allowed is False
        assert decision.remaining == 0

    async def test_weekly_doc_missing_window_start_does_not_crash(
        self, mock_env_production, mock_async_firestore
    ):
        """GIVEN a weekly quota doc that exists but has no window_start (malformed)
        WHEN check_quota is called for a tool with a weekly limit
        THEN the weekly check is skipped instead of crashing on `None + timedelta`.

        Regression for the reportOptionalOperand ratchet: before the guard,
        `now < w_start + timedelta` with w_start=None raised TypeError that the
        outer except swallowed into a fail-closed deny.
        """
        # Daily doc absent; weekly doc exists but lacks window_start.
        daily_snapshot = MagicMock()
        daily_snapshot.exists = False

        weekly_snapshot = MagicMock()
        weekly_snapshot.exists = True
        weekly_snapshot.to_dict.return_value = {"count": 99}  # no window_start

        mock_async_firestore.collection.return_value.document.return_value.get = AsyncMock(
            side_effect=[daily_snapshot, weekly_snapshot]
        )

        with patch('src.tools.quota.get_async_firestore_client', return_value=mock_async_firestore):
            decision = await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        # Weekly check skipped (malformed) -> falls through to daily (absent) -> allowed.
        assert decision.allowed is True

    async def test_quota_window_reset(self, mock_env_production, mock_async_firestore):
        """GIVEN quota window has expired (>24h since window_start)
        WHEN check_quota is called
        THEN should reset and allow operation
        """
        # Arrange: Window started 25 hours ago
        now = utc_now()
        mock_snapshot = MagicMock()
        mock_snapshot.exists = True
        mock_snapshot.to_dict.return_value = {
            "count": 2,  # Previously exhausted
            "window_start": now - timedelta(hours=25)
        }
        mock_async_firestore.collection.return_value.document.return_value.get.return_value = mock_snapshot

        with patch('src.tools.quota.get_async_firestore_client', return_value=mock_async_firestore):
            decision = await check_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        # Assert: Window expired, quota reset
        assert decision.allowed is True
        # Authenticated user, so limit is 2
        assert decision.remaining == 1  # 2 - 1 = 1


@pytest.mark.asyncio
class TestQuotaIncrement:
    """Test quota counting (reserve_quota)."""

    async def test_increment_first_use(self, mock_env_production, mock_async_firestore):
        """GIVEN no prior usage
        WHEN reserve_quota counts a render
        THEN should create the daily and weekly counters in one Firestore transaction
        """
        # Arrange: snapshot does not exist (first use)
        mock_snapshot = MagicMock()
        mock_snapshot.exists = False
        mock_async_firestore.collection.return_value.document.return_value.get = AsyncMock(
            return_value=mock_snapshot
        )

        with patch('src.tools.quota.get_async_firestore_client', return_value=mock_async_firestore):
            await reserve_quota("authenticatedUser123", "generate_render", is_anonymous=False)

        # Assert: transaction.set() called twice (once for daily, once for weekly),
        # both in the single transaction that checked the limits.
        mock_txn = mock_async_firestore.transaction.return_value
        assert mock_txn.set.call_count == 2
        mock_async_firestore.transaction.assert_called_once()
