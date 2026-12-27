"""/api/admin quote review routes (Phase 128 PR 3.1): authorisation, If-Match,
dossier, approval + PDF (never an email), list."""
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from src.api.routes import admin_quotes as routes
from src.auth.jwt_handler import verify_token
from src.core.exceptions import AppException
from src.repositories import conversation_repository, room_repository
from src.schemas.internal import UserSession
from src.services.client_profile import ClientProfile
from src.services.email.console import ConsoleProvider
from src.services.email.types import ProviderError
from tests.unit.firestore_fakes import FakeDb, FakeTransaction

PID = "p1"
QUOTE = ("projects", PID, "private_data", "quote")
T0 = datetime(2026, 10, 10, 9, tzinfo=UTC)


def _seed(db: FakeDb, **overrides) -> None:
    doc = {
        "doc_type": "quote", "project_id": PID, "user_id": "uid-1", "status": "pending_review",
        "quote_number": "PRV-2026-0001", "version": 2, "created_at": T0, "updated_at": T0,
        "items": [{"sku": "PIT-001", "description": "Pittura", "unit": "mq", "qty": 10.0,
                   "unit_price": 12.0, "total": 120.0, "manual_override": False}],
        "financials": {"subtotal": 120.0, "vat_rate": 0.22, "vat_amount": 26.4, "grand_total": 146.4},
        "client_snapshot": {"uid": "uid-1", "display_name": "Mario Rossi", "email": "m@x.it"},
        "request": {"summary": "Pittura soggiorno", "channel": "chat", "session_id": PID},
        "media": [{"media_id": "f1", "kind": "input_photo", "blob_path": f"user-uploads/{PID}/a.jpg",
                   "label": "Foto 1"}],
    }
    doc.update(overrides)
    db.put(*QUOTE, doc)
    db.put("projects", PID, {"name": "Cucina", "userId": "uid-1"})


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    monkeypatch.setattr(routes, "get_async_firestore_client", lambda: fake)

    async def run(body):
        return await body(FakeTransaction(fake), fake)

    monkeypatch.setattr(routes, "_run", run)
    monkeypatch.setattr(routes.svc, "sign_url_sync", lambda path, disposition: f"https://signed/{path}")
    monkeypatch.setattr(routes, "emit_audit_event", lambda *a, **k: None)
    return fake


def _client(role: str | None = "admin") -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)

    @app.exception_handler(AppException)
    async def _handler(_request: Request, exc: AppException):
        return JSONResponse(status_code=exc.status_code, content={"error_code": exc.error_code, "detail": exc.detail})

    async def _session():
        claims = {"role": role} if role else {}
        return UserSession(uid="admin-a", email="a@syd.it", is_authenticated=True, claims=claims)

    app.dependency_overrides[verify_token] = _session
    return TestClient(app)


@pytest.mark.parametrize(
    "path", ["/api/admin/me", "/api/admin/quotes", f"/api/admin/quotes/{PID}", f"/api/admin/quotes/{PID}/chat"]
)
def test_non_admin_is_refused(db, path):
    resp = _client(role=None).get(path)
    assert resp.status_code == 403 and resp.json()["error_code"] == "ADMIN_REQUIRED"


def test_me(db):
    assert _client().get("/api/admin/me").json() == {"uid": "admin-a", "email": "a@syd.it", "role": "admin", "mfa": False}


def test_dossier_has_client_request_media_and_etag(db):
    _seed(db)
    profile = ClientProfile(name="Mario Rossi", email="nuova@x.it")
    with patch.object(routes, "get_client_profile", new=AsyncMock(return_value=profile)):
        resp = _client().get(f"/api/admin/quotes/{PID}")

    assert resp.status_code == 200 and resp.headers["ETag"] == '"v2"'
    body = resp.json()
    assert body["project_name"] == "Cucina" and body["etag"] == '"v2"'
    assert body["quote"]["client_snapshot"]["display_name"] == "Mario Rossi"
    assert body["quote"]["request"]["summary"] == "Pittura soggiorno"
    assert body["media"][0]["url"] == f"https://signed/user-uploads/{PID}/a.jpg"
    assert body["client_profile_changed"] is True  # email changed since the snapshot


