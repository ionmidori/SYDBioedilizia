"""Admin console content API (Phase 128, Fase 6.1b): portfolio, testimonials,
KPIs and the GDPR monitor."""
import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from src.api.routes import admin_dashboard, admin_portfolio, admin_testimonials, lifecycle_routes
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.core.exceptions import AppException
from src.core.rate_limit import limiter
from src.schemas.admin_content import portfolio_blob_path
from src.schemas.internal import UserSession
from src.services import admin_content, admin_kpis, lifecycle_lock
from src.services.account_lifecycle_service import LifecycleRunResult
from src.services.retention.models import RetentionReport
from tests.unit.firestore_fakes import FakeDb, FakeTransaction

BUCKET = "test-bucket.appspot.com"
NOW = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)  # a Wednesday
GOOD_IMAGE = f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2F1700_bagno.webp?alt=media"
LEGACY_IMAGE = f"https://storage.googleapis.com/{BUCKET}/portfolio/1700_cucina.jpg"
BACKSLASH = chr(92)
FB = "https://firebasestorage.googleapis.com"


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    for module in (admin_portfolio, admin_testimonials, admin_dashboard):
        monkeypatch.setattr(module, "get_async_firestore_client", lambda f=fake: f)
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", BUCKET)
    for module in (admin_portfolio, admin_testimonials, admin_dashboard):
        monkeypatch.setattr(module, "emit_audit_event", lambda *a, **k: None)

    async def transact(_db, body):
        return await body(FakeTransaction(fake))

    monkeypatch.setattr(lifecycle_lock, "_transact", transact)
    admin_dashboard.clear_kpi_cache()
    limiter.reset()  # the 3/hour GDPR limit is per process: each test starts fresh
    return fake


def _client(role: str | None = "admin") -> TestClient:
    app = FastAPI()
    for module in (admin_portfolio, admin_testimonials, admin_dashboard):
        app.include_router(module.router)

    @app.exception_handler(AppException)
    async def _handler(_request: Request, exc: AppException):
        return JSONResponse(status_code=exc.status_code, content={"error_code": exc.error_code, "detail": exc.detail})

    async def _session():
        return UserSession(
            uid="admin-a", email="a@syd.it", is_authenticated=True, claims={"role": role} if role else {}
        )

    app.dependency_overrides[verify_token] = _session
    return TestClient(app)


# ── Authorisation ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/api/admin/portfolio"),
        ("post", "/api/admin/portfolio"),
        ("patch", "/api/admin/portfolio/p1"),
        ("delete", "/api/admin/portfolio/p1"),
        ("get", "/api/admin/testimonials"),
        ("post", "/api/admin/testimonials/t1/moderate"),
        ("get", "/api/admin/kpis"),
        ("get", "/api/admin/gdpr/status"),
        ("post", "/api/admin/gdpr/lifecycle/run"),
    ],
)
def test_every_route_needs_the_admin_role(db, method, path):
    resp = getattr(_client(role=None), method)(path, **({"json": {}} if method in ("post", "patch") else {}))
    assert resp.status_code == 403 and resp.json()["error_code"] == "ADMIN_REQUIRED"


