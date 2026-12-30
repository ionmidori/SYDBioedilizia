"""
Account Lifecycle Routes — internal endpoint for Cloud Scheduler.

POST /internal/lifecycle/run
  Triggered by the Cloud Scheduler job `syd-account-lifecycle`. Runs the GDPR
  pass (src/services/account_lifecycle_service.py):
    Phase 0          → erasures left halfway are finished
    Phase 1 (12 mo)  → warning email
    Phase 2 (13 mo)  → Firebase Auth disabled (after the notice period)
    Phase 3 (24 mo)  → personal data erased, Auth account deleted (after the notice period)
    Phase 4          → retention: expired guest sessions, projects binned > 30 days,
                       orphaned remains, expired legal holds (src/services/retention)

Security:
  - Protected by X-Lifecycle-Secret header (shared secret, stored in Cloud Scheduler job config)
  - NOT protected by Firebase App Check (called server-to-server, no browser token)
  - NOT in the public API surface (prefix: /internal)

Deployment:
  Cloud Scheduler → POST https://api.sydbioedilizia.com/internal/lifecycle/run
  Headers: { "X-Lifecycle-Secret": "<LIFECYCLE_SECRET env var>" }
  Schedule: set on the Cloud Scheduler job, at 03:00 Europe/Rome (low-traffic
  window). The guest retention is 30 days: a daily schedule erases expired
  sessions within a day, a weekly one within a week.
"""
from __future__ import annotations

import logging
import secrets

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel
from src.core.config import settings
from src.core.rate_limit import limiter, peer_client_key
from src.db.firebase_client import get_async_firestore_client
from src.schemas.admin_content import RetentionSummary
from src.services.account_lifecycle_service import get_account_lifecycle_service
from src.services.admin_kpis import record_lifecycle_run
from src.services.lifecycle_lock import LifecycleAlreadyRunningError, lifecycle_lease
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["Internal"])


class LifecycleRunResponse(BaseModel):
    status: str
    warned: int
    disabled: int
    anonymized: int
    errors: list[str]
    retention: RetentionSummary | None = None  # None: the retention phase did not run


@router.post(
    "/lifecycle/run",
    response_model=LifecycleRunResponse,
    summary="Run GDPR account lifecycle pass (Cloud Scheduler only)",
)
@limiter.limit("10/minute", key_func=peer_client_key)
async def run_lifecycle(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    x_lifecycle_secret: str | None = Header(None, alias="X-Lifecycle-Secret"),
) -> LifecycleRunResponse:
    """
    Runs the 3-phase GDPR inactivity lifecycle pipeline.

    Protected by X-Lifecycle-Secret header. Designed to be called by
    Cloud Scheduler once per day at low-traffic hours.

    Returns counts of users processed per phase and any error details.
    """
    # ── Auth: constant-time compare to prevent timing attacks ─────────────────
    expected = settings.LIFECYCLE_SECRET
    if not expected:
        # Secret not configured → refuse to run (prevents accidental open access)
        logger.error("[Lifecycle] LIFECYCLE_SECRET is not configured — aborting.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Lifecycle endpoint is not configured.",
        )

    if not x_lifecycle_secret or not secrets.compare_digest(
        x_lifecycle_secret.encode(), expected.encode()
    ):
        logger.warning("[Lifecycle] Unauthorized lifecycle run attempt (bad secret).")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Lifecycle-Secret header.",
        )

    # ── Run pipeline ──────────────────────────────────────────────────────────
    logger.info("[Lifecycle] Starting scheduled lifecycle pass.")
    service = get_account_lifecycle_service()
    db = get_async_firestore_client()
    try:
        async with lifecycle_lease(db):
            result = await service.run_lifecycle_pass()
    except LifecycleAlreadyRunningError:
        # Another run (e.g. an admin's) is in progress: not a failure for the scheduler.
        logger.info("[Lifecycle] Skipped: a pass is already running.")
        return LifecycleRunResponse(status="already_running", warned=0, disabled=0, anonymized=0, errors=[])

    await record_lifecycle_run(db, utc_now(), result)

    return LifecycleRunResponse(
        status="ok" if not result.errors else "partial_errors",
        warned=result.warned,
        disabled=result.disabled,
        anonymized=result.anonymized,
        errors=result.errors,
        retention=RetentionSummary.model_validate(result.retention) if result.retention else None,
    )