def test_dossier_says_the_client_is_in_another_chat_and_links_the_other_quotes(db):
    _seed(db)
    db.put("projects", PID, {"name": "Cucina", "userId": "uid-1", "frozen_at": T0})
    for pid, owner, status, day in (
        ("p2", "uid-1", "draft", 1), ("p3", "uid-1", "sent", 2), ("p4", "uid-1", "deleted", 3), ("p5", "uid-2", "sent", 4),
        ("p7", "uid-1", "accettato", 5),  # a status of before QuoteStatus
    ):
        db.put("projects", pid, {"userId": owner})
        db.put("projects", pid, "private_data", "quote", {
            "status": status, "quote_number": f"PRV-{pid}", "updated_at": T0 + timedelta(days=day),
        })
    db.put("projects", "p6", {"userId": "uid-1"})  # a chat without a quote

    with patch.object(routes, "get_client_profile", new=AsyncMock(return_value=ClientProfile())):
        frozen = _client().get(f"/api/admin/quotes/{PID}").json()

    assert frozen["chat_frozen"] is True
    assert [(q["project_id"], q["quote_number"], q["status"]) for q in frozen["other_quotes"]] == [
        ("p3", "PRV-p3", "sent"), ("p2", "PRV-p2", "draft"),
    ]


def test_the_team_works_on_the_quote_of_a_frozen_chat(db):
    _seed(db)
    db.put("projects", PID, {"name": "Cucina", "userId": "uid-1", "frozen_at": T0})
    client = _client()

    claimed = client.post(f"/api/admin/quotes/{PID}/claim")
    edited = client.patch(
        f"/api/admin/quotes/{PID}", json={"admin_notes": "Valido 30 giorni"}, headers={"If-Match": '"v2"'}
    )

    assert (claimed.status_code, edited.status_code) == (200, 200)
    assert db.get_data("projects", PID)["frozen_at"] == T0


def test_edit_needs_if_match_and_the_current_version(db):
    _seed(db)
    client = _client()
    body = {"admin_notes": "Valido 30 giorni"}

    assert client.patch(f"/api/admin/quotes/{PID}", json=body).status_code == 428
    stale = client.patch(f"/api/admin/quotes/{PID}", json=body, headers={"If-Match": '"v1"'})
    assert stale.status_code == 409 and stale.json()["error_code"] == "VERSION_CONFLICT"

    ok = client.patch(f"/api/admin/quotes/{PID}", json=body, headers={"If-Match": '"v2"'})
    assert ok.status_code == 200 and ok.headers["ETag"] == '"v3"'
    assert ok.json()["status"] == "in_review"
    assert db.get_data(*QUOTE)["admin_notes"] == "Valido 30 giorni"


def test_edit_rejects_unknown_fields(db):
    _seed(db)
    resp = _client().patch(f"/api/admin/quotes/{PID}", json={"status": "approved"}, headers={"If-Match": '"v2"'})
    assert resp.status_code == 422


def test_approve_renders_the_pdf_and_never_emails(db, monkeypatch):
    _seed(db)
    uploads: list[str] = []
    monkeypatch.setattr(routes.PdfService, "generate_pdf_bytes", lambda self, data: b"%PDF" + data["client_name"].encode())
    monkeypatch.setattr(routes.svc, "upload_pdf_sync", lambda data, path: uploads.append(path))

    resp = _client().post(f"/api/admin/quotes/{PID}/approve", headers={"If-Match": '"v2"'})

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "approved" and body["pdf_ready"] is True and body["pdf_preview_url"]
    assert uploads == [f"projects/{PID}/quotes/client/PRV-2026-0001_r2.pdf"]
    doc = db.get_data(*QUOTE)
    assert doc["pdf_blob_path"] == uploads[0] and doc["pdf_revision"] == 2
    assert not hasattr(routes, "NotificationService")  # approval and sending are separate steps


def test_pdf_failure_does_not_undo_the_approval(db, monkeypatch):
    _seed(db)

    def boom(self, data):
        raise RuntimeError("reportlab")

    monkeypatch.setattr(routes.PdfService, "generate_pdf_bytes", boom)
    resp = _client().post(f"/api/admin/quotes/{PID}/approve", headers={"If-Match": '"v2"'})
    assert resp.status_code == 200 and resp.json()["pdf_ready"] is False
    assert db.get_data(*QUOTE)["status"] == "approved"


