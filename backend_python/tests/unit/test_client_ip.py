"""SYD-SEC-06: the client IP comes from X-Forwarded-For only where it can be trusted.

Google's front end appends the connecting address to X-Forwarded-For. Through
Vercel the first hop is the client (Vercel sets it, and proves it is Vercel with
the edge secret); a direct call to *.run.app can write any first hop it likes,
so without the secret only the last hop counts.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import SecretStr
from src.core import client_ip as client_ip_module
from src.core.client_ip import EDGE_SECRET_HEADER, IpSource, resolve_client_ip
from src.core.rate_limit import limiter
from src.middleware.idempotency import _identity_prefix

SECRET = "s3cret-edge-value"


def _expect(*secrets: str):
    return lambda: secrets


def test_without_a_configured_secret_the_first_hop_is_kept():
    result = resolve_client_ip("198.51.100.7, 34.1.2.3", None, expected_secrets=_expect())

    assert (result.ip, result.source) == ("198.51.100.7", IpSource.LEGACY)


def test_the_right_secret_trusts_the_hop_vercel_set():
    result = resolve_client_ip("198.51.100.7, 34.1.2.3", SECRET, expected_secrets=_expect(SECRET))

    assert (result.ip, result.source) == ("198.51.100.7", IpSource.EDGE)


@pytest.mark.parametrize("presented", [None, "", "wrong", SECRET + "x", "x" * 10_000])
def test_a_spoofed_first_hop_without_the_secret_is_ignored(presented):
    result = resolve_client_ip("1.2.3.4, 203.0.113.9", presented, expected_secrets=_expect(SECRET))

    assert (result.ip, result.source) == ("203.0.113.9", IpSource.PEER)


def test_a_direct_call_without_forwarded_for_spoofing_uses_its_own_address():
    result = resolve_client_ip("203.0.113.9", None, expected_secrets=_expect(SECRET))

    assert (result.ip, result.source) == ("203.0.113.9", IpSource.PEER)


def test_a_malformed_first_hop_falls_back_to_the_last_one_even_with_the_secret():
    result = resolve_client_ip("not-an-ip, 203.0.113.9", SECRET, expected_secrets=_expect(SECRET))

    assert (result.ip, result.source) == ("203.0.113.9", IpSource.PEER)


@pytest.mark.parametrize("header", [None, "", " , "])
def test_no_forwarded_for_means_no_ip(header):
    result = resolve_client_ip(header, SECRET, expected_secrets=_expect(SECRET))

    assert (result.ip, result.source) == (None, IpSource.NONE)


def test_the_previous_secret_still_works_during_a_rotation():
    result = resolve_client_ip("198.51.100.7, 34.1.2.3", "old", expected_secrets=_expect("new", "old"))

    assert result.source == IpSource.EDGE


def test_a_legacy_first_hop_that_is_not_an_ip_is_no_key():
    result = resolve_client_ip("random-bucket-7, 34.1.2.3", None, expected_secrets=_expect())

    assert (result.ip, result.source) == (None, IpSource.LEGACY)


def test_a_wrong_secret_is_reported_once(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(client_ip_module, "_warned_wrong_secret", False)

    for _ in range(3):
        resolve_client_ip("1.2.3.4, 203.0.113.9", "wrong", expected_secrets=_expect(SECRET))

    assert [r.message for r in caplog.records].count("edge_secret_mismatch") == 1


def test_ipv6_hops_are_normalised():
    result = resolve_client_ip("2001:DB8::1, 34.1.2.3", SECRET, expected_secrets=_expect(SECRET))

    assert result.ip == "2001:db8::1"


# ── Through the limiter and the idempotency namespace ─────────────────────────


@pytest.fixture
def edge_secret(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(client_ip_module.settings, "EDGE_PROXY_SECRET", SecretStr(SECRET))
    monkeypatch.setattr(client_ip_module.settings, "EDGE_PROXY_SECRET_PREVIOUS", None)
    return SECRET


# One app for the module: slowapi registers a limit per decorated function, so
# building the route again would count every request twice.
_app = FastAPI()
_app.state.limiter = limiter


@_app.post("/guest")
@limiter.limit("2/minute")
async def _guest(request: Request):
    return {"ok": True}


def _limited_client() -> TestClient:
    limiter.reset()
    return TestClient(_app)


def test_a_configured_secret_with_a_trailing_newline_still_matches(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(client_ip_module.settings, "EDGE_PROXY_SECRET", SecretStr(SECRET + "\n"))
    monkeypatch.setattr(client_ip_module.settings, "EDGE_PROXY_SECRET_PREVIOUS", None)

    assert resolve_client_ip("198.51.100.7, 34.1.2.3", SECRET).source == IpSource.EDGE


def test_a_blank_configured_secret_counts_as_unset(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(client_ip_module.settings, "EDGE_PROXY_SECRET", SecretStr("  \n"))

    assert resolve_client_ip("198.51.100.7, 34.1.2.3", None).source == IpSource.LEGACY


def test_a_second_forwarded_for_header_cannot_pick_the_key(edge_secret):
    client = _limited_client()
    statuses = [
        client.post(
            "/guest",
            headers=[("x-forwarded-for", f"10.0.0.{n}"), ("x-forwarded-for", "203.0.113.9")],
        ).status_code
        for n in range(3)
    ]

    assert statuses == [200, 200, 429]


def test_idempotency_joins_every_forwarded_for_header(edge_secret):
    a = _identity_prefix([(b"x-forwarded-for", b"10.0.0.1"), (b"x-forwarded-for", b"203.0.113.9")])
    b = _identity_prefix([(b"x-forwarded-for", b"10.0.0.2"), (b"x-forwarded-for", b"203.0.113.9")])

    assert a == b


def test_rotating_a_spoofed_first_hop_does_not_escape_the_rate_limit(edge_secret):
    client = _limited_client()
    statuses = [
        client.post("/guest", headers={"x-forwarded-for": f"10.0.0.{n}, 203.0.113.9"}).status_code
        for n in range(3)
    ]

    assert statuses == [200, 200, 429]


def test_site_users_behind_the_same_vercel_egress_keep_their_own_buckets(edge_secret):
    client = _limited_client()
    headers = {EDGE_SECRET_HEADER: edge_secret}

    for _ in range(2):
        assert client.post("/guest", headers={**headers, "x-forwarded-for": "198.51.100.1, 34.1.2.3"}).status_code == 200
    assert client.post("/guest", headers={**headers, "x-forwarded-for": "198.51.100.1, 34.1.2.3"}).status_code == 429
    assert client.post("/guest", headers={**headers, "x-forwarded-for": "198.51.100.2, 34.1.2.3"}).status_code == 200


def test_idempotency_namespace_ignores_a_spoofed_first_hop(edge_secret):
    a = _identity_prefix([(b"x-forwarded-for", b"10.0.0.1, 203.0.113.9")])
    b = _identity_prefix([(b"x-forwarded-for", b"10.0.0.2, 203.0.113.9")])

    assert a == b != "anon"


def test_idempotency_namespace_trusts_the_edge_hop(edge_secret):
    headers = [(b"x-forwarded-for", b"198.51.100.1, 34.1.2.3"), (EDGE_SECRET_HEADER.encode(), SECRET.encode())]
    other = [(b"x-forwarded-for", b"198.51.100.2, 34.1.2.3"), (EDGE_SECRET_HEADER.encode(), SECRET.encode())]

    assert _identity_prefix(headers) != _identity_prefix(other)


def test_duplicate_edge_secret_header_is_untrusted_in_limiter_and_idempotency(edge_secret):
    client = _limited_client()
    # Two X-SYD-Edge-Secret headers (even if one matches) must fall back to the
    # last XFF hop so an attacker cannot sneak a spoofed first hop past slowapi.
    statuses = [
        client.post(
            "/guest",
            headers=[
                ("x-forwarded-for", f"10.0.0.{n}, 203.0.113.9"),
                (EDGE_SECRET_HEADER, "spoofed"),
                (EDGE_SECRET_HEADER, edge_secret),
            ],
        ).status_code
        for n in range(3)
    ]
    assert statuses == [200, 200, 429]

    dup_a = _identity_prefix([
        (b"x-forwarded-for", b"10.0.0.1, 203.0.113.9"),
        (EDGE_SECRET_HEADER.encode(), b"spoofed"),
        (EDGE_SECRET_HEADER.encode(), SECRET.encode()),
    ])
    dup_b = _identity_prefix([
        (b"x-forwarded-for", b"10.0.0.2, 203.0.113.9"),
        (EDGE_SECRET_HEADER.encode(), SECRET.encode()),
        (EDGE_SECRET_HEADER.encode(), b"spoofed"),
    ])
    assert dup_a == dup_b != "anon"
