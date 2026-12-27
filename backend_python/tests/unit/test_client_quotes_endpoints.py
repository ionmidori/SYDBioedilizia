"""
Client area "Preventivi" endpoints — PR client-quotes-section.

- GET /quote/user/{uid}: project_name + pdf_available; grand_total MASKED for
  non-admin callers unless the quote is approved (draft confidentiality).
- GET /quote/{id}/pdf: uses the stored pdf_blob_path (fix: the legacy fixed
  path projects/{id}/quote.pdf was never written by the pipeline) and is
  gated to approved quotes for non-admin callers.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from main import app as main_app
from src.api.routes.quote_routes import router
from src.auth.jwt_handler import verify_token
from src.schemas.internal import UserSession
from src.services.client_quote_summary import PHRASES
from src.services.price_book import seed_items

OWNER_UID = "client-uid-123"


def _make_client(role: str | None = None, uid: str = OWNER_UID) -> TestClient:
    app = FastAPI()
    app.include_router(router)

    async def override_verify_token():
        claims = {"role": role} if role else {}
        return UserSession(uid=uid, email="u@test.com", claims=claims)

    app.dependency_overrides[verify_token] = override_verify_token
    return TestClient(app)


def _quote_doc(status_: str, grand_total: float = 1000.0, blob_path: str | None = None):
    doc = MagicMock()
    doc.exists = True
    data = {
        "status": status_,
        "financials": {"grand_total": grand_total},
        "items": [{"x": 1}, {"x": 2}],
        "updated_at": "2026-07-23T10:00:00",
    }
    if blob_path:
        data["pdf_blob_path"] = blob_path
    doc.to_dict.return_value = data
    return doc


def _project_doc(pid: str, quote_doc) -> MagicMock:
    proj = MagicMock()
    proj.id = pid
    proj.to_dict.return_value = {"userId": OWNER_UID, "name": f"Progetto {pid}"}
    proj.reference.collection.return_value.document.return_value.get = AsyncMock(
        return_value=quote_doc
    )
    return proj


class TestListUserQuotes:
    def _db_with(self, project_docs):
        db = MagicMock()
        query = MagicMock()
        query.get = AsyncMock(return_value=project_docs)
        db.collection.return_value.where.return_value = query
        return db

    def test_non_admin_sees_masked_total_for_pending_quote(self):
        db = self._db_with([_project_doc("p1", _quote_doc("pending_review"))])
        with patch("src.api.routes.quote_routes.get_async_firestore_client", return_value=db):
            resp = _make_client().get(f"/api/quote/user/{OWNER_UID}")

        assert resp.status_code == 200
        [row] = resp.json()
        assert row["status"] == "pending_review"
        assert row["grand_total"] == 0.0  # confidential until approval
        assert row["project_name"] == "Progetto p1"
        assert row["pdf_available"] is False

    def test_non_admin_sees_total_and_pdf_for_approved_quote(self):
        quote = _quote_doc("approved", blob_path="projects/p1/quotes/quote_1.pdf")
        db = self._db_with([_project_doc("p1", quote)])
        with patch("src.api.routes.quote_routes.get_async_firestore_client", return_value=db):
            resp = _make_client().get(f"/api/quote/user/{OWNER_UID}")

        [row] = resp.json()
        assert row["grand_total"] == 1000.0
        assert row["pdf_available"] is True

    def test_admin_sees_unmasked_totals(self):
        db = self._db_with([_project_doc("p1", _quote_doc("draft"))])
        with patch("src.api.routes.quote_routes.get_async_firestore_client", return_value=db):
            resp = _make_client(role="admin", uid="admin-uid").get(f"/api/quote/user/{OWNER_UID}")

        [row] = resp.json()
        assert row["grand_total"] == 1000.0


class TestQuotePdfUrl:
    def _patches(self, quote_doc, blob_exists: bool = True):
        quote_ref = MagicMock()
        quote_ref.get = AsyncMock(return_value=quote_doc)

        blob = MagicMock()
        blob.exists.return_value = blob_exists
        blob.generate_signed_url.return_value = "https://fresh.example/q.pdf"
        bucket = MagicMock()
        bucket.blob.return_value = blob

        ownership = patch(
            "src.api.routes.quote_routes._verify_project_ownership", new=AsyncMock()
        )
        return quote_ref, bucket, blob, ownership

    def test_non_admin_gets_404_for_non_approved_quote(self):
        quote_ref, bucket, _, ownership = self._patches(_quote_doc("pending_review"))
        with (
            ownership,
            patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
        ):
            resp = _make_client().get("/api/quote/p1/pdf")
        assert resp.status_code == 404

    def test_approved_quote_uses_stored_blob_path(self):
        quote_ref, bucket, blob, ownership = self._patches(
            _quote_doc("approved", blob_path="projects/p1/quotes/quote_99.pdf")
        )
        with (
            ownership,
            patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
            patch("firebase_admin.storage.bucket", return_value=bucket),
        ):
            resp = _make_client().get("/api/quote/p1/pdf")

        assert resp.status_code == 200
        assert resp.json()["pdf_url"] == "https://fresh.example/q.pdf"
        bucket.blob.assert_called_once_with("projects/p1/quotes/quote_99.pdf")

    def test_a_delivered_quote_stays_downloadable_for_its_owner(self):
        """Sending moves approved -> sent; the client must still get the PDF it was emailed."""
        quote_ref, bucket, blob, ownership = self._patches(
            _quote_doc("sent", blob_path="projects/p1/quotes/PRV-2026-0001_r2.pdf")
        )
        with (
            ownership,
            patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
            patch("firebase_admin.storage.bucket", return_value=bucket),
        ):
            resp = _make_client().get("/api/quote/p1/pdf")
        assert resp.status_code == 200 and resp.json()["pdf_url"]
        bucket.blob.assert_called_once_with("projects/p1/quotes/PRV-2026-0001_r2.pdf")

    def test_a_draft_or_rejected_quote_has_no_pdf_for_its_owner(self):
        for state in ("draft", "pending_review", "in_review", "rejected"):
            quote_ref, bucket, _, ownership = self._patches(_quote_doc(state, blob_path="projects/p1/quotes/q.pdf"))
            with (
                ownership,
                patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
                patch("firebase_admin.storage.bucket", return_value=bucket),
            ):
                assert _make_client().get("/api/quote/p1/pdf").status_code == 404, state

    def test_missing_blob_returns_404(self):
        quote_ref, bucket, _, ownership = self._patches(
            _quote_doc("approved", blob_path="projects/p1/quotes/quote_99.pdf"),
            blob_exists=False,
        )
        with (
            ownership,
            patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
            patch("firebase_admin.storage.bucket", return_value=bucket),
        ):
            resp = _make_client().get("/api/quote/p1/pdf")
        assert resp.status_code == 404


def _full_quote_doc(status_: str):
    doc = MagicMock()
    doc.exists = True
    doc.id = "quote"
    doc.to_dict.return_value = {
        "project_id": "p1",
        "user_id": OWNER_UID,
        "status": status_,
        "items": [{
            "sku": "A1", "description": "Demolizione", "unit": "mq",
            "qty": 10, "unit_price": 25.0, "total": 250.0, "room_id": "bagno1",
        }],
        "rooms": [{"room_id": "bagno1", "room_label": "Bagno", "room_type": "bagno", "room_subtotal": 250.0}],
        "financials": {"subtotal": 250.0, "vat_rate": 0.22, "vat_amount": 55.0, "grand_total": 305.0},
    }
    return doc


class TestGetQuoteConfidentiality:
    """Security audit 2026-10-03, M2: GET must not leak draft prices."""

    def _get(self, status_: str, role: str | None = None):
        quote_ref = MagicMock()
        quote_ref.get = AsyncMock(return_value=_full_quote_doc(status_))
        with (
            patch("src.api.routes.quote_routes._verify_project_ownership", new=AsyncMock()),
            patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
        ):
            return _make_client(role=role).get("/api/quote/p1")

    def test_owner_sees_draft_without_prices(self):
        resp = self._get("pending_review")
        assert resp.status_code == 200
        body = resp.json()
        assert body["items"][0]["description"] == "Demolizione"
        assert body["items"][0]["unit_price"] == 0.0
        assert body["items"][0]["total"] == 0.0
        assert body["financials"]["grand_total"] == 0.0

    def test_owner_sees_the_line_totals_once_approved(self):
        body = self._get("approved").json()
        assert body["items"][0]["total"] == 250.0
        assert body["financials"]["grand_total"] == 305.0
        assert body["rooms"][0]["room_subtotal"] == 250.0

    def test_owner_sees_the_room_sections_of_a_draft_without_their_subtotals(self):
        body = self._get("pending_review").json()
        assert body["items"][0]["room_id"] == "bagno1"
        assert [(r["room_label"], r["room_subtotal"]) for r in body["rooms"]] == [("Bagno", 0.0)]

    def test_admin_sees_draft_prices(self):
        body = self._get("draft", role="admin").json()
        assert body["financials"]["grand_total"] == 305.0


class TestLegacyAdminWritesAreGone:
    """Security audit 2026-10-03 (M2) made quote edits admin-only. Phase 128 (Fase 7)
    moved every admin decision to /api/admin/quotes, which keeps revisions, the review
    lock, If-Match and the approve -> send separation; the old unversioned write paths
    were removed. Neither the owner nor an admin can use them any more."""

    def test_nobody_can_patch_a_quote_through_the_client_router(self):
        quote_ref = MagicMock()
        quote_ref.get = AsyncMock(return_value=_full_quote_doc("draft"))
        quote_ref.update = AsyncMock()
        with (
            patch("src.api.routes.quote_routes._verify_project_ownership", new=AsyncMock()),
            patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
        ):
            owner = _make_client().patch("/api/quote/p1", json={"admin_notes": "sconto 90%"})
            admin = _make_client(role="admin", uid="admin-uid").patch("/api/quote/p1", json={"admin_notes": "ok"})
        assert owner.status_code == admin.status_code == 405
        quote_ref.update.assert_not_called()

    def test_the_old_approve_route_is_gone(self):
        for client in (_make_client(), _make_client(role="admin", uid="admin-uid")):
            resp = client.post("/api/quote/p1/approve", json={"decision": "approve"})
            assert resp.status_code in (404, 405)

    def test_the_orphaned_start_route_is_gone(self):
        """It let the owner force `pending_review` on a quote in any state (sent, rejected, in review)."""
        for client in (_make_client(), _make_client(role="admin", uid="admin-uid")):
            assert client.post("/api/quote/p1/start").status_code in (404, 405)

    def test_no_quote_batch_route_is_left(self):
        """Phase 138 PR-4: a quote is sent on its own (POST /api/quote/{id}/submit)."""
        assert [p for p in main_app.openapi()["paths"] if "batch" in p] == []


class TestGetQuoteClientView:
    """GET /quote/{id}: the owner must not receive review metadata (security
    review of Phase 128 PR 1.1 — the schema now types these stored fields)."""

    def _get(self, data: dict, role: str | None = None):
        doc = MagicMock()
        doc.exists = True
        doc.id = "quote"
        doc.to_dict.return_value = data
        quote_ref = MagicMock()
        quote_ref.get = AsyncMock(return_value=doc)
        with (
            patch("src.api.routes.quote_routes._verify_project_ownership", new=AsyncMock()),
            patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
        ):
            return _make_client(role=role).get("/api/quote/p1")

    @staticmethod
    def _approved() -> dict:
        return {
            "project_id": "p1",
            "user_id": OWNER_UID,
            "status": "approved",
            "items": [],
            "financials": {"subtotal": 100.0, "vat_rate": 0.22, "vat_amount": 22.0, "grand_total": 122.0},
            "admin_notes": "Prezzi validi 30 giorni",
            "reviewed_by": "admin-username",
            "started_by": "uid-x",
            "admin_decision": "approve",
            "pdf_url": "https://storage.googleapis.com/b/projects/p1/quotes/q.pdf?X-Goog-Signature=s",
            "pdf_blob_path": "projects/p1/quotes/q.pdf",
            "quote_number": "PRV-2026-0001",
            "client_snapshot": {"uid": OWNER_UID, "email": "u@test.com"},
            "media": [{"media_id": "abc", "kind": "input_photo", "blob_path": "user-uploads/p1/a.jpg", "label": "Foto 1"}],
            "search_keys": ["prv-2026-0001"],
            "review": {"approved_by": "admin-uid", "approved_revision": 2},
            "pdf_revision": 2,
        }

    def test_owner_gets_no_review_metadata_or_storage_locations(self):
        resp = self._get(self._approved())
        assert resp.status_code == 200
        body = resp.json()
        for field in ("reviewed_by", "started_by", "admin_decision", "pdf_url", "pdf_blob_path"):
            assert body[field] is None, field
        assert body["client_snapshot"] is None
        assert body["media"] == [] and body["search_keys"] == []
        assert body["review"] is None and body["pdf_revision"] is None
        assert body["quote_number"] == "PRV-2026-0001"
        assert body["financials"]["grand_total"] == 122.0
        assert body["admin_notes"] == "Prezzi validi 30 giorni"  # approved: printed on the PDF

    def test_owner_does_not_see_admin_notes_of_a_draft(self):
        data = self._approved() | {"status": "pending_review", "admin_notes": "cliente difficile"}
        body = self._get(data).json()
        assert body["admin_notes"] is None
        assert body["financials"]["grand_total"] == 0.0

    def test_owner_never_sees_the_ai_notes_for_the_technician(self):
        # Works to quote by hand and AI warnings carry price-book codes and internal checks.
        request = {
            "summary": "Rifare il bagno",
            "manual_work": [{"work": "Vespaio aerato", "room_id": "bagno1", "origin": "client_request"}],
            "ai_warnings": [{"kind": "price_book_mismatch", "message": "MUR-004 non nel listino"}],
        }
        for status_ in ("pending_review", "approved"):
            body = self._get(self._approved() | {"status": status_, "request": request}).json()
            assert body["request"]["summary"] == "Rifare il bagno", status_
            assert body["request"]["manual_work"] == [] and body["request"]["ai_warnings"] == [], status_

        admin = self._get(self._approved() | {"request": request}, role="admin").json()
        assert admin["request"]["manual_work"][0]["work"] == "Vespaio aerato"
        assert admin["request"]["ai_warnings"][0]["kind"] == "price_book_mismatch"

    @pytest.mark.parametrize("kind", ["constraint_violated", "constraint_applied", "request_unplaced"])
    def test_the_client_never_sees_the_request_warnings(self, kind):
        warning = {"kind": kind, "message": "Il cliente chiede di tenere: porte", "skus": ["DEM-005"]}

        def quote() -> dict:
            return self._approved() | {"request": {"summary": "Rifare il bagno", "ai_warnings": [warning]}}

        body = self._get(quote()).json()
        assert body["request"]["summary"] == "Rifare il bagno"
        assert body["request"]["ai_warnings"] == []
        assert self._get(quote(), role="admin").json()["request"]["ai_warnings"][0]["kind"] == kind

    def test_owner_never_sees_the_reasoning_of_the_lines(self):
        # The reasoning names library formulas and coefficients (e.g. "mq * 2.2 * 1.05 con mq=6").
        item = {"sku": "BAG-RIV-001", "description": "Rivestimento", "unit": "mq", "qty": 13.86,
                "unit_price": 40.0, "total": 554.4, "manual_override": True, "ai_reasoning": "Bagno: rivestimento (mq * 2.2 * 1.05 con mq=6)"}
        for status_ in ("draft", "approved"):
            body = self._get(self._approved() | {"status": status_, "items": [item]}).json()
            assert body["items"][0]["description"] == "Rivestimento", status_
            assert body["items"][0]["ai_reasoning"] is None, status_
        admin = self._get(self._approved() | {"items": [item]}, role="admin").json()
        assert admin["items"][0]["ai_reasoning"].startswith("Bagno: rivestimento")

    def test_owner_never_sees_where_a_price_comes_from(self):
        # A line priced from the regional prezzario carries its source for the team only.
        item = {"sku": "PRZ A 3.01.15.f.", "description": "Vespaio aerato", "unit": "mq", "qty": 12,
                "unit_price": 25.62, "total": 307.44,
                "price_source": "Prezzario Regionale Lazio 2023 · art. A 3.01.15.f."}
        for status_ in ("draft", "approved"):
            body = self._get(self._approved() | {"status": status_, "items": [item]}).json()
            assert body["items"][0]["description"] == "Vespaio aerato", status_
            assert body["items"][0]["price_source"] is None, status_
        admin = self._get(self._approved() | {"items": [item]}, role="admin").json()
        assert admin["items"][0]["price_source"].startswith("Prezzario Regionale Lazio 2023")

    def test_admin_sees_everything(self):
        body = self._get(self._approved(), role="admin").json()
        assert body["reviewed_by"] == "admin-username"
        assert body["pdf_blob_path"] == "projects/p1/quotes/q.pdf"


_TILES = next(item for item in seed_items() if item["sku"] == "PAV-001")


def _priced_quote(status_: str, **extra: object) -> dict:
    return {
        "project_id": "p1",
        "user_id": OWNER_UID,
        "status": status_,
        "items": [{
            "sku": "PAV-001", "description": _TILES["description"], "unit": "mq",
            "qty": 7.35, "unit_price": 31.4, "total": 230.79, "room_id": "bagno1",
        }],
        "rooms": [{"room_id": "bagno1", "room_label": "Bagno", "room_type": "bagno", "room_subtotal": 230.79}],
        "financials": {"subtotal": 230.79, "vat_rate": 0.22, "vat_amount": 50.77, "grand_total": 281.56},
        **extra,
    }


def _read(data: dict, path: str = "/api/quote/p1", role: str | None = None):
    doc = MagicMock()
    doc.exists = True
    doc.id = "quote"
    doc.to_dict.return_value = data
    quote_ref = MagicMock()
    quote_ref.get = AsyncMock(return_value=doc)
    with (
        patch("src.api.routes.quote_routes._verify_project_ownership", new=AsyncMock()),
        patch("src.api.routes.quote_routes._quote_doc_ref", return_value=quote_ref),
        patch("src.api.routes.quote_routes.get_async_firestore_client", return_value=MagicMock()),
        patch("src.api.routes.quote_routes.sent_revisions", new=AsyncMock(return_value=[])),
    ):
        response = _make_client(role=role).get(path)
    assert response.status_code == 200
    return response


@pytest.mark.parametrize("view", ["draft", "sent", "history"])
def test_the_client_never_receives_unit_prices_or_codes(view):
    """T5: words and totals; quantities, units, unit prices and codes are SYD's."""
    if view == "history":
        response = _read(_priced_quote("draft", client_revision=True, sent_at="2026-10-05T09:00:00Z"),
                         "/api/quote/p1/history")
        body = response.json()["in_progress"]
    else:
        response = _read(_priced_quote("draft" if view == "draft" else "sent",
                                       pdf_blob_path="projects/p1/quotes/client/q_r1.pdf"))
        body = response.json()

    for secret in ("PAV-001", "31.4", "7.35"):
        assert secret not in response.text, secret
    [line] = body["items"]
    assert (line["sku"], line["unit"], line["qty"], line["unit_price"]) == ("", "", 0.0, 0.0)
    assert line["description"] == PHRASES["PAV-001"]
    assert line["total"] == (230.79 if view == "sent" else 0.0)
    assert body["not_included"] == ["Piastrelle e stucco per le fughe"]


def test_the_admin_still_reads_every_line():
    body = _read(_priced_quote("sent"), role="admin").json()
    [line] = body["items"]
    assert (line["sku"], line["unit"], line["qty"], line["unit_price"], line["total"]) == (
        "PAV-001", "mq", 7.35, 31.4, 230.79,
    )
    assert line["description"] == _TILES["description"]


def test_the_exclusions_are_not_shown_next_to_a_pdf_that_lacks_them():
    old = _read(_priced_quote("sent", pdf_blob_path="projects/p1/quotes/PRV-2026-0001_r2.pdf")).json()
    new = _read(_priced_quote("sent", pdf_blob_path="projects/p1/quotes/client/PRV-2026-0001_r2.pdf")).json()
    assert old["not_included"] == []
    assert new["not_included"] == ["Piastrelle e stucco per le fughe"]
    assert old["items"][0]["total"] == 230.79  # the lines take the new form either way