def test_reject_requires_a_reason(db):
    _seed(db)
    client = _client()
    assert client.post(f"/api/admin/quotes/{PID}/reject", json={}).status_code == 422
    resp = client.post(f"/api/admin/quotes/{PID}/reject", json={"reason": "Fuori zona"})
    assert resp.status_code == 200 and resp.json()["status"] == "rejected"


def test_illegal_transition_is_409(db):
    _seed(db, status="rejected")
    resp = _client().post(f"/api/admin/quotes/{PID}/approve", headers={"If-Match": '"v2"'})
    assert resp.status_code == 409 and resp.json()["error_code"] == "INVALID_TRANSITION"


def test_media_url_with_readable_filename(db):
    _seed(db)
    resp = _client().get(f"/api/admin/quotes/{PID}/media/f1/url?disposition=attachment")
    assert resp.status_code == 200 and resp.json()["filename"] == "PRV-2026-0001_foto-1.jpg"
    assert _client().get(f"/api/admin/quotes/{PID}/media/nope/url").status_code == 404


def test_list_maps_status_shortcuts(db):
    rows = [routes.svc.list_row(PID, {"quote_number": "PRV-2026-0001", "status": "pending_review"})]
    with patch.object(routes.svc, "list_quotes", new=AsyncMock(return_value=(rows, "next"))) as listing:
        resp = _client().get("/api/admin/quotes?status=open&q=Rossi&limit=10")
    assert resp.status_code == 200
    assert resp.json()["items"][0]["quote_number"] == "PRV-2026-0001" and resp.json()["next_cursor"] == "next"
    _db, statuses, search, limit, cursor = listing.await_args.args
    assert statuses == ["draft", "pending_review", "in_review"] and search == "Rossi" and limit == 10


def test_unsafe_project_id_is_rejected(db):
    assert _client().get("/api/admin/quotes/..%2Fusers").status_code in (404, 422)


# ── Send (Phase 4: outbox) ────────────────────────────────────────────────────

APPROVED = {
    "status": "approved",
    "pdf_blob_path": f"projects/{PID}/quotes/PRV-2026-0001_r2.pdf",
    "pdf_revision": 2,
    "review": {"approved_by": "admin-a", "approved_at": T0, "approved_revision": 2},
}


@pytest.fixture
def mail(db, monkeypatch):
    """Real outbox + dispatcher on the fake Firestore, Console provider."""
    provider = ConsoleProvider()

    async def transact(_db, body):
        return await body(FakeTransaction(db))

    monkeypatch.setattr(routes.outbox, "_transact", transact)
    monkeypatch.setattr(routes.outbox, "_download_sync", lambda path: b"%PDF")
    monkeypatch.setattr(routes, "get_email_provider", lambda: provider)
    return provider


def test_send_defaults_prefill_the_client_email(db, mail):
    _seed(db, **APPROVED)
    resp = _client().get(f"/api/admin/quotes/{PID}/send-defaults")
    assert resp.status_code == 200
    body = resp.json()
    assert body["to"] == "m@x.it" and body["to_source"] == "snapshot"
    assert body["subject"] == "Bozza di preventivo PRV-2026-0001 – SYD Bioedilizia"
    assert body["attachment_name"] == "Bozza_preventivo_PRV-2026-0001.pdf"
    assert body["pdf_ready"] is True and body["revision"] == 2


def test_send_defaults_refuse_an_unapproved_quote(db, mail):
    _seed(db)  # pending_review
    assert _client().get(f"/api/admin/quotes/{PID}/send-defaults").status_code == 409