# ── Portfolio ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url, expected",
    [
        (GOOD_IMAGE, "portfolio/1700_bagno.webp"),
        (LEGACY_IMAGE, "portfolio/1700_cucina.jpg"),
        (f"http://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2Fx.webp", None),  # not https
        ("https://firebasestorage.googleapis.com/v0/b/other-bucket/o/portfolio%2Fx.webp", None),  # not our bucket
        (f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/renders%2Fx.webp", None),  # not the portfolio folder
        (f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2F..%2Frenders%2Fx.webp", None),
        (f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2Fsub%2Fx.webp", None),  # nested
        (f"https://evil.example.com/v0/b/{BUCKET}/o/portfolio%2Fx.webp", None),
        ("javascript:alert(1)", None),
        ("", None),
        # parser differentials: Python and a browser would read these differently
        (f"https://evil.example.com{BACKSLASH}@firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2Fx.webp", None),
        (f"{FB}{BACKSLASH}@evil.example.com/v0/b/{BUCKET}/o/portfolio%2Fx.webp", None),
        (f"https://user:pw@firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2Fx.webp", None),
        (f"https://firebasestorage.googleapis.com:444/v0/b/{BUCKET}/o/portfolio%2Fx.webp", None),
        (f"https://FIREBASESTORAGE.googleapis.com/v0/b/{BUCKET}/o/portfolio%2Fx.webp", None),
        (f"{GOOD_IMAGE.split('?')[0]}#@evil.example.com", None),
        (f"{GOOD_IMAGE}&x=1", None),
        (f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2Fx y.webp", None),
        (GOOD_IMAGE + chr(10), None),
        (f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%252F..%252Fx.webp", None),  # double encoding
        (f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2F%2e%2e%2Fx.webp", None),
        (f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2Fx{chr(233)}.webp", None),  # non-ASCII
        (f"https://storage.googleapis.com/{BUCKET}/portfolio/x.jpg?token=abc", None),
        (f"https://storage.googleapis.com/{BUCKET}/portfolio/", None),
        (f"https://storage.googleapis.com/{BUCKET}/portfolio/x.webp%0A", None),  # trailing line break
    ],
)
def test_only_images_in_our_portfolio_folder_are_accepted(url, expected):
    assert portfolio_blob_path(url, BUCKET) == expected


def _project(**overrides):
    body = {
        "title": "Bagno Trastevere",
        "category": "Bagno",
        "location": "Roma",
        "description": "Rifacimento completo",
        "stats": {"area": "6 mq", "duration": "3 settimane", "budget": "€12k"},
        "image_url": GOOD_IMAGE,
        "active": True,
    }
    body.update(overrides)
    return body


def test_create_assigns_the_next_order_and_lists_hidden_projects_too(db):
    client = _client()
    first = client.post("/api/admin/portfolio", json=_project())
    second = client.post("/api/admin/portfolio", json=_project(title="Cucina", active=False, image_url=LEGACY_IMAGE))
    assert first.status_code == second.status_code == 201
    assert (first.json()["order"], second.json()["order"]) == (1, 2)

    listing = client.get("/api/admin/portfolio").json()
    assert [p["title"] for p in listing["items"]] == ["Bagno Trastevere", "Cucina"]
    assert listing["visible"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"image_url": "https://evil.example.com/x.png"},
        {"image_url": f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/renders%2Fx.png"},
    ],
)
def test_a_foreign_image_url_is_refused(db, bad):
    resp = _client().post("/api/admin/portfolio", json=_project(**bad))
    assert resp.status_code == 422 and resp.json()["error_code"] == "INVALID_PORTFOLIO_IMAGE"
    assert not db.docs


@pytest.mark.parametrize("bad", [{"category": "Giardino"}, {"title": "  "}, {"surprise": 1}, {"image_url": ""}])
def test_invalid_project_fields_are_422(db, bad):
    assert _client().post("/api/admin/portfolio", json=_project(**bad)).status_code == 422


def test_patch_changes_only_what_was_sent(db):
    client = _client()
    pid = client.post("/api/admin/portfolio", json=_project()).json()["id"]
    resp = client.patch(f"/api/admin/portfolio/{pid}", json={"active": False})
    assert resp.status_code == 200
    body = resp.json()
    assert body["active"] is False and body["title"] == "Bagno Trastevere" and body["order"] == 1


def test_patch_needs_something_to_change_and_an_existing_project(db):
    client = _client()
    assert client.patch("/api/admin/portfolio/p1", json={}).status_code == 422
    assert client.patch("/api/admin/portfolio/missing", json={"active": True}).status_code == 404


def test_replacing_the_image_removes_the_old_file(db, monkeypatch):
    removed: list[str] = []
    monkeypatch.setattr(admin_content, "_delete_blob_sync", removed.append)
    client = _client()
    pid = client.post("/api/admin/portfolio", json=_project()).json()["id"]
    resp = client.patch(f"/api/admin/portfolio/{pid}", json={"image_url": LEGACY_IMAGE})
    assert resp.status_code == 200 and removed == ["portfolio/1700_bagno.webp"]
    # a foreign replacement is refused before anything is touched
    assert client.patch(f"/api/admin/portfolio/{pid}", json={"image_url": "https://evil.example.com/a.png"}).status_code == 422
    assert removed == ["portfolio/1700_bagno.webp"]


def test_delete_removes_the_project_and_its_image(db, monkeypatch):
    removed: list[str] = []
    monkeypatch.setattr(admin_content, "_delete_blob_sync", removed.append)
    client = _client()
    pid = client.post("/api/admin/portfolio", json=_project()).json()["id"]
    assert client.delete(f"/api/admin/portfolio/{pid}").status_code == 204
    assert client.get("/api/admin/portfolio").json()["items"] == []
    assert removed == ["portfolio/1700_bagno.webp"]
    assert client.delete(f"/api/admin/portfolio/{pid}").status_code == 404


def test_a_storage_failure_does_not_fail_the_delete(db, monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    monkeypatch.setattr(admin_content, "_delete_blob_sync", MagicMock(side_effect=ServiceUnavailable("down")))
    client = _client()
    pid = client.post("/api/admin/portfolio", json=_project()).json()["id"]
    assert client.delete(f"/api/admin/portfolio/{pid}").status_code == 204


def test_a_photo_that_could_not_be_deleted_is_named_in_the_log_without_its_link(db, monkeypatch, caplog):
    from google.api_core.exceptions import NotFound, ServiceUnavailable

    def _delete(error: Exception) -> list:
        caplog.clear()
        pid = _client().post("/api/admin/portfolio", json=_project()).json()["id"]
        monkeypatch.setattr(admin_content, "_delete_blob_sync", MagicMock(side_effect=error))
        assert _client().delete(f"/api/admin/portfolio/{pid}").status_code == 204
        return [r for r in caplog.records if r.name == admin_content.logger.name]

    [record] = _delete(ServiceUnavailable("DELETE https://storage.googleapis.com/b/o/portfolio%2F1700_bagno.webp"))
    assert record.levelname == "ERROR" and "still public" in record.getMessage()
    assert "portfolio/1700_bagno.webp" in record.getMessage()  # the project is gone: nothing else names it
    assert record.exc_info is None and "http" not in record.getMessage()
    assert not [r for r in _delete(NotFound("gone")) if r.levelname == "ERROR"]  # already gone: nothing to do


@pytest.mark.parametrize("field", ["title", "description", "stats", "image_url", "active", "category", "location"])
def test_a_patch_cannot_null_a_field(db, field):
    client = _client()
    pid = client.post("/api/admin/portfolio", json=_project()).json()["id"]
    resp = client.patch(f"/api/admin/portfolio/{pid}", json={field: None})
    assert resp.status_code == 422
    assert db.get_data("portfolio_projects", pid)["title"] == "Bagno Trastevere"


def test_one_malformed_document_does_not_blank_the_public_gallery():
    from pydantic import ValidationError
    from src.api.routes import content_routes

    good = content_routes._portfolio_from_doc("p1", {"title": "T", "category": "Bagno", "location": "Roma",
                                                   "stats": None, "description": None, "image_url": GOOD_IMAGE})
    assert (good.stats.area, good.description) == ("", "") and good.image is None  # bucket unset here
    with pytest.raises(ValidationError):
        content_routes._portfolio_from_doc("p2", {"title": ["not", "a", "string"]})


def _two_projects_sharing_an_image(client):
    shared = GOOD_IMAGE
    first = client.post("/api/admin/portfolio", json=_project(image_url=shared)).json()["id"]
    # the same object, spelled differently: lower-case %2f, no ?alt=media
    alias = f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2F1700_bagno.webp"
    second = client.post("/api/admin/portfolio", json=_project(title="Altro", image_url=alias)).json()["id"]
    return first, second


def test_an_image_still_used_by_another_project_is_not_deleted(db, monkeypatch):
    removed: list[str] = []
    monkeypatch.setattr(admin_content, "_delete_blob_sync", removed.append)
    client = _client()
    first, second = _two_projects_sharing_an_image(client)

    assert client.delete(f"/api/admin/portfolio/{first}").status_code == 204
    assert removed == []  # the other project still shows it
    assert client.delete(f"/api/admin/portfolio/{second}").status_code == 204
    assert removed == ["portfolio/1700_bagno.webp"]  # the last user removes the file


def test_replacing_a_shared_image_keeps_the_file_for_the_other_project(db, monkeypatch):
    removed: list[str] = []
    monkeypatch.setattr(admin_content, "_delete_blob_sync", removed.append)
    client = _client()
    first, _second = _two_projects_sharing_an_image(client)
    assert client.patch(f"/api/admin/portfolio/{first}", json={"image_url": LEGACY_IMAGE}).status_code == 200
    assert removed == []


def test_saving_the_same_image_again_deletes_nothing(db, monkeypatch):
    removed: list[str] = []
    monkeypatch.setattr(admin_content, "_delete_blob_sync", removed.append)
    client = _client()
    pid = client.post("/api/admin/portfolio", json=_project()).json()["id"]
    respelled = f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2F1700_bagno.webp"
    assert client.patch(f"/api/admin/portfolio/{pid}", json={"image_url": respelled}).status_code == 200
    assert removed == []


# ── Testimonials ──────────────────────────────────────────────────────────────


def _review(db, rid, status="pending", created=NOW, **extra):
    db.put("testimonials", rid, {"name": "Anna", "location": "Roma", "text": "Ottimo lavoro!", "rating": 5,
                                  "status": status, "createdAt": created, "userId": "secret-uid", **extra})


def test_testimonials_are_listed_by_status_newest_first_with_stats(db):
    _review(db, "t1", created=NOW - timedelta(days=2))
    _review(db, "t2", created=NOW)
    _review(db, "t3", status="approved")
    body = _client().get("/api/admin/testimonials").json()
    assert [t["id"] for t in body["items"]] == ["t2", "t1"]
    assert body["stats"] == {"pending": 2, "approved": 1, "rejected": 0}
    assert "userId" not in body["items"][0] and "secret-uid" not in str(body)
    approved = _client().get("/api/admin/testimonials?status=approved").json()
    assert [t["id"] for t in approved["items"]] == ["t3"]
    assert _client().get("/api/admin/testimonials?status=bogus").status_code == 422


def test_the_testimonial_cap_keeps_the_newest(db):
    for i in range(5):
        _review(db, f"t{i}", created=NOW - timedelta(days=5 - i))
    items = asyncio.run(admin_content.list_testimonials(db, "pending", limit=2))
    assert [t.id for t in items] == ["t4", "t3"]


def test_approve_publishes_and_reject_takes_it_down(db):
    _review(db, "t1")
    client = _client()
    resp = client.post("/api/admin/testimonials/t1/moderate", json={"decision": "approve", "notes": "ok"})
    assert resp.status_code == 200
    assert resp.json() == {"id": "t1", "status": "approved", "stats": {"pending": 0, "approved": 1, "rejected": 0}}
    stored = db.get_data("testimonials", "t1")
    assert stored["status"] == "approved" and stored["reviewed_by"] == "admin-a" and stored["admin_notes"] == "ok"

    resp = client.post("/api/admin/testimonials/t1/moderate", json={"decision": "reject"})
    assert resp.json()["status"] == "rejected"  # an approved review can be unpublished later


def test_moderating_needs_a_known_review_and_a_valid_decision(db):
    client = _client()
    assert client.post("/api/admin/testimonials/nope/moderate", json={"decision": "approve"}).status_code == 404
    _review(db, "t1")
    assert client.post("/api/admin/testimonials/t1/moderate", json={"decision": "maybe"}).status_code == 422


# ── KPIs ──────────────────────────────────────────────────────────────────────


def _quote(db, pid, status, total, updated, **extra):
    db.put("projects", pid, "private_data", "quote", {
        "doc_type": "quote", "status": status, "updated_at": updated, "quote_number": f"PRV-2026-{pid}",
        "client_snapshot": {"display_name": f"Cliente {pid}"}, "financials": {"grand_total": total}, **extra,
    })


def test_week_buckets_are_monday_anchored_and_cover_eight_weeks():
    assert admin_kpis.week_start(NOW).isoformat() == "2026-10-12"  # Monday
    times = [NOW, NOW - timedelta(days=1), NOW - timedelta(weeks=1), NOW - timedelta(weeks=20)]
    weeks = admin_kpis.weekly_buckets(times, NOW)
    assert len(weeks) == 8 and weeks[-1].week_start == "2026-10-12"
    assert [w.approvals for w in weeks][-2:] == [1, 2]  # last week: 1; this week: Wednesday and Tuesday
    assert sum(w.approvals for w in weeks) == 3  # the 20-week-old one is outside the window


def test_italian_daylight_saving_dates():
    assert admin_kpis.rome_offset(datetime(2026, 3, 29, 0, 59, tzinfo=UTC)) == timedelta(hours=1)
    assert admin_kpis.rome_offset(datetime(2026, 3, 29, 1, 0, tzinfo=UTC)) == timedelta(hours=2)
    assert admin_kpis.rome_offset(datetime(2026, 10, 25, 0, 59, tzinfo=UTC)) == timedelta(hours=2)
    assert admin_kpis.rome_offset(datetime(2026, 10, 25, 1, 0, tzinfo=UTC)) == timedelta(hours=1)


@pytest.mark.parametrize(
    "moment, week",
    [
        # summer (UTC+2): Sunday 22:30 UTC is already Monday 00:30 in Rome
        (datetime(2026, 10, 11, 22, 30, tzinfo=UTC), "2026-10-12"),
        (datetime(2026, 10, 11, 21, 30, tzinfo=UTC), "2026-10-05"),
        # winter (UTC+1): Sunday 23:30 UTC is Monday 00:30; 22:30 UTC is still Sunday 23:30
        (datetime(2026, 1, 11, 23, 30, tzinfo=UTC), "2026-01-12"),
        (datetime(2026, 1, 11, 22, 30, tzinfo=UTC), "2026-01-05"),
    ],
)
def test_weeks_follow_italian_local_time(moment, week):
    assert admin_kpis.week_start(moment).isoformat() == week


def test_the_query_window_starts_at_the_beginning_of_an_italian_week():
    start = admin_kpis.week_start_instant(admin_kpis.week_start(NOW) - timedelta(weeks=7))
    assert start == datetime(2026, 8, 23, 22, 0, tzinfo=UTC)  # Monday 24 Aug 00:00 CEST


async def test_kpis_count_sum_and_rank(db):
    _quote(db, "0001", "pending_review", 100.0, NOW)
    _quote(db, "0002", "in_review", 250.5, NOW)
    _quote(db, "0003", "draft", 999.0, NOW)  # drafts are not "pending"
    _quote(db, "0004", "approved", 300.0, NOW - timedelta(days=1), review={"approved_at": NOW - timedelta(days=1)})
    _quote(db, "0005", "sent", 500.0, NOW, review={"approved_at": NOW - timedelta(days=9)})
    _quote(db, "0006", "rejected", 10.0, NOW)
    _review(db, "t1")
    kpis = await admin_kpis.compute_kpis(db, NOW)
    assert kpis.by_status == {"draft": 1, "pending_review": 1, "in_review": 1, "approved": 1, "sent": 1, "rejected": 1}
    assert kpis.pending_value == 350.5 and kpis.pending_truncated is False
    assert kpis.testimonials.pending == 1
    # approved yesterday (this week) and 9 days ago (last week)
    assert [w.approvals for w in kpis.weekly_approvals][-2:] == [1, 1]
    assert [r.quote_number for r in kpis.recent_approvals] == ["PRV-2026-0004", "PRV-2026-0005"]
    assert kpis.recent_approvals[0].client_display_name == "Cliente 0004"


def test_the_kpi_endpoint_is_cached_for_a_short_while(db):
    client = _client()
    first = client.get("/api/admin/kpis").json()
    _quote(db, "0001", "pending_review", 100.0, NOW)
    assert client.get("/api/admin/kpis").json() == first  # served from the 30 s cache
    admin_dashboard.clear_kpi_cache()
    assert client.get("/api/admin/kpis").json()["by_status"]["pending_review"] == 1


async def test_kpis_range_sla_funnel_rooms_media_and_delivery_issues(db):
    # Open quote aged 50h -> SLA breached, with current-version followup & active lock (<30m)
    _quote(
        db,
        "sla1",
        "in_review",
        4200.0,
        NOW - timedelta(hours=2),
        version=2,
        submitted_at=NOW - timedelta(hours=50),
        client_followup={"version": 2, "requested_at": NOW - timedelta(hours=1), "count": 1},
        review={"locked_by": "admin-a", "locked_at": NOW - timedelta(minutes=10)},
        rooms=[{"room_type": "Bagno", "room_label": "Bagno principale"}, {"room_type": "Cucina"}],
        media=[{"kind": "input_photo"}, {"kind": "render"}],
    )
    # Open quote aged 12h -> within SLA, EXPIRED lock (45m ago) and stale-version followup
    _quote(
        db,
        "sla2",
        "pending_review",
        1800.0,
        NOW - timedelta(hours=12),
        version=3,
        submitted_at=NOW - timedelta(hours=12),
        client_followup={"version": 1, "requested_at": NOW - timedelta(days=2), "count": 1},
        review={"locked_by": "admin-stale", "locked_at": NOW - timedelta(minutes=45)},
        rooms=[{"room_type": "Bagno"}],
        media=[{"kind": "video"}, {"kind": "link"}],
    )
    # Soft-deleted quote must NEVER pollute delivery issues, room distribution, or media activity
    _quote(
        db,
        "del1",
        "deleted",
        5000.0,
        NOW - timedelta(hours=1),
        delivery_status="bounced",
        rooms=[{"room_type": "Cantina"}],
        media=[{"kind": "input_photo"}],
    )
    # Approved quote with 10h response time
    _quote(
        db,
        "app1",
        "approved",
        6000.0,
        NOW - timedelta(days=1),
        submitted_at=NOW - timedelta(days=1, hours=10),
        review={"approved_at": NOW - timedelta(days=1)},
        rooms=[{"room_type": "Soggiorno"}],
        media=[{"kind": "photo"}],
    )
    # Sent quote with 30h response time + bounced delivery issue
    _quote(
        db,
        "snt1",
        "sent",
        9000.0,
        NOW - timedelta(days=2),
        submitted_at=NOW - timedelta(days=2, hours=30),
        review={"approved_at": NOW - timedelta(days=2)},
        delivery_status="bounced",
    )
    # Draft & rejected inside 7d
    _quote(db, "drf1", "draft", 500.0, NOW - timedelta(days=1))
    _quote(db, "rej1", "rejected", 700.0, NOW - timedelta(days=3))
    # Old approved quote (45 days ago): excluded from 7d and 30d, included in 90d/all
    _quote(
        db,
        "old1",
        "approved",
        20000.0,
        NOW - timedelta(days=45),
        submitted_at=NOW - timedelta(days=46),
        review={"approved_at": NOW - timedelta(days=45)},
    )

    kpis_7d = await admin_kpis.compute_kpis(db, NOW, range_key="7d")
    assert kpis_7d.range == "7d"
    assert len(kpis_7d.series) == 7
    assert kpis_7d.approved_value == 15000
    assert kpis_7d.sla_breaches_48h == 1
    assert [q.project_id for q in kpis_7d.priority_queue] == ["sla1", "sla2"]
    assert kpis_7d.priority_queue[0].sla_breached is True
    assert kpis_7d.priority_queue[0].has_followup is True
    assert kpis_7d.priority_queue[0].locked_by == "admin-a"
    assert "Bagno" in kpis_7d.priority_queue[0].room_summary
    assert kpis_7d.priority_queue[1].sla_breached is False
    assert kpis_7d.priority_queue[1].locked_by is None
    assert kpis_7d.priority_queue[1].has_followup is False
    assert kpis_7d.median_response_hours == 20.0  # median(10, 30)
    assert kpis_7d.conversion_rate == 40.0  # 2 approved/sent out of 5 submitted
    assert kpis_7d.funnel.drafts == 1
    assert kpis_7d.funnel.submitted == 5
    assert kpis_7d.funnel.approved == 2
    assert kpis_7d.funnel.sent == 1
    assert kpis_7d.funnel.rejected == 1
    assert kpis_7d.delivery_issues_count == 1
    assert "Cantina" not in [r.room_type for r in kpis_7d.room_distribution]
    assert kpis_7d.room_distribution[0].room_type == "Bagno"
    assert kpis_7d.room_distribution[0].count == 2
    assert kpis_7d.media_activity.photos == 2
    assert kpis_7d.media_activity.renders == 1
    assert kpis_7d.media_activity.videos == 1
    assert kpis_7d.media_activity.links == 1

    kpis_90d = await admin_kpis.compute_kpis(db, NOW, range_key="90d")
    assert len(kpis_90d.series) == 13
    assert kpis_90d.approved_value == 35000


async def test_kpis_honest_nulls_on_empty_or_partial_timestamps(db):
    # Empty db
    empty = await admin_kpis.compute_kpis(db, NOW, range_key="30d")
    assert empty.median_response_hours is None
    assert empty.conversion_rate is None
    assert empty.priority_queue == []

    # Approved quote missing submitted_at -> median still None, no ZeroDivisionError
    _quote(db, "nostart", "approved", 1000.0, NOW, review={"approved_at": NOW})
    partial = await admin_kpis.compute_kpis(db, NOW, range_key="30d")
    assert partial.median_response_hours is None
    assert partial.conversion_rate == 100.0


def test_kpi_endpoint_caches_independently_per_range_and_validates_range(db):
    client = _client()
    assert client.get("/api/admin/kpis?range=1y").status_code == 422

    first_7d = client.get("/api/admin/kpis?range=7d").json()
    assert first_7d["range"] == "7d"
    assert len(first_7d["series"]) == 7

    _quote(db, "0099", "pending_review", 300.0, NOW)
    # 7d still served from cache, 30d computes fresh
    assert client.get("/api/admin/kpis?range=7d").json()["by_status"]["pending_review"] == 0
    fresh_30d = client.get("/api/admin/kpis?range=30d").json()
    assert fresh_30d["range"] == "30d"
    assert fresh_30d["by_status"]["pending_review"] == 1


def test_gdpr_status_reports_erasure_jobs_and_last_run_metadata(db, monkeypatch):
    db.put("erasure_jobs", "j1", {"status": "running", "uid": "secret-u1"})
    db.put("erasure_jobs", "j2", {"status": "failed", "uid": "secret-u2"})
    db.put("erasure_jobs", "j3", {"status": "completed", "uid": "secret-u3"})
    db.put("erasure_jobs", "j4", {"status": "completed", "uid": "secret-u4"})

    before = _client().get("/api/admin/gdpr/status").json()
    assert before["erasure_jobs"] == {"running": 1, "failed": 1, "completed": 2}
    assert before["last_run"] is None
    assert "secret-u" not in str(before)

    _lifecycle_service(monkeypatch, LifecycleRunResult(warned=3, disabled=1, anonymized=0, retention=_RETENTION))
    run_resp = _client().post("/api/admin/gdpr/lifecycle/run")
    assert run_resp.status_code == 200

    after = _client().get("/api/admin/gdpr/status").json()
    assert after["last_run"] is not None
    assert after["last_run"]["status"] == "ok"
    assert after["last_run"]["warned"] == 3
    assert after["last_run"]["disabled"] == 1
    assert after["last_run"]["retention"] == _RETENTION_SUMMARY

    # KPI gdpr_health reflects incomplete jobs (running + failed = 2) and last run status
    admin_dashboard.clear_kpi_cache()
    kpis = _client().get("/api/admin/kpis").json()
    assert kpis["gdpr_health"]["incomplete_erasure_jobs"] == 2
    assert kpis["gdpr_health"]["last_lifecycle_status"] == "ok"


# ── GDPR ──────────────────────────────────────────────────────────────────────


def test_gdpr_status_lists_the_phases_and_whether_the_scheduler_secret_exists(db, monkeypatch):
    monkeypatch.setattr(settings, "LIFECYCLE_SECRET", "x" * 40)
    body = _client().get("/api/admin/gdpr/status").json()
    assert [(p["phase"], p["months_inactive"]) for p in body["phases"]] == [(1, 12), (2, 13), (3, 24)]
    assert body["scheduler_secret_configured"] is True


def _lifecycle_service(monkeypatch, result):
    service = MagicMock()
    service.run_lifecycle_pass = AsyncMock(return_value=result)
    monkeypatch.setattr(admin_dashboard, "get_account_lifecycle_service", lambda: service)
    monkeypatch.setattr(lifecycle_routes, "get_account_lifecycle_service", lambda: service)
    return service


def test_the_admin_can_run_the_lifecycle_pass_without_the_shared_secret(db, monkeypatch):
    service = _lifecycle_service(monkeypatch, LifecycleRunResult(warned=2, disabled=1, anonymized=0, errors=[]))
    resp = _client().post("/api/admin/gdpr/lifecycle/run")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok", "warned": 2, "disabled": 1, "anonymized": 0, "errors": [], "retention": None,
    }
    assert service.run_lifecycle_pass.await_count == 1
    assert db.get_data("app_config", "gdpr_lifecycle_lock") is None  # the lease is released


_RETENTION = RetentionReport(
    orphans_applied=False, guest_sessions=4, expired_holds=0, orphans=36, orphans_kept=2,
    made_permanent=0, truncated=True, errors=["retention:orphan:RuntimeError"],
)
_RETENTION_SUMMARY = {
    "orphans_applied": False, "guest_sessions": 4, "expired_holds": 0, "orphans": 36,
    "orphans_kept": 2, "made_permanent": 0, "truncated": True,
}


def test_the_run_reports_what_retention_erased_or_would_erase(db, monkeypatch):
    _lifecycle_service(monkeypatch, LifecycleRunResult(retention=_RETENTION, errors=list(_RETENTION.errors)))

    body = _client().post("/api/admin/gdpr/lifecycle/run").json()

    assert body["retention"] == _RETENTION_SUMMARY
    assert body["errors"] == ["retention: 1 errori (dettagli nei log del server)"]


def test_the_scheduler_run_reports_retention_too(db, monkeypatch):
    _lifecycle_service(monkeypatch, LifecycleRunResult(retention=_RETENTION, errors=list(_RETENTION.errors)))
    monkeypatch.setattr(lifecycle_routes, "get_async_firestore_client", lambda: db)
    monkeypatch.setattr(lifecycle_routes.settings, "LIFECYCLE_SECRET", "s" * 40)
    app = FastAPI()
    app.include_router(lifecycle_routes.router)

    body = TestClient(app).post("/internal/lifecycle/run", headers={"X-Lifecycle-Secret": "s" * 40}).json()

    assert body["status"] == "partial_errors"
    assert body["retention"] == _RETENTION_SUMMARY
    last_run = db.get_data("app_config", "gdpr_lifecycle_last_run")
    assert last_run is not None and last_run["status"] == "partial_errors" and last_run["errors_count"] == 1


def test_raw_error_text_never_reaches_the_browser(db, monkeypatch):
    errors = ["warn:uid-123:SMTP refused mario@example.it", "warn:uid-456:timeout", "disable:uid-789:boom"]
    _lifecycle_service(monkeypatch, LifecycleRunResult(errors=errors))
    body = _client().post("/api/admin/gdpr/lifecycle/run").json()
    assert body["status"] == "partial_errors"
    assert body["errors"] == ["disable: 1 errori (dettagli nei log del server)", "warn: 2 errori (dettagli nei log del server)"]
    assert "uid-" not in str(body) and "example.it" not in str(body)


def test_two_runs_cannot_overlap(db, monkeypatch):
    inner: dict = {}

    async def second_run_while_first_is_running(*_a, **_k):
        # the scheduler's call arrives while the admin's run is in progress
        inner["admin"] = _client().post("/api/admin/gdpr/lifecycle/run")
        app = FastAPI()
        app.include_router(lifecycle_routes.router)
        monkeypatch.setattr(lifecycle_routes.settings, "LIFECYCLE_SECRET", "s" * 40)
        inner["scheduler"] = TestClient(app).post("/internal/lifecycle/run", headers={"X-Lifecycle-Secret": "s" * 40})
        return LifecycleRunResult(warned=1)

    service = _lifecycle_service(monkeypatch, LifecycleRunResult())
    service.run_lifecycle_pass = AsyncMock(side_effect=second_run_while_first_is_running)
    monkeypatch.setattr(lifecycle_routes, "get_async_firestore_client", lambda: db)

    # the "first" run is the admin's own
    first = _client().post("/api/admin/gdpr/lifecycle/run")
    assert first.status_code == 200 and first.json()["warned"] == 1
    assert inner["admin"].status_code == 409 and inner["admin"].json()["error_code"] == "LIFECYCLE_ALREADY_RUNNING"
    assert inner["scheduler"].status_code == 200 and inner["scheduler"].json()["status"] == "already_running"
    assert service.run_lifecycle_pass.await_count == 1  # nobody was emailed twice


async def test_an_expired_lease_does_not_block_the_next_run(db):
    db.put("app_config", "gdpr_lifecycle_lock", {"locked_until": datetime.now(UTC) - timedelta(minutes=1), "token": "old"})
    async with lifecycle_lock.lifecycle_lease(db):
        assert db.get_data("app_config", "gdpr_lifecycle_lock")["token"] != "old"
    assert db.get_data("app_config", "gdpr_lifecycle_lock") is None
