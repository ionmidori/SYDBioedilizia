"""GET /api/me/chat: the signed-in user's chat id, assigned by the backend (Phase 139)."""
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from main import app_exception_handler
from src.api.routes import me as routes
from src.auth.jwt_handler import verify_token
from src.core.exceptions import AppException
from src.core.rate_limit import limiter
from src.db import transactions
from src.schemas.internal import UserSession
from src.services.user_chat import chats, service
from tests.unit.firestore_fakes import FakeDb, FakeTransaction

USER = "user-uid-1"
NOW = datetime(2026, 12, 25, tzinfo=UTC)
REGISTERED = UserSession(uid=USER, email="u@test.com", is_authenticated=True)
ANONYMOUS = UserSession(uid="anon-uid-1", is_authenticated=True, is_anonymous=True)


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()

    async def transact(_db, body):
        return await body(FakeTransaction(fake))

    monkeypatch.setattr(transactions, "run_transaction", transact)
    monkeypatch.setattr(routes, "get_async_firestore_client", lambda: fake)
    for module in (service, chats):
        monkeypatch.setattr(module, "emit_audit_event", lambda *args, **kwargs: None)
    limiter.reset()
    return fake


def _client(user: UserSession | None) -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    app.add_exception_handler(AppException, app_exception_handler)
    if user is not None:
        async def override_verify_token():
            return user

        app.dependency_overrides[verify_token] = override_verify_token
    return TestClient(app)


def test_returns_the_users_chat(db):
    db.put("sessions", "uuid-mine", {"userId": USER})

    resp = _client(REGISTERED).get("/api/me/chat")

    assert resp.status_code == 200
    assert resp.json() == {"chat_id": "uuid-mine", "created": False}
    assert db.get_data("users", USER)["chat_id"] == "uuid-mine"


def test_creates_the_chat_once(db):
    client = _client(REGISTERED)

    first = client.get("/api/me/chat").json()
    second = client.get("/api/me/chat").json()

    assert first["created"] is True
    assert second == {"chat_id": first["chat_id"], "created": False}


def test_guest_is_refused(db):
    resp = _client(ANONYMOUS).get("/api/me/chat")

    assert resp.status_code == 403
    assert resp.json()["error_code"] == "USER_CHAT_SIGN_IN_REQUIRED"
    assert db.docs == {}


def test_requires_a_token(db):
    resp = _client(None).get("/api/me/chat")

    assert resp.status_code == 401


def test_is_rate_limited(db):
    client = _client(REGISTERED)
    statuses = [client.get("/api/me/chat").status_code for _ in range(61)]

    assert statuses[:60] == [200] * 60
    assert statuses[60] == 429


def test_new_chat_there_and_back(db):
    db.put("sessions", "a", {"userId": USER, "messageCount": 1})
    db.put("sessions", "a", "messages", "m", {"role": "user", "content": "Rifare il bagno", "timestamp": NOW})
    client = _client(REGISTERED)
    client.get("/api/me/chat")

    new = client.post("/api/me/chats", json={"from_chat_id": "a"})
    again = client.post("/api/me/chats", json={"from_chat_id": "a"})
    listed = client.get("/api/me/chats").json()["chats"]
    back = client.post("/api/me/chats/a/open")

    assert new.status_code == 200 and new.json()["created"] is True
    assert again.json() == {"chat_id": new.json()["chat_id"], "created": False}
    assert [(c["chat_id"], c["title"], c["active"]) for c in listed] == [
        (new.json()["chat_id"], "Nuova chat", True), ("a", "Rifare il bagno", False),
    ]
    assert back.json() == {"chat_id": "a", "created": False}
    assert client.get("/api/me/chat").json()["chat_id"] == "a"


@pytest.mark.parametrize(("method", "url", "body"), [
    ("GET", "/api/me/chats", None),
    ("POST", "/api/me/chats", {"from_chat_id": "a"}),
    ("POST", "/api/me/chats/a/open", None),
])
def test_the_chats_are_for_registered_users(db, method, url, body):
    guest = _client(ANONYMOUS).request(method, url, json=body)

    assert (guest.status_code, guest.json()["error_code"]) == (403, "USER_CHAT_SIGN_IN_REQUIRED")
    assert _client(None).request(method, url, json=body).status_code == 401
    assert db.docs == {}


def test_a_chat_of_another_user_is_not_found(db):
    db.put("sessions", "b", {"userId": "someone-else"})

    resp = _client(REGISTERED).post("/api/me/chats/b/open")

    assert resp.status_code == 404
    assert db.get_data("users", USER) is None
