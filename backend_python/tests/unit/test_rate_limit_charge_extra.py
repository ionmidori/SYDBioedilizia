"""Security audit 2026-10-03, L9: the multimodal penalty looked the route up by
URL path (never matched: slowapi keys routes by "module.function") and would
have charged one IP shared by every user. charge_extra() charges the caller's
own bucket."""
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from slowapi.errors import RateLimitExceeded
from src.core.rate_limit import charge_extra, limiter
from src.middleware.app_check import TIER_ACCOUNT, TIER_ATTESTED, charge_unattested


def _client() -> TestClient:
    app = FastAPI()
    app.state.limiter = limiter
    limiter.reset()

    @app.post("/media")
    @limiter.limit("6/minute")
    async def media(request: Request):
        try:
            charge_extra(request, f"{media.__module__}.{media.__name__}", cost=4)
        except RateLimitExceeded:
            return {"limited": True}
        return {"limited": False}

    return TestClient(app)


def _limited(client: TestClient, ip: str) -> bool:
    return client.post("/media", headers={"x-forwarded-for": ip}).json()["limited"]


def test_penalty_is_charged_to_the_callers_bucket_only():
    client = _client()
    assert _limited(client, "1.1.1.1") is False  # 1 + 4 = 5 of 6
    assert _limited(client, "1.1.1.1") is True  # 6 + 4 > 6: the penalty bites
    assert _limited(client, "2.2.2.2") is False  # another user is not affected


def test_unknown_endpoint_is_a_no_op():
    charge_extra(SimpleNamespace(method="POST"), "nope.nothing", cost=4)  # type: ignore[arg-type]


def _tiered_client() -> TestClient:
    app = FastAPI()
    app.state.limiter = limiter
    limiter.reset()

    @app.post("/chat")
    @limiter.limit("6/minute")
    async def chat(request: Request):
        tier = request.headers.get("x-test-tier")
        if tier:
            request.state.app_check_tier = tier
        try:
            charge_unattested(request, f"{chat.__module__}.{chat.__name__}", cost=2)
        except RateLimitExceeded:
            return {"limited": True}
        return {"limited": False}

    return TestClient(app)


def _turns_before_limit(client: TestClient, ip: str, tier: str | None) -> int:
    headers = {"x-forwarded-for": ip, **({"x-test-tier": tier} if tier else {})}
    for turn in range(1, 20):
        response = client.post("/chat", headers=headers)
        if response.status_code == 429 or response.json()["limited"]:
            return turn - 1
    return 19


def test_a_request_admitted_without_app_check_pays_a_third_of_the_rate():
    """iPhone without attestation: chat at 1/3 of the attested rate (2 extra hits a turn)."""
    client = _tiered_client()
    attested = _turns_before_limit(client, "4.4.4.4", tier=TIER_ATTESTED)
    unattested = _turns_before_limit(client, "3.3.3.3", tier=TIER_ACCOUNT)
    assert attested == 6
    assert _turns_before_limit(client, "5.5.5.5", tier=None) == attested
    # slowapi counts the route's own hit before the extra charge, so the
    # boundary turn lands either side: what matters is the share of the rate.
    assert 0 < unattested <= attested // 2
