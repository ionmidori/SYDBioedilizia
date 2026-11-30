"""Admin storage RBAC hardening and Golden Sync KPI/GDPR schema tests."""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from src.api.routes import admin_storage
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.core.exceptions import AppException
from src.core.rate_limit import limiter
from src.schemas.admin_content import (
    AdminKpis,
    GdprErasureCounts,
    GdprHealth,
    GdprLastRun,
    GdprPhase,
    GdprStatus,
    KpiSeriesPoint,
    MediaActivity,
    PriorityQueueItem,
    QuoteFunnel,
    RoomDistributionItem,
)
from src.schemas.admin_content import (
    TestimonialStats as ReviewStats,
)
from src.schemas.internal import UserSession
from src.schemas.storage import SignedUrlResponse
from src.services.storage_service import get_storage_service

PAYLOAD = {"filename": "secret_client_blueprint.jpg", "content_type": "image/jpeg", "folder": "portfolio"}


def _build_client(
    *,
    is_authenticated: bool = True,
    role: str | None = "admin",
    mfa: bool = True,
    uid: str = "admin-secret-uid-999",
    storage_service: MagicMock | None = None,
) -> TestClient:
    app = FastAPI()
    app.include_router(admin_storage.router)

    @app.exception_handler(AppException)
    async def _handler(_request: Request, exc: AppException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error_code": exc.error_code, "message": exc.message, "detail": exc.detail},
        )

    claims: dict[str, object] = {}
    if role:
        claims["role"] = role
    if mfa:
        claims["firebase"] = {"sign_in_second_factor": "phone"}

    async def _session() -> UserSession:
        return UserSession(
            uid=uid,
            email="admin@syd.it",
            is_authenticated=is_authenticated,
            claims=claims,
        )

    app.dependency_overrides[verify_token] = _session
    if storage_service is not None:
        app.dependency_overrides[get_storage_service] = lambda: storage_service
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_limiter():
    limiter.reset()


