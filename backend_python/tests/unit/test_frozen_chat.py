"""A frozen chat is closed to the client and to a reply still running, open to the team
(src/db/projects/freeze.py)."""
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from main import app
from src.api.routes import projects_router, quote_routes, update_metadata
from src.auth.jwt_handler import get_current_user_id, verify_token
from src.core.exceptions import ChatFrozen
from src.core.rate_limit import limiter
from src.db import transactions
from src.db.projects import mutations, queries
from src.repositories import conversation_repository, room_repository, spec_store
from src.schemas.internal import UserSession
from src.schemas.quote import QuoteFinancials, QuoteItem, QuoteRequest, QuoteSchema
from src.schemas.room import RoomSchema
from src.services import chat_clear, confirmation_service, quote_drafts, quote_followup, quote_submission
from src.services.chat_merge.service import ChatMergeError, merge_chat
from src.tools import quote_tools, room_tools
from tests.unit.firestore_fakes import FakeBucket, FakeDb, FakeTransaction, run_fake_transaction

PID = "proj1"
OWNER = "owner-uid"
T0 = datetime(2026, 12, 25, tzinfo=UTC)
LINE = {"sku": "PIT-001", "description": "Pittura", "unit": "mq", "qty": 10.0, "unit_price": 12.0, "total": 120.0}
DETAILS = {
    "id": PID, "footage_sqm": 80, "property_type": "villa", "budget_cap": 1000,
    "address": {"street": "Via Roma 1", "city": "Roma", "zip": "00100"},
}
KEY = {"Idempotency-Key": "click-00000001"}


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    monkeypatch.setattr(transactions, "run_transaction", run_fake_transaction)
    for module in (
        projects_router, quote_routes, mutations, queries, conversation_repository, room_repository,
        spec_store, chat_clear, confirmation_service, quote_submission, quote_tools,
    ):
        monkeypatch.setattr(module, "get_async_firestore_client", lambda: fake)

    async def transact(_db, body):
        return await body(FakeTransaction(fake))

    monkeypatch.setattr(quote_submission, "_transact", transact)
    monkeypatch.setattr(quote_followup, "_transact", transact)
    monkeypatch.setattr(update_metadata, "project_document", lambda project_id: fake.get_data("projects", project_id))
    monkeypatch.setattr(update_metadata, "get_storage_client", MagicMock())
    _sign_in(UserSession(uid=OWNER, email="o@x.it", is_authenticated=True))
    limiter.reset()
    for collection in ("sessions", "projects"):
        fake.put(collection, PID, {"userId": OWNER, "frozen_at": T0, "title": "Casa", "name": "Casa"})
    room = RoomSchema(room_id="bagno1", label="Bagno", room_type="bagno", created_at=T0, updated_at=T0)
    fake.put("projects", PID, "rooms", "bagno1", room.model_dump())
    fake.put("projects", PID, "files", "f1", {"type": "image", "uploadedAt": T0})
    _quote(fake, "draft")
    yield fake
    app.dependency_overrides.clear()


def _sign_in(user: UserSession) -> None:
    app.dependency_overrides[verify_token] = lambda: user
    app.dependency_overrides[get_current_user_id] = lambda: user.uid


def _quote(db: FakeDb, status: str) -> None:
    db.put("projects", PID, "private_data", "quote", {
        "status": status, "version": 1, "quote_number": "PRV-2026-0001", "items": [LINE],
        "project_id": PID, "user_id": OWNER,
        "financials": {"subtotal": 120.0, "vat_rate": 0.22, "vat_amount": 26.4, "grand_total": 146.4},
    })


async def _call(method: str, url: str, **kwargs):
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, url, **kwargs)


