"""Local development without Firebase verification: the session keeps the token's sign-in time."""
import base64
import json

import pytest
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from starlette.requests import Request


def _token(payload: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"header.{body}.signature"


@pytest.mark.parametrize(
    ("token", "expected"),
    [(_token({"sub": "u1", "auth_time": 1_700_000_000}), 1_700_000_000), ("DUMMY_TOKEN", None)],
)
async def test_bypass_session_carries_the_sign_in_time(
    monkeypatch: pytest.MonkeyPatch, token: str, expected: int | None
) -> None:
    monkeypatch.setattr(settings, "ENV", "development")
    monkeypatch.setattr(settings, "ALLOW_AUTH_BYPASS", True)
    request = Request({"type": "http", "headers": [(b"authorization", f"Bearer {token}".encode())], "method": "GET", "path": "/"})

    session = await verify_token(request)

    assert session.claims.get("auth_time") == expected