def test_signed_url_enforces_require_admin_and_mfa(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_REQUIRE_MFA", True)
    svc = MagicMock()
    svc.generate_upload_url = AsyncMock(
        return_value=SignedUrlResponse(
            upload_url="https://upload.example/put",
            public_url="https://cdn.example/portfolio/a.jpg",
            path="portfolio/a.jpg",
        )
    )

    # Admin token without MFA must receive 403 ADMIN_REQUIRED via require_admin
    no_mfa = _build_client(role="admin", mfa=False, storage_service=svc).post(
        "/api/v1/admin/storage/signed-url", json=PAYLOAD
    )
    assert no_mfa.status_code == 403
    assert no_mfa.json()["error_code"] == "ADMIN_REQUIRED"

    # Non-admin must receive 403 ADMIN_REQUIRED
    non_admin = _build_client(role=None, mfa=True, storage_service=svc).post(
        "/api/v1/admin/storage/signed-url", json=PAYLOAD
    )
    assert non_admin.status_code == 403
    assert non_admin.json()["error_code"] == "ADMIN_REQUIRED"

    # Admin with MFA succeeds
    ok = _build_client(role="admin", mfa=True, storage_service=svc).post(
        "/api/v1/admin/storage/signed-url", json=PAYLOAD
    )
    assert ok.status_code == 200
    assert ok.json()["path"] == "portfolio/a.jpg"


def test_signed_url_failure_raises_service_error_and_logs_zero_pii(caplog, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_REQUIRE_MFA", False)
    svc = MagicMock()
    svc.generate_upload_url = AsyncMock(side_effect=RuntimeError("bucket timeout"))

    with caplog.at_level(logging.INFO, logger=admin_storage.logger.name):
        resp = _build_client(storage_service=svc).post("/api/v1/admin/storage/signed-url", json=PAYLOAD)

    assert resp.status_code == 502
    assert resp.json()["error_code"] == "ADMIN_STORAGE_SIGN_FAILED"
    combined = " ".join(r.getMessage() for r in caplog.records)
    assert "admin-secret-uid-999" not in combined
    assert "secret_client_blueprint.jpg" not in combined


def test_signed_url_success_logs_zero_pii(caplog, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_REQUIRE_MFA", False)
    svc = MagicMock()
    svc.generate_upload_url = AsyncMock(
        return_value=SignedUrlResponse(
            upload_url="https://upload.example/put",
            public_url="https://cdn.example/portfolio/a.jpg",
            path="portfolio/a.jpg",
        )
    )

    with caplog.at_level(logging.INFO, logger=admin_storage.logger.name):
        resp = _build_client(storage_service=svc).post("/api/v1/admin/storage/signed-url", json=PAYLOAD)

    assert resp.status_code == 200
    combined = " ".join(r.getMessage() for r in caplog.records)
    assert "admin-secret-uid-999" not in combined
    assert "secret_client_blueprint.jpg" not in combined


def test_extended_admin_kpis_and_gdpr_status_defaults():
    now = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
    kpis = AdminKpis(
        by_status={"draft": 1},
        pending_value=Decimal("100.00"),
        weekly_approvals=[],
        recent_approvals=[],
        testimonials=ReviewStats(),
        generated_at=now,
    )
    assert kpis.range == "30d"
    assert kpis.approved_value == Decimal("0.00")
    assert kpis.median_response_hours is None
    assert kpis.conversion_rate is None
    assert kpis.sla_breaches_48h == 0
    assert kpis.period_truncated is False
    assert kpis.funnel == QuoteFunnel()
    assert kpis.series == []
    assert kpis.room_distribution == []
    assert kpis.media_activity == MediaActivity()
    assert kpis.priority_queue == []
    assert kpis.delivery_issues_count == 0
    assert kpis.gdpr_health == GdprHealth()

    full_kpis = AdminKpis(
        by_status={"pending_review": 2},
        pending_value=Decimal("5000.00"),
        weekly_approvals=[],
        recent_approvals=[],
        testimonials=ReviewStats(),
        generated_at=now,
        range="7d",
        approved_value=Decimal("12000.50"),
        median_response_hours=14.5,
        conversion_rate=66.7,
        sla_breaches_48h=1,
        series=[
            KpiSeriesPoint(
                bucket_start="2026-11-24",
                label="24 Nov",
                submitted_count=3,
                approved_count=2,
                approved_value=Decimal("12000.50"),
            )
        ],
        room_distribution=[RoomDistributionItem(room_type="Bagno", count=4)],
        priority_queue=[
            PriorityQueueItem(
                project_id="p1",
                quote_number="PRV-2026-0001",
                client_display_name="Mario Rossi",
                status="pending_review",
                grand_total=Decimal("5000.00"),
                age_hours=52.3,
                sla_breached=True,
                has_followup=True,
                locked_by=None,
                room_summary="Bagno, Cucina",
            )
        ],
    )
    assert full_kpis.range == "7d"
    assert full_kpis.priority_queue[0].sla_breached is True

    gdpr = GdprStatus(
        phases=[GdprPhase(phase=1, months_inactive=12, action="Avviso")],
        scheduler_secret_configured=True,
    )
    assert gdpr.erasure_jobs == GdprErasureCounts()
    assert gdpr.last_run is None

    gdpr_full = GdprStatus(
        phases=[GdprPhase(phase=1, months_inactive=12, action="Avviso")],
        scheduler_secret_configured=True,
        erasure_jobs=GdprErasureCounts(running=1, failed=2, completed=10),
        last_run=GdprLastRun(
            ran_at=now,
            status="ok",
            warned=1,
            disabled=0,
            anonymized=0,
            errors_count=0,
            retention=None,
        ),
    )
    assert gdpr_full.erasure_jobs.failed == 2
    assert gdpr_full.last_run is not None and gdpr_full.last_run.status == "ok"