CLIENT_WRITES = [
    ("POST", f"/api/quote/{PID}/submit", {"headers": KEY}),
    ("POST", f"/api/quote/{PID}/proposal/submit", {"headers": KEY}),
    ("DELETE", f"/api/quote/{PID}", {}),
    ("PUT", f"/api/projects/{PID}/confirmations/bagno1", {"json": {"measures": [{"name": "mq", "value": 6}]}}),
    ("POST", f"/api/projects/{PID}/rooms", {"json": {"label": "Cucina", "room_type": "cucina"}}),
    ("PATCH", f"/api/projects/{PID}/rooms/bagno1", {"json": {"label": "Bagno ospiti"}}),
    ("PATCH", f"/api/projects/{PID}/files/f1", {"json": {"room_id": "bagno1"}}),
    ("DELETE", f"/api/projects/{PID}/files/f1", {}),
    ("POST", "/api/upload/signed/init", {"json": {
        "session_id": PID, "media_kind": "video", "filename": "clip.mp4", "mime_type": "video/mp4", "size_bytes": 1024,
    }}),
    ("PATCH", f"/api/projects/{PID}/details", {"json": DETAILS}),
    ("POST", f"/api/chat/{PID}/clear", {"json": {}}),
    ("POST", f"/api/chat/{PID}/clear", {"json": {"room_id": "bagno1"}}),
    ("POST", "/api/upload/image", {
        "data": {"session_id": PID}, "files": {"file": ("a.png", b"\x89PNG\r\n\x1a\n" + b"\0" * 64, "image/png")},
    }),
    ("POST", "/api/update-file-metadata", {"json": {
        "project_id": PID, "file_path": f"user-uploads/{PID}/a.jpg", "status": "approvato",
    }}),
]


@pytest.mark.parametrize(("method", "url", "kwargs"), CLIENT_WRITES, ids=lambda v: v if isinstance(v, str) else "")
async def test_every_write_of_the_client_is_refused(db, method, url, kwargs):
    before = dict(db.docs)

    resp = await _call(method, url, **kwargs)

    assert (resp.status_code, resp.json().get("error_code")) == (409, "CHAT_FROZEN"), resp.text
    assert db.docs == before


@pytest.mark.parametrize("url", [
    f"/api/quote/{PID}", f"/api/quote/{PID}/history", f"/api/projects/{PID}/rooms",
    f"/api/projects/{PID}/confirmations", f"/api/quote/user/{OWNER}",
])
async def test_the_client_still_reads_it(db, url):
    assert (await _call("GET", url)).status_code == 200


async def test_the_quotes_list_says_which_chat_is_frozen(db):
    db.put("projects", "p2", {"userId": OWNER, "name": "Casa"})
    db.put("projects", "p2", "private_data", "quote", {"status": "draft", "items": []})

    rows = (await _call("GET", f"/api/quote/user/{OWNER}")).json()

    assert {row["project_id"]: row["chat_frozen"] for row in rows} == {PID: True, "p2": False}


async def test_a_repeated_send_still_answers_what_happened(db):
    """The first request got through, then the client opened another chat."""
    _quote(db, "pending_review")

    resp = await _call("POST", f"/api/quote/{PID}/submit", headers=KEY)

    assert resp.status_code == 200 and resp.json()["duplicate"] is True


async def test_the_team_is_not_stopped(db):
    _sign_in(UserSession(uid="admin", email="a@syd.it", is_authenticated=True, claims={"role": "admin"}))

    assert (await _call("DELETE", f"/api/quote/{PID}")).status_code == 204


async def test_a_frozen_chat_stays_closed_to_others_as_before(db):
    _sign_in(UserSession(uid="someone", email="s@x.it", is_authenticated=True))

    for method, url, kwargs in CLIENT_WRITES:
        assert (await _call(method, url, **kwargs)).status_code in (403, 404), url


# ── A reply still running when the client opened another chat ────────────────


def _draft() -> QuoteSchema:
    return QuoteSchema(
        project_id=PID, user_id=OWNER, items=[QuoteItem(**LINE)],
        financials=QuoteFinancials(subtotal=120, vat_rate=0.22, vat_amount=26.4, grand_total=146.4),
    )


@pytest.mark.parametrize("status", ["draft", "sent", "deleted"])
async def test_it_writes_no_draft(db, status):
    _quote(db, status)
    before = dict(db.docs)

    with pytest.raises(ChatFrozen):
        await quote_drafts.apply_ai_draft(FakeTransaction(db), db, PID, _draft(), QuoteRequest(channel="chat"), T0)

    assert db.docs == before


