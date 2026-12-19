"""SYD-SEC-06: guests behind one network share a daily allowance.

A new anonymous uid gets a fresh per-uid allowance, never a fresh network one.
The network document is read and written in the transaction that counts the
uid's use, keyed by an HMAC of the address (never the IP itself).
"""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.core.client_ip import guest_network_key
from src.tools import quota
from src.tools.quota import (
    QUOTA_LIMITS_GUEST_NETWORK,
    GuestNetworkQuotaExceeded,
    QuotaDecision,
    QuotaExceededError,
    QuotaReason,
    quota_denial,
)
from src.utils.datetime_utils import utc_now

SECRET = "edge-secret-value"
GUEST = "aB3dE5gH7jK9mN1pQ3sT5vX7z9"
NET = "net_0123456789abcdef0123456789abcdef"


def _secrets(*values: str):
    return lambda: values


# ── The network key ──────────────────────────────────────────────────────────


def test_no_key_while_the_secret_is_not_configured():
    assert guest_network_key("198.51.100.7, 34.1.2.3", None, expected_secrets=_secrets()) is None


def test_the_key_is_an_hmac_and_never_holds_the_address():
    key = guest_network_key("198.51.100.7, 34.1.2.3", SECRET, expected_secrets=_secrets(SECRET))

    assert key is not None and key.startswith("net_") and len(key) == 36
    assert "198.51.100.7" not in key


def test_a_spoofed_first_hop_cannot_pick_the_network():
    a = guest_network_key("10.0.0.1, 203.0.113.9", None, expected_secrets=_secrets(SECRET))
    b = guest_network_key("10.0.0.2, 203.0.113.9", None, expected_secrets=_secrets(SECRET))

    assert a == b is not None


def test_different_addresses_are_different_networks():
    a = guest_network_key("198.51.100.1, 34.1.2.3", SECRET, expected_secrets=_secrets(SECRET))
    b = guest_network_key("198.51.100.2, 34.1.2.3", SECRET, expected_secrets=_secrets(SECRET))

    assert a != b


def test_one_ipv6_slash_64_is_one_network():
    a = guest_network_key("2001:db8:1:2::1, 34.1.2.3", SECRET, expected_secrets=_secrets(SECRET))
    b = guest_network_key("2001:db8:1:2:ffff::9, 34.1.2.3", SECRET, expected_secrets=_secrets(SECRET))
    other = guest_network_key("2001:db8:1:3::1, 34.1.2.3", SECRET, expected_secrets=_secrets(SECRET))

    assert a == b != other


def test_a_made_up_secret_does_not_switch_the_network_off():
    """A direct caller controls the header: sending a wrong secret must count
    against the same network as sending none."""
    none_sent = guest_network_key("10.0.0.1, 203.0.113.9", None, expected_secrets=_secrets(SECRET))
    made_up = guest_network_key("10.0.0.1, 203.0.113.9", "made-up", expected_secrets=_secrets(SECRET))

    assert made_up == none_sent is not None


def test_ten_times_one_guest_allowance():
    for tool, limit in QUOTA_LIMITS_GUEST_NETWORK.items():
        assert limit == 10 * quota.QUOTA_LIMITS_ANONYMOUS[tool]


def test_no_key_without_a_usable_address():
    assert guest_network_key(None, SECRET, expected_secrets=_secrets(SECRET)) is None
    assert guest_network_key("garbage", None, expected_secrets=_secrets(SECRET)) is None


# ── Counting in reserve_quota ────────────────────────────────────────────────


def _db(uid_data: dict | None, network_data: dict | None) -> tuple[MagicMock, MagicMock, dict[str, MagicMock]]:
    """A Firestore client with the guest's document and the network's apart,
    and a transaction mock google's async_transactional can drive."""
    refs: dict[str, MagicMock] = {}
    for kind, data in (("uid", uid_data), ("network", network_data)):
        snap = MagicMock(exists=data is not None)
        snap.to_dict.return_value = data
        ref = MagicMock(name=kind)
        ref.get = AsyncMock(return_value=snap)
        refs[kind] = ref
    db = MagicMock()
    db.collection.return_value.document.side_effect = (
        lambda doc_id: refs["network"] if doc_id.startswith("net_") else refs["uid"]
    )
    txn = MagicMock()
    txn._max_attempts = 1
    txn._read_only = False
    txn._id = b"mock-txn-id"
    txn._clean_up = MagicMock()
    txn._begin = AsyncMock()
    txn._commit = AsyncMock()
    txn._rollback = AsyncMock()
    db.transaction.return_value = txn
    return db, txn, refs