def test_send_needs_an_idempotency_key(db, mail):
    _seed(db, **APPROVED)
    resp = _client().post(f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"})
    assert resp.status_code == 428 and resp.json()["error_code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_send_to_a_recipient_chosen_by_the_admin(db, mail):
    _seed(db, **APPROVED)
    resp = _client().post(
        f"/api/admin/quotes/{PID}/send",
        json={"to": "altro.indirizzo@example.it", "cc": ["socio@example.it"], "message": "A presto"},
        headers={"Idempotency-Key": "click-0001"},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "sent" and body["delivery_status"] == "sent" and body["duplicate"] is False
    [email] = mail.sent
    assert email.to == "altro.indirizzo@example.it" and email.cc == ("socio@example.it",)
    assert "A presto" in email.text and email.attachments[0].content == b"%PDF"
    quote = db.get_data(*QUOTE)
    assert quote["status"] == "sent" and quote["delivery_status"] == "sent"


def test_double_click_sends_once(db, mail):
    _seed(db, **APPROVED)
    client = _client()
    first = client.post(f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"}, headers={"Idempotency-Key": "click-0002"})
    second = client.post(f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"}, headers={"Idempotency-Key": "click-0002"})
    assert first.json()["delivery_id"] == second.json()["delivery_id"]
    assert second.json()["duplicate"] is True and len(mail.sent) == 1


def test_send_validates_addresses(db, mail):
    _seed(db, **APPROVED)
    resp = _client().post(f"/api/admin/quotes/{PID}/send", json={"to": "non-una-email"},
                          headers={"Idempotency-Key": "click-0003"})
    assert resp.status_code == 422 and mail.sent == []


def test_provider_down_still_answers_and_keeps_the_send_queued(db, mail, monkeypatch):
    _seed(db, **APPROVED)

    class Down:
        name = "smtp"

        async def send(self, email):
            raise ProviderError("down")

    monkeypatch.setattr(routes, "get_email_provider", lambda: Down())
    resp = _client().post(f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"}, headers={"Idempotency-Key": "click-0004"})
    assert resp.status_code == 202 and resp.json()["delivery_status"] == "queued"
    entry = db.get_data("email_outbox", resp.json()["delivery_id"])
    assert entry["status"] == "pending" and entry["attempts"] == 1  # the sweeper will retry


def test_dossier_lists_the_deliveries(db, mail):
    _seed(db, **APPROVED)
    _client().post(f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"}, headers={"Idempotency-Key": "click-0005"})
    with patch.object(routes, "get_client_profile", new=AsyncMock(return_value=ClientProfile())):
        body = _client().get(f"/api/admin/quotes/{PID}").json()
    [delivery] = body["deliveries"]
    assert delivery["to"] == "m@x.it" and delivery["status"] == "sent" and delivery["revision"] == 2


# ── Revising a quote that was already SENT ───────────────────────────────────

SENT = {
    **APPROVED,
    "status": "sent",
    "delivery_status": "delivered",
    "last_delivery_id": "d-first",
    "sent_at": T0,
}


def test_a_sent_quote_can_be_reopened_for_revision_without_touching_what_the_client_got(db):
    _seed(db, **SENT)
    resp = _client().post(f"/api/admin/quotes/{PID}/reopen", json={"reason": "Prezzo del materiale cambiato"})
    assert resp.status_code == 200 and resp.json()["status"] == "in_review"

    doc = db.get_data(*QUOTE)
    assert doc["status"] == "in_review" and doc["review"]["locked_by"] == "admin-a"
    assert doc["review"]["reason"] == "Prezzo del materiale cambiato"
    # what the client was sent stays on record
    assert doc["pdf_blob_path"] == SENT["pdf_blob_path"] and doc["pdf_revision"] == 2
    assert doc["version"] == 3 and resp.json()["version"] == 3  # a new version, so r2.pdf is never reused
    assert doc["sent_at"] == T0 and doc["last_delivery_id"] == "d-first" and doc["delivery_status"] == "delivered"
    # the old approval is void
    assert "approved_revision" not in doc["review"] and "approved_by" not in doc["review"]


def test_a_quote_under_revision_cannot_be_sent_until_it_is_approved_again(db, mail):
    _seed(db, **SENT)
    client = _client()
    client.post(f"/api/admin/quotes/{PID}/reopen", json={"reason": "Correzione"})
    assert client.get(f"/api/admin/quotes/{PID}/send-defaults").status_code == 409
    resp = client.post(
        f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"}, headers={"Idempotency-Key": "revise-0001"}
    )
    assert resp.status_code == 409 and resp.json()["error_code"] == "INVALID_TRANSITION"
    assert mail.sent == []  # nothing reached the client


def test_revise_edit_approve_then_send_again(db, mail, monkeypatch):
    _seed(db, **SENT)
    monkeypatch.setattr(routes.PdfService, "generate_pdf_bytes", lambda self, data: b"%PDF")
    uploads: list[str] = []
    monkeypatch.setattr(routes.svc, "upload_pdf_sync", lambda data, path: uploads.append(path))
    client = _client()

    assert client.post(f"/api/admin/quotes/{PID}/reopen", json={"reason": "Nuovo prezzo"}).status_code == 200
    items = [{"sku": "PIT-001", "description": "Pittura", "unit": "mq", "qty": 12.0, "unit_price": 13.0,
              "total": 156.0, "manual_override": True}]
    edited = client.patch(f"/api/admin/quotes/{PID}", json={"items": items, "reason": "Nuovo prezzo"},
                          headers={"If-Match": '"v3"'})
    assert edited.status_code == 200 and edited.json()["version"] == 4  # a new revision, same quote number

    approved = client.post(f"/api/admin/quotes/{PID}/approve", headers={"If-Match": '"v4"'})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert uploads == [f"projects/{PID}/quotes/client/PRV-2026-0001_r4.pdf"]  # the first PDF (r2) is not overwritten

    sent = client.post(f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"}, headers={"Idempotency-Key": "revise-0002"})
    assert sent.status_code == 202 and sent.json()["status"] == "sent"
    assert db.get_data(*QUOTE)["last_delivery_id"] != "d-first"  # a second delivery, the first stays in the history


def test_revise_then_approve_without_editing_does_not_overwrite_the_pdf_the_client_got(db, mail, monkeypatch):
    _seed(db, **SENT)
    monkeypatch.setattr(routes.PdfService, "generate_pdf_bytes", lambda self, data: b"%PDF")
    uploads: list[str] = []
    monkeypatch.setattr(routes.svc, "upload_pdf_sync", lambda data, path: uploads.append(path))
    client = _client()

    reopened = client.post(f"/api/admin/quotes/{PID}/reopen", json={"reason": "Ricontrollo"})
    assert reopened.status_code == 200
    approved = client.post(f"/api/admin/quotes/{PID}/approve", headers={"If-Match": f'"v{reopened.json()["version"]}"'})
    assert approved.status_code == 200
    assert uploads and uploads != [SENT["pdf_blob_path"]]
    assert all(path != SENT["pdf_blob_path"] for path in uploads)
    # the revision that records the reopen keeps the reason
    revision = db.get_data(*QUOTE, "revisions", "3")
    assert revision["reason"] == "Ricontrollo"


def test_a_sent_quote_whose_email_is_still_queued_cannot_be_revised(db):
    _seed(db, **{**SENT, "delivery_status": "queued"})
    resp = _client().post(f"/api/admin/quotes/{PID}/reopen", json={"reason": "Correzione"})
    assert resp.status_code == 409 and resp.json()["error_code"] == "DELIVERY_PENDING"
    assert db.get_data(*QUOTE)["status"] == "sent"


def test_a_sent_quote_whose_email_is_still_queued_cannot_be_sent_again(db, mail):
    _seed(db, **{**SENT, "delivery_status": "queued"})
    client = _client()
    defaults = client.get(f"/api/admin/quotes/{PID}/send-defaults")
    send = client.post(f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"}, headers={"Idempotency-Key": "click-0006"})
    for resp in (defaults, send):
        assert resp.status_code == 409 and resp.json()["error_code"] == "DELIVERY_PENDING"
    assert mail.sent == [] and db.get_data(*QUOTE)["last_delivery_id"] == "d-first"


def _seed_queued_email(db: FakeDb, next_attempt_at: datetime) -> None:
    """A sent quote whose email is waiting in the outbox for its next attempt."""
    _seed(db, **{**SENT, "delivery_status": "queued"})
    db.put(*QUOTE, "deliveries", "d-first", {
        "delivery_id": "d-first", "to": "m@x.it", "cc": [], "subject": None, "message": None, "revision": 2,
        "pdf_blob_path": SENT["pdf_blob_path"], "status": "queued", "attempts": 1, "events": [],
    })
    db.put("email_outbox", "d-first", {
        "kind": "quote_delivery", "project_id": PID, "delivery_id": "d-first", "status": "pending",
        "attempts": 1, "next_attempt_at": next_attempt_at,
    })


def test_a_quote_whose_email_never_left_can_be_revised(db, mail):
    _seed_queued_email(db, next_attempt_at=T0)  # due long ago
    resp = _client().post(f"/api/admin/quotes/{PID}/reopen", json={"reason": "Prezzo sbagliato"})
    assert resp.status_code == 200 and resp.json()["status"] == "in_review"
    # The version under correction does not reach the client, now or later.
    assert mail.sent == [] and db.get_data("email_outbox", "d-first")["status"] == "dead"
    assert db.get_data(*QUOTE, "deliveries", "d-first")["status"] == "failed"
    assert db.get_data(*QUOTE)["delivery_status"] == "failed"


def test_a_quote_whose_email_never_left_can_be_sent_again(db, mail):
    _seed_queued_email(db, next_attempt_at=T0)
    client = _client()
    assert client.get(f"/api/admin/quotes/{PID}/send-defaults").status_code == 200
    assert mail.sent == [] and db.get_data("email_outbox", "d-first")["status"] == "pending"  # reading changes nothing
    resp = client.post(f"/api/admin/quotes/{PID}/send", json={"to": "altro@x.it"},
                       headers={"Idempotency-Key": "click-0007"})
    assert resp.status_code == 202 and [email.to for email in mail.sent] == ["altro@x.it"]
    assert db.get_data("email_outbox", "d-first")["status"] == "dead"


def test_a_quote_whose_email_is_due_soon_stays_blocked(db, mail):
    _seed_queued_email(db, next_attempt_at=datetime.now(UTC) + timedelta(minutes=5))
    client = _client()
    for resp in (
        client.get(f"/api/admin/quotes/{PID}/send-defaults"),
        client.post(f"/api/admin/quotes/{PID}/send", json={"to": "m@x.it"}, headers={"Idempotency-Key": "click-0008"}),
        client.post(f"/api/admin/quotes/{PID}/reopen", json={"reason": "Correzione"}),
    ):
        assert resp.status_code == 409 and resp.json()["error_code"] == "DELIVERY_PENDING"
    assert db.get_data("email_outbox", "d-first")["status"] == "pending"


def test_revision_api_leaves_out_specs(db):
    _seed(db)
    spec = {"measures": [], "packages": [{"assembly_id": "ASM-BAGNO-FULL", "conditions": []}],
            "element_choices": [], "extra_items": [], "unmapped_work_requests": [],
            "library_version": "2.0.0", "generated_at": T0}
    db.put(*QUOTE, "revisions", "1", {"version": 1, "actor_kind": "ai", "created_at": T0,
                                      "specs": [{"room_id": "bagno1", "spec": spec}]})

    resp = _client().get(f"/api/admin/quotes/{PID}/revisions/1")
    assert resp.status_code == 200
    assert resp.json()["version"] == 1 and "specs" not in resp.json()


def test_a_revision_with_a_spec_of_an_older_shape_still_opens(db):
    # The API never returns the specs: a later change of their shape must not break old revisions.
    _seed(db)
    db.put(*QUOTE, "revisions", "1", {"version": 1, "actor_kind": "ai", "created_at": T0,
                                      "specs": [{"room_id": "bagno1", "spec": {"old_field": 1}}]})

    assert _client().get(f"/api/admin/quotes/{PID}/revisions/1").status_code == 200


def test_the_client_chat_highlights_the_change_asked_with_the_team(db, monkeypatch):
    monkeypatch.setattr(conversation_repository, "get_async_firestore_client", lambda: db)
    monkeypatch.setattr(room_repository, "get_async_firestore_client", lambda: db)
    t_submit = datetime(2026, 10, 11, 9, tzinfo=UTC)
    _seed(db, submitted_at=t_submit, client_followup={"requested_at": T0, "count": 1, "version": 2})
    db.put("sessions", PID, "messages", "m1", {"role": "user", "content": "rifate il bagno", "timestamp": T0})
    db.put("sessions", PID, "messages", "m2", {
        "role": "user", "content": "aggiungo la cucina", "timestamp": datetime(2026, 10, 12, 9, tzinfo=UTC),
    })

    resp = _client().get(f"/api/admin/quotes/{PID}/chat")

    assert resp.status_code == 200
    body = resp.json()
    assert body["change_kind"] == "followup" and body["truncated"] is False
    assert [(m["text"], m["in_change"]) for m in body["messages"]] == [
        ("rifate il bagno", False), ("aggiungo la cucina", True),
    ]


def test_the_client_chat_of_a_missing_quote_is_not_found(db):
    resp = _client().get(f"/api/admin/quotes/{PID}/chat")
    assert resp.status_code == 404 and resp.json()["error_code"] == "QUOTE_NOT_FOUND"


def test_dossier_carries_the_ai_proposal_without_its_specs(db):
    _seed(db)
    db.put("projects", PID, "private_data", "quote_proposal", {
        "based_on_version": 2, "created_at": T0, "summary": "Salone: pittura",
        "items": [{"sku": "PIT-001", "description": "Pittura", "unit": "mq", "qty": 30.0,
                   "unit_price": 12.0, "total": 360.0, "manual_override": False}],
        "estimate": {"low": 400.0, "high": 520.0, "precision": 70, "policy_version": "v1"},
        "specs": [],
    })
    with patch.object(routes, "get_client_profile", new=AsyncMock(return_value=None)):
        body = _client().get(f"/api/admin/quotes/{PID}").json()

    proposal = body["proposal"]
    assert proposal["based_on_version"] == 2 and proposal["summary"] == "Salone: pittura"
    assert proposal["estimate"]["low"] == 400.0 and proposal["items"][0]["sku"] == "PIT-001"
    assert "specs" not in proposal


def test_dossier_without_a_proposal(db):
    _seed(db)
    with patch.object(routes, "get_client_profile", new=AsyncMock(return_value=None)):
        body = _client().get(f"/api/admin/quotes/{PID}").json()

    assert body["proposal"] is None


def _seed_proposal(db: FakeDb, based_on_version: int = 2) -> None:
    db.put("projects", PID, "private_data", "quote_proposal", {
        "based_on_version": based_on_version, "created_at": T0, "summary": "Aggiunto il bagno",
        "items": [{"sku": "BAG-RIV-001", "description": "Rivestimento", "unit": "mq", "qty": 10.0,
                   "unit_price": 40.0, "total": 400.0, "manual_override": False}],
        "financials": {"subtotal": 400.0, "vat_rate": 0.22, "vat_amount": 88.0, "grand_total": 488.0},
    })


def test_apply_proposal_needs_if_match_and_answers_the_new_etag(db):
    _seed(db)
    _seed_proposal(db)
    client = _client()
    url = f"/api/admin/quotes/{PID}/proposal/apply"

    seen = {"proposal_created_at": T0.isoformat()}

    assert client.post(url, json=seen).status_code == 428
    assert client.post(url, headers={"If-Match": '"v2"'}).status_code == 422  # which proposal the admin saw
    ok = client.post(url, json=seen, headers={"If-Match": '"v2"'})

    assert ok.status_code == 200 and ok.headers["ETag"] == '"v3"' and ok.json()["version"] == 3
    assert db.get_data(*QUOTE)["items"][0]["sku"] == "BAG-RIV-001"
    again = client.post(url, json=seen, headers={"If-Match": '"v3"'})
    assert again.status_code == 409 and again.json()["error_code"] == "PROPOSAL_OUTDATED"


def test_apply_a_proposal_replaced_since_the_admin_saw_it_is_409(db):
    _seed(db)
    _seed_proposal(db)
    resp = _client().post(f"/api/admin/quotes/{PID}/proposal/apply", headers={"If-Match": '"v2"'},
                          json={"proposal_created_at": "2026-10-10T08:00:00+00:00"})
    assert resp.status_code == 409 and resp.json()["error_code"] == "PROPOSAL_OUTDATED"


def test_apply_without_a_proposal_is_404(db):
    _seed(db)
    resp = _client().post(f"/api/admin/quotes/{PID}/proposal/apply", headers={"If-Match": '"v2"'},
                          json={"proposal_created_at": T0.isoformat()})
    assert resp.status_code == 404 and resp.json()["error_code"] == "PROPOSAL_NOT_FOUND"


def test_apply_proposal_is_admin_only(db):
    resp = _client(role=None).post(f"/api/admin/quotes/{PID}/proposal/apply", headers={"If-Match": '"v2"'},
                                   json={"proposal_created_at": T0.isoformat()})
    assert resp.status_code == 403


# ── Rooms the client cleared (PR 3 of the card fixes, D8) ─────────────────────

def _seed_room(db: FakeDb, room_id: str, label: str, cleared_at: object = None) -> None:
    doc = {"room_id": room_id, "label": label, "room_type": "bagno", "created_at": T0, "updated_at": T0,
           "intervention_spec": {"library_version": "2.1.0", "generated_at": T0}}
    if cleared_at is not None:
        doc["cleared_at"] = cleared_at
    db.put("projects", PID, "rooms", room_id, doc)


def test_dossier_lists_the_rooms_the_client_cleared(db):
    _seed(db)
    _seed_room(db, "bagno1", "Bagno", cleared_at=T0)
    _seed_room(db, "cucina1", "Cucina")
    with patch.object(routes, "get_client_profile", new=AsyncMock(return_value=None)):
        body = _client().get(f"/api/admin/quotes/{PID}").json()

    assert [(r["room_id"], r["label"]) for r in body["archived_rooms"]] == [("bagno1", "Bagno")]
    assert body["archived_rooms"][0]["cleared_at"].startswith("2026")
    assert "intervention_spec" not in body["archived_rooms"][0]


def test_dossier_without_cleared_rooms(db):
    _seed(db)
    _seed_room(db, "cucina1", "Cucina")
    with patch.object(routes, "get_client_profile", new=AsyncMock(return_value=None)):
        body = _client().get(f"/api/admin/quotes/{PID}").json()

    assert body["archived_rooms"] == []


# ── Restore an earlier revision (29 Nov 2026) ─────────────────────────────────

def _seed_revision_1(db: FakeDb) -> None:
    db.put(*QUOTE, "revisions", "1", {
        "version": 1, "actor_kind": "ai", "created_at": T0,
        "items": [{"sku": "BAG-001", "description": "Bagno", "unit": "cad", "qty": 1.0,
                   "unit_price": 300.0, "total": 300.0, "manual_override": False}],
        "financials": {"subtotal": 300.0, "vat_rate": 0.22, "vat_amount": 66.0, "grand_total": 366.0},
    })


def test_restore_route_requires_if_match(db):
    _seed(db)
    _seed_revision_1(db)
    resp = _client().post(f"/api/admin/quotes/{PID}/revisions/1/restore")
    assert resp.status_code == 428
    assert db.get_data(*QUOTE)["version"] == 2


def test_restore_route_audits_and_returns_etag(db, monkeypatch):
    _seed(db)
    _seed_revision_1(db)
    audits = []
    monkeypatch.setattr(routes, "emit_audit_event", lambda *a, **k: audits.append((a, k)))

    resp = _client().post(f"/api/admin/quotes/{PID}/revisions/1/restore", headers={"If-Match": '"v2"'})

    assert resp.status_code == 200 and resp.headers["ETag"] == '"v3"' and resp.json()["version"] == 3
    assert db.get_data(*QUOTE)["items"][0]["sku"] == "BAG-001"
    [(args, kwargs)] = audits
    assert args[0] == routes.AuditAction.QUOTE_RESTORE_REVISION == "quote.restore_revision"
    assert kwargs["metadata"] == {"quote_number": "PRV-2026-0001", "version": 3, "restored_version": 1}


def test_restore_route_refuses_the_current_revision(db):
    _seed(db)
    resp = _client().post(f"/api/admin/quotes/{PID}/revisions/2/restore", headers={"If-Match": '"v2"'})
    assert resp.status_code == 409 and resp.json()["error_code"] == "REVISION_NOT_RESTORABLE"


def test_restore_route_requires_admin(db):
    _seed(db)
    _seed_revision_1(db)
    resp = _client(role=None).post(f"/api/admin/quotes/{PID}/revisions/1/restore", headers={"If-Match": '"v2"'})
    assert resp.status_code == 403
    assert db.get_data(*QUOTE)["version"] == 2