async def test_it_stages_no_change_and_keeps_the_waiting_one(db):
    _quote(db, "pending_review")
    db.put("projects", PID, "private_data", "quote_proposal_pending", {"staged_on_version": 1, "items": [LINE]})
    before = dict(db.docs)

    with pytest.raises(ChatFrozen):
        await quote_followup.stage_proposal(db, PID, proposal=MagicMock())
    with pytest.raises(ChatFrozen):
        await quote_followup.send_pending_proposal(db, PID)

    assert db.docs == before


async def test_it_saves_no_spec(db):
    before = dict(db.docs)

    with pytest.raises(ChatFrozen):
        await spec_store.get_spec_store().update(PID, "bagno1", MagicMock())

    assert db.docs == before


async def test_the_quote_tool_says_so(db, monkeypatch):
    monkeypatch.setattr(quote_tools, "_analysis_refused", AsyncMock(side_effect=ChatFrozen()))

    reply = await quote_tools.suggest_quote_items(PID, PID, OWNER)

    assert reply == quote_tools.CHAT_FROZEN_REPLY


async def test_the_room_tools_change_nothing(db):
    before = dict(db.docs)

    created, _ = await room_tools.select_room(PID, "Cucina", "cucina")
    renamed, _ = await room_tools.rename_room(PID, "bagno1", "Bagno ospiti", "bagno")
    moved = await room_tools.assign_media(PID, "f1", "bagno1")
    found, _ = await room_tools.select_room(PID, "Bagno", "bagno")

    assert {created["message"], renamed["message"], moved["message"]} == {ChatFrozen().message}
    assert found["status"] == "success"  # reading goes on
    assert db.docs == before


async def test_a_claim_sent_again_does_not_merge_the_chat_left(db):
    """The guest's chat became the account's, then the user opened a new one: the same
    claim asked again must not copy the first into the second."""
    db.docs.pop(("projects", PID, "private_data", "quote"))
    db.put("sessions", "new", {"userId": OWNER})

    with pytest.raises(ChatMergeError):
        await merge_chat(db, MagicMock(bucket=FakeBucket()), PID, "new", now=T0)


# ── The start of a turn, the clear ───────────────────────────────────────────


async def test_a_turn_does_not_start_in_a_chat_just_frozen(db):
    """The other device opened a new chat after the turn's check of the user's chat."""
    before = dict(db.docs)

    with pytest.raises(ChatFrozen):
        await conversation_repository.ConversationRepository().ensure_session(PID, OWNER, is_guest=False)

    assert db.docs == before


async def test_a_chat_is_marked_used_before_the_reply_and_free_again_once_cleared(db):
    repo = conversation_repository.ConversationRepository()
    db.put("sessions", "s2", {"userId": OWNER})
    db.put("projects", "s2", {"userId": OWNER})

    await repo.ensure_session("s2", OWNER, is_guest=False)
    first = db.get_data("sessions", "s2")["used_at"]
    await repo.ensure_session("s2", OWNER, is_guest=False)
    assert db.get_data("sessions", "s2")["used_at"] == first

    await repo.clear_messages("s2", room_id="bagno1", soft_archive=False, archived_at=T0)
    assert "used_at" in db.get_data("sessions", "s2")
    await repo.clear_messages("s2", room_id=None, soft_archive=False, archived_at=T0)
    assert "used_at" not in db.get_data("sessions", "s2")


async def test_house_details_without_a_budget_are_read(db):
    """A new chat takes the house from the one before, not the budget of its works."""
    house = {key: DETAILS[key] for key in ("id", "footage_sqm", "property_type", "address")}
    db.put("sessions", PID, {"userId": OWNER, "constructionDetails": house, "createdAt": T0, "updatedAt": T0})

    project = await queries.get_project(PID, OWNER)

    assert project.construction_details.footage_sqm == 80
    assert project.construction_details.budget_cap is None