def _writes(txn: MagicMock, ref: MagicMock) -> list[dict]:
    return [c.args[1] for c in (*txn.set.call_args_list, *txn.update.call_args_list) if c.args[0] is ref]


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(quota.settings, "ENV", "production")


async def _reserve(uid_data, network_data, *, tool="chat_turn", is_anonymous=True, network=NET):
    db, txn, refs = _db(uid_data, network_data)
    with patch.object(quota, "get_async_firestore_client", return_value=db):
        reservation = await quota.reserve_quota(GUEST, tool, is_anonymous=is_anonymous, network=network)
    return reservation, txn, refs


async def test_a_guest_use_is_counted_for_the_network_in_the_same_transaction():
    res, txn, refs = await _reserve(None, None)

    assert _writes(txn, refs["uid"])[0]["count"] == 1
    network_doc = _writes(txn, refs["network"])[0]
    assert network_doc["count"] == 1
    assert network_doc["user_id"] == NET  # never the guest's uid
    assert res.network_doc_id == f"{NET}_chat_turn" and res.network_window_start is not None
    for ref in refs.values():
        assert ref.get.await_args.kwargs["transaction"] is txn


async def test_a_new_uid_on_a_used_up_network_is_refused_and_nothing_is_counted():
    used_up = {"count": QUOTA_LIMITS_GUEST_NETWORK["chat_turn"], "window_start": utc_now() - timedelta(hours=2)}
    db, txn, _ = _db(None, used_up)  # a brand-new guest: no uid document yet

    with patch.object(quota, "get_async_firestore_client", return_value=db), \
         pytest.raises(GuestNetworkQuotaExceeded) as refused:
        await quota.reserve_quota(GUEST, "chat_turn", is_anonymous=True, network=NET)

    txn.set.assert_not_called()
    txn.update.assert_not_called()
    assert "Accedi con un account gratuito" in refused.value.message
    assert str(QUOTA_LIMITS_GUEST_NETWORK["chat_turn"]) not in refused.value.message  # the limit stays private
    assert refused.value.status_code == 429


async def test_the_guest_own_limit_is_reported_before_the_network_one():
    start = utc_now() - timedelta(hours=1)
    used_up = {"count": 40, "window_start": start}

    with pytest.raises(QuotaExceededError) as refused:
        await _reserve(used_up, used_up)

    assert not isinstance(refused.value, GuestNetworkQuotaExceeded)


async def test_an_expired_network_day_starts_again():
    old = {"count": 999, "window_start": utc_now() - timedelta(hours=25)}
    _, txn, refs = await _reserve(None, old)

    assert _writes(txn, refs["network"])[0]["count"] == 1


@pytest.mark.parametrize(
    ("is_anonymous", "network"),
    [
        (False, NET),  # a registered account has a per-person allowance
        (True, None),  # no trusted IP: only the per-uid allowance
    ],
)
async def test_the_network_is_ignored_where_it_does_not_apply(is_anonymous, network):
    res, _, refs = await _reserve(None, None, is_anonymous=is_anonymous, network=network)

    assert res.network_doc_id is None
    refs["network"].get.assert_not_awaited()


async def test_a_failed_upload_gives_the_use_back_to_the_network_too():
    start = utc_now() - timedelta(hours=1)
    db, txn, refs = _db({"count": 3, "window_start": start}, {"count": 9, "window_start": start})
    reservation = quota.QuotaReservation(
        QuotaDecision(True, 1, utc_now()), start, None, f"{NET}_upload_image", start
    )

    with patch.object(quota, "get_async_firestore_client", return_value=db):
        await quota.release_quota(GUEST, "upload_image", reservation)

    assert _writes(txn, refs["uid"]) == [{"count": 2}]
    assert _writes(txn, refs["network"]) == [{"count": 8}]


def test_the_network_denial_maps_to_its_own_error():
    decision = QuotaDecision(False, 0, utc_now() + timedelta(hours=3), QuotaReason.NETWORK_LIMIT, "daily")

    assert isinstance(quota_denial("upload_image", decision), GuestNetworkQuotaExceeded)
