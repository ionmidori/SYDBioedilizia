from dotenv import load_dotenv

load_dotenv(".env")  # Load .env into os.environ before any other imports (required by google-adk, google-genai)

import asyncio
import math
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from google.api_core.exceptions import (
    Aborted,
    DeadlineExceeded,
    GoogleAPICallError,
    InternalServerError,
    RetryError,
    ServiceUnavailable,
)
from pydantic import BaseModel, Field, StringConstraints, ValidationError, field_validator, model_validator
from slowapi.errors import RateLimitExceeded
from src.auth.jwt_handler import verify_token
from src.core.chat_timing import start_turn
from src.core.client_ip import request_guest_network_key
from src.core.config import settings
from src.core.context import bind_session, set_request_id
from src.core.exceptions import AppException, SessionUnavailable
from src.core.logger import clip_start, get_logger, setup_logging
from src.core.media_policy import MAX_TURN_MEDIA
from src.core.models import validate_configured_models
from src.core.rate_limit import charge_extra, limiter
from src.core.schemas import APIErrorResponse
from src.core.version import APP_VERSION
from src.core.warmup import WarmupStep, run_warmup
from src.db.firebase_client import get_async_firestore_client, init_firebase
from src.middleware.edge_origin import sanitize_log_path
from src.repositories.room_repository import get_room_repository
from src.schemas.internal import UserSession
from src.schemas.room import ROOM_ID_PATTERN
from src.schemas.video_clip import VideoClip
from src.services.base_orchestrator import BaseOrchestrator
from src.services.card_event import CardEvent
from src.services.chat_attachments import chat_attachments
from src.services.company_info_service import CompanyInfoService
from src.services.model_armor.armor_events import log_armor_event
from src.services.model_armor.model_armor_client import get_model_armor_service
from src.services.orchestrator_factory import get_orchestrator, warm_up_orchestrator
from src.services.pricing_service import PricingService
from src.services.user_chat.service import require_user_chat
from src.tools.quota import (
    QUOTA_LIMITS_AUTHENTICATED,
    GuestNetworkQuotaExceeded,
    QuotaExceededError,
    reserve_quota,
)
from starlette.datastructures import State

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 🔥 LOGGING & APP SETUP
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
setup_logging()
logger = get_logger(__name__)


def _warm_model_armor() -> None:
    """Never holds the startup: a failure is logged as an event by the client."""
    service = get_model_armor_service()
    if service is not None:
        service.warm_up()
    elif settings.ENV == "production":
        log_armor_event("model_armor_off", phase="warm_up")


async def background_warmup(state: State) -> None:
    """Initialize everything the first chat turn would otherwise pay for.

    The ADK runner, Firebase Admin, the async Firestore client and the Model
    Armor client cost ~1s each when lazy (measured in production on the first
    turn of a cold instance). Each step has a time limit (src/core/warmup.py).
    """
    started = time.perf_counter()
    problems: list[str] = []

    async def validate_models() -> None:
        # A retired model ID surfaces here, at deploy, instead of in a user's chat.
        problems.extend(await validate_configured_models())

    report = await run_warmup(
        parallel=[
            WarmupStep("models", validate_models),
            WarmupStep("adk_orchestrator", warm_up_orchestrator),
            WarmupStep("firebase_admin", init_firebase),
            WarmupStep("model_armor", _warm_model_armor),
        ],
        sequential=[
            # The async Firestore client binds its gRPC channel to the running event
            # loop, so it is created on the loop (cheap constructor), not in a thread.
            WarmupStep("firestore_async", get_async_firestore_client, in_thread=False, requires="firebase_admin"),
            # Prices edited in the admin console: load them before the first quote.
            WarmupStep("price_book", PricingService.ensure_fresh, in_thread=False),
            # Company facts edited in the admin console (Phase 141): contacts, areas, FAQ...
            WarmupStep("company_info", CompanyInfoService.ensure_fresh, in_thread=False),
        ],
        step_timeout_s=settings.WARMUP_STEP_TIMEOUT_SECONDS,
    )
    state.warmup_report = report
    # Models not verified in time: MODEL_VALIDATION_STRICT keeps the revision out of service.
    state.model_problems = ["model validation timed out"] if report["models"] == "timed_out" else problems
    logger.info(
        "ADKOrchestrator warm-up complete.",
        extra={"duration_ms": round((time.perf_counter() - started) * 1000, 1), "warmup_report": report},
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Application lifespan: startup and shutdown logic."""
    import asyncio
    logger.info("SYD Brain API starting on port 8080...")

    # ── OpenTelemetry Tracing ──────────────────────────────────────────────────
    from src.core.tracing import init_tracing, shutdown_tracing
    init_tracing()

    # ── Non-blocking warm-up ──────────────────────────────────────────────────
    # /health and non-chat endpoints answer immediately; /health/startup returns
    # 503 until the warm-up is done, so a Cloud Run startup probe on it keeps
    # traffic away from an instance that is not ready (the first /chat/stream
    # would otherwise block on the factory lock).
    #
    # Task reference stored on app.state per python-production-coding skill
    # ("No fire-and-forget: never use create_task without storing the reference").
    warmup_task = asyncio.create_task(background_warmup(_app.state))
    _app.state.warmup_task = warmup_task

    yield
    # ── Graceful Shutdown ──────────────────────────────────────────────────────
    # Cloud Run sends SIGTERM and waits up to 40s (--timeout-graceful-shutdown).
    # uvicorn drains active SSE connections; we clean up owned gRPC resources here.
    logger.warning("SYD Brain API shutdown initiated — draining connections...")
    if not warmup_task.done():
        warmup_task.cancel()
        logger.info("Cancelled in-progress ADKOrchestrator warm-up.")
    shutdown_tracing()
    try:
        import src.db.firebase_client as _fb
        client = _fb._async_db_client
        if client is not None:
            # AsyncClient.close() is synchronous (returns None); `await`-ing it
            # raised TypeError that the except below swallowed, so the gRPC
            # channel was never actually closed on shutdown.
            client.close()
            logger.info("Async Firestore gRPC channel closed.")
    except Exception as _e:  # noqa: BLE001
        logger.warning(f"Non-fatal error during shutdown cleanup: {_e}")
    logger.info("SYD Brain API shutdown complete.")

app = FastAPI(title="SYD Brain", version=APP_VERSION, lifespan=lifespan)
app.state.limiter = limiter

# 🔒 CORS Middleware (Hardened)
from fastapi.middleware.cors import CORSMiddleware

# SECURITY (SYD-SEC-11): exact production origin only. The legacy
# "website-renovation.vercel.app" now belongs to a third party and the
# "*-git-main-ionmidori" hosts are not ours (our previews end in
# "-ionmidoris-projects.vercel.app" and call the backend through the
# same-origin /api/py rewrite, so they need no CORS entry).
_production_origins = [
    "https://sydbioedilizia.vercel.app",
]
_allowed_origins = (
    _production_origins + ["http://localhost:3000", "http://127.0.0.1:3000"]
    if settings.ENV == "development"
    else _production_origins
)

# Registered in the "Middleware stack" block below (it must wrap App Check and
# the error catcher, so their 403/500 carry Access-Control-Allow-Origin).

# 🆔 Request ID Middleware (Raw ASGI — no BaseHTTPMiddleware buffering)
# ⚠️  Uses raw ASGI protocol to avoid buffering StreamingResponse for /chat/stream
from starlette.types import ASGIApp as _ASGIApp
from starlette.types import Receive as _Receive
from starlette.types import Scope as _Scope
from starlette.types import Send as _Send


class RequestIDMiddleware:
    """
    Raw ASGI middleware that generates a unique Request ID for every HTTP request.
    Injects it into contextvars for structured logging and into response headers.
    """
    def __init__(self, app: _ASGIApp):
        self.app = app

    async def __call__(self, scope: _Scope, receive: _Receive, send: _Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid.uuid4())
        set_request_id(request_id)

        async def send_with_request_id(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_request_id)

# 📊 Metrics Middleware (Raw ASGI — no BaseHTTPMiddleware buffering)
from src.middleware.metrics import MetricsMiddleware


# 🛡️ Global Exception Handlers
@app.exception_handler(AppException)
async def app_exception_handler(request: Request, exc: AppException):
    """Handles known application errors."""
    logger.error(f"AppException: {exc.message} ({exc.error_code})")
    headers = {}
    # RFC 6585 / RFC 9110: Retry-After on 429 (quota) and 503 (quota store down)
    if exc.status_code in (429, 503) and exc.detail and exc.detail.get("reset_at"):
        try:
            reset_at = datetime.fromisoformat(exc.detail["reset_at"])
            delta = (reset_at - datetime.now(reset_at.tzinfo)).total_seconds()
            headers["Retry-After"] = str(max(1, int(delta)))
        except (ValueError, TypeError):
            headers["Retry-After"] = "60"
    return JSONResponse(
        status_code=exc.status_code,
        content=APIErrorResponse(
            error_code=exc.error_code,
            message=exc.message,
            detail=exc.detail
        ).model_dump(),
        headers=headers or None,
    )

@app.exception_handler(RateLimitExceeded)
async def rate_limit_exception_handler(
    request: Request,
    exc: RateLimitExceeded,  # pyright: ignore[reportUnusedParameter]
) -> JSONResponse:
    """Return slowapi 429s in our standard APIErrorResponse envelope with Retry-After."""
    retry_after = 60
    view_limit = getattr(request.state, "view_rate_limit", None)
    if isinstance(view_limit, tuple) and len(view_limit) == 2:
        try:
            window_stats = limiter.limiter.get_window_stats(view_limit[0], *view_limit[1])
            retry_after = max(1, math.ceil(float(window_stats[0]) - time.time()))
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            retry_after = 60
    route_obj = request.scope.get("route")
    safe_path = getattr(route_obj, "path", None) or sanitize_log_path(request.url.path)
    logger.warning(
        "rate_limit_exceeded",
        extra={"event": "rate_limit_exceeded", "path": safe_path, "retry_after": retry_after},
    )
    return JSONResponse(
        status_code=429,
        content=APIErrorResponse(
            error_code="RATE_LIMIT_EXCEEDED",
            message="Troppe richieste ravvicinate. Attendi qualche istante e riprova.",
        ).model_dump(),
        headers={"Retry-After": str(retry_after)},
    )


# A location can hold a key chosen by the client (a dict of the body): cut in the log and the response.
MAX_VALIDATION_LOC_LENGTH = 100


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handles Pydantic 422 validation errors, normalizing them to our APIErrorResponse format.

    PII Protection: Strip user-submitted input values from error details.
    Only expose field location (loc), error type, and message — never the raw input.
    """
    # Sanitize: remove 'input' and 'ctx' fields that may contain user PII
    sanitized_errors = [
        {
            "loc": [
                clip_start(part, MAX_VALIDATION_LOC_LENGTH) if isinstance(part, str) else part
                for part in e.get("loc", ())
            ],
            "type": e.get("type"),
            "msg": e.get("msg"),
        }
        for e in exc.errors()[:5]  # Cap at 5 errors to prevent payload inflation
    ]
    logger.warning(f"[Validation] Request validation failed: {sanitized_errors}")
    return JSONResponse(
        status_code=422,
        content=APIErrorResponse(
            error_code="VALIDATION_ERROR",
            message="Request validation failed.",
            detail={"errors": sanitized_errors},
        ).model_dump()
    )

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Last-resort 500 (Starlette's ServerErrorMiddleware, outside every layer).

    GlobalErrorCatcherMiddleware answers first for anything raised inside the
    stack, so this only runs if RequestID, SecurityHeaders or the catcher
    itself raise.
    """
    logger.error(f"🔥 Global Exception (route handler): {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content=APIErrorResponse(
            error_code="INTERNAL_SERVER_ERROR",
            message="An internal server error occurred."
        ).model_dump()
    )

# 🛡️ Security Headers Middleware (HSTS, CSP, XSS)
from src.middleware.security_headers import SecurityHeadersMiddleware

# 🔥 Global Error Catcher Middleware
# A true try/except around App Check, Idempotency and the app, catching
# exceptions that escape @app.exception_handler (i.e. from other middlewares).
# Its position in the stack is set in the "Middleware stack" block below.
#
# ⚠️  CRITICAL: Uses raw ASGI protocol, NOT BaseHTTPMiddleware.
# BaseHTTPMiddleware buffers streaming response bodies into memory before
# forwarding, which breaks StreamingResponse for /chat/stream.
# See: https://www.starlette.io/middleware/#limitations
from starlette.types import ASGIApp, Receive, Scope, Send


class GlobalErrorCatcherMiddleware:
    """
    Safety net for the application (raw ASGI).

    Catches any unhandled exception from the layers it wraps (App Check,
    Idempotency, Metrics, CORS, routes) and returns a standardized
    APIErrorResponse JSON. Only RequestID and SecurityHeaders sit outside it,
    so its 500 carries X-Request-ID and the security headers and its
    request_id can be correlated with logs. (Without it Starlette's
    ServerErrorMiddleware would still answer in JSON through
    global_exception_handler, but from outside those layers.)

    Uses raw ASGI __call__ instead of BaseHTTPMiddleware.dispatch() to avoid
    buffering StreamingResponse bodies (which would break /chat/stream SSE).
    """
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        except Exception as exc:
            logger.error(
                f"🚨 [GlobalErrorCatcher] Unhandled exception escaped middleware stack: "
                f"{type(exc).__name__}: {exc}",
                exc_info=True
            )
            # Build a minimal JSON error response via raw ASGI
            import json as _json
            error_body = _json.dumps(
                APIErrorResponse(
                    error_code="INTERNAL_SERVER_ERROR",
                    message="An unexpected internal error occurred. Our team has been alerted.",
                ).model_dump()
            ).encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": 500,
                "headers": [
                    [b"content-type", b"application/json"],
                    [b"content-length", str(len(error_body)).encode()],
                ],
            })
            await send({
                "type": "http.response.body",
                "body": error_body,
            })

# 🔁 Idempotency Middleware (non-streaming POST endpoints only)
# Replays cached responses for duplicate requests bearing the same Idempotency-Key,
# so duplicate replays skip all downstream processing including auth and rate limiting.
# 🔒 App Check Middleware (Raw ASGI — no BaseHTTPMiddleware buffering)
# ⚠️  Uses raw ASGI protocol to avoid buffering StreamingResponse for /chat/stream
from src.core.exceptions import AppCheckError
from src.middleware.app_check import charge_unattested, validate_app_check_token
from src.middleware.edge_origin import EdgeOriginMiddleware
from src.middleware.idempotency import IdempotencyMiddleware


class AppCheckMiddleware:
    """
    Raw ASGI middleware: Firebase App Check validation.

    Uses raw ASGI __call__ instead of @app.middleware("http") / BaseHTTPMiddleware
    to avoid buffering StreamingResponse bodies (which breaks /chat/stream).
    """
    # "/api/health" is the same liveness probe as "/health": the frontend warmup
    # reaches it through the /api/py/* rewrite and was answered 403 on every visit.
    # "/health/startup" is the Cloud Run startup probe: it carries no App Check
    # token, and a 403 there would keep every new revision from ever starting.
    _PUBLIC_PATHS = frozenset({
        "/health", "/health/startup", "/api/health", "/ready", "/favicon.ico",
        "/internal/lifecycle/run",
        # Email platform (Phase 128): Cloud Tasks OIDC / Brevo bearer token.
        "/internal/email/sweep", "/webhooks/email/brevo",
    })
    # Same, for paths with an id segment (own OIDC authentication).
    _PUBLIC_PREFIXES = ("/internal/email/dispatch/",)
    _DEV_PATHS = frozenset({"/docs", "/openapi.json"})
    # Public read-only homepage content. The landing page fetches it without an
    # App Check token (loading reCAPTCHA first would delay the hero gallery), so
    # it was answered 403 and the page always fell back to stock content. Only
    # GET: POST /api/content/testimonials still needs App Check + a user token.
    # The company info (Phase 141) is read server-side by the site: no token there either.
    _PUBLIC_GET_PATHS = frozenset(
        {"/api/content/testimonials", "/api/content/portfolio", "/api/content/company-info"}
    )

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Allow CORS preflight always
        if scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return

        # Public endpoints whitelist
        path = scope.get("path", "")
        allowed = self._PUBLIC_PATHS | (self._DEV_PATHS if settings.ENV == "development" else frozenset())
        if (
            path in allowed
            or path.startswith(self._PUBLIC_PREFIXES)
            or (scope.get("method") == "GET" and path in self._PUBLIC_GET_PATHS)
        ):
            await self.app(scope, receive, send)
            return

        try:
            request = Request(scope, receive)
            await validate_app_check_token(request)
        except (AppCheckError, AppException) as e:
            import json as _json
            error_body = _json.dumps(
                APIErrorResponse(
                    error_code=e.error_code,
                    message=e.message,
                    detail=e.detail,
                ).model_dump()
            ).encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": e.status_code,
                "headers": [
                    [b"content-type", b"application/json"],
                    [b"content-length", str(len(error_body)).encode()],
                ],
            })
            await send({
                "type": "http.response.body",
                "body": error_body,
            })
            return

        await self.app(scope, receive, send)

# ─── Middleware stack ─────────────────────────────────────────────────────────
# add_middleware() is LIFO: the LAST call becomes the OUTERMOST layer. All layers
# are registered here, innermost first, so the order is explicit.
# Request flow, outermost -> innermost:
#
#   RequestID -> SecurityHeaders -> CORS -> GlobalErrorCatcher -> EdgeOrigin
#   -> AppCheck -> Idempotency -> Metrics -> routes
#
# - RequestID outermost: every response — EdgeOrigin/App Check 403s and catcher 500s
#   included — carries X-Request-ID, and the error envelope's request_id
#   (read from the same ContextVar) matches it.
# - SecurityHeaders next: security headers on every response, errors included.
# - CORS outside the catcher, EdgeOrigin and App Check: their 403/500 carry
#   Access-Control-Allow-Origin, so a browser calling the backend directly can
#   read error_code/request_id instead of an opaque CORS error (#482). It
#   answers preflights itself, inside RequestID/SecurityHeaders.
# - GlobalErrorCatcher wraps EdgeOrigin, AppCheck and Idempotency, so a crash
#   there is answered by it from INSIDE RequestID/SecurityHeaders (X-Request-ID,
#   security headers, correlatable request_id). Anything that escapes the catcher
#   is still answered in JSON by Starlette's ServerErrorMiddleware (the
#   @app.exception_handler(Exception) above), but without those.
# - EdgeOrigin before AppCheck: direct *.run.app requests bypassing Vercel WAF
#   are rejected before Firebase App Check/Auth, Idempotency cache or Metrics.
# - AppCheck before Idempotency: a cached replay is never served to an
#   unverified client; App Check rejections are not counted by Metrics.
# Guarded by tests/unit/test_middleware_order.py and test_api_error_contract.py.
app.add_middleware(MetricsMiddleware)
app.add_middleware(IdempotencyMiddleware)
app.add_middleware(AppCheckMiddleware)
app.add_middleware(EdgeOriginMiddleware)
app.add_middleware(GlobalErrorCatcherMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Firebase-AppCheck", "X-AppCheck-Error", "X-Request-ID", "Idempotency-Key"],
)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestIDMiddleware)
# ─────────────────────────────────────────────────────────────────────────────

# Register Routers
from src.api.routes.upload import router as upload_router

app.include_router(upload_router)

# Register chat clear router
from src.api.routes.chat_clear import router as chat_clear_router

app.include_router(chat_clear_router)

# Register passkey router
from src.api.routes.passkey import router as passkey_router

app.include_router(passkey_router)

# Register projects router (Dashboard)
from src.api.routes.projects_router import router as projects_router

app.include_router(projects_router)

# Register guest claim router (guest chats follow the guest into its account)
from src.api.routes.guest_claim import router as guest_claim_router

app.include_router(guest_claim_router)

# Register the signed-in user's router (the user's chat, Phase 139)
from src.api.routes.me import router as me_router

app.include_router(me_router)

# Register metadata update router
from src.api.routes.update_metadata import router as metadata_router

# Under /api: the browser reaches it through the Next rewrite /api/py/* -> /api/* (#482).
app.include_router(metadata_router, prefix="/api")
# Register quote HITL router (skill: langgraph-hitl-patterns)
from src.api.routes.quote_routes import router as quote_router

app.include_router(quote_router)

# Register users router
from src.api.routes.users_router import router as users_router

app.include_router(users_router)

# Register public content routes (testimonials, portfolio — replaces direct Firestore reads)
from src.api.routes.content_routes import router as content_router

app.include_router(content_router)

# Register admin quote review API (Phase 128 — /api/admin, role=admin claim)
from src.api.routes.admin_quotes import router as admin_quotes_router

app.include_router(admin_quotes_router)

from src.api.routes.admin_price_book import router as admin_price_book_router

app.include_router(admin_price_book_router)

# Company info editable from the admin console (Phase 141 — "scheda società")
from src.api.routes.admin_company_info import router as admin_company_info_router

app.include_router(admin_company_info_router)

# Admin content: portfolio, testimonials, KPIs/GDPR (Phase 128 — Fase 6.1b)
from src.api.routes.admin_dashboard import router as admin_dashboard_router
from src.api.routes.admin_portfolio import router as admin_portfolio_router
from src.api.routes.admin_testimonials import router as admin_testimonials_router

app.include_router(admin_portfolio_router)
app.include_router(admin_testimonials_router)
app.include_router(admin_dashboard_router)

# Register email platform router (outbox sweep + provider webhooks)
from src.api.routes.email_routes import router as email_router

app.include_router(email_router)

# Register account lifecycle routes (GDPR inactivity pipeline — Cloud Scheduler only)
from src.api.routes.lifecycle_routes import router as lifecycle_router

app.include_router(lifecycle_router)

# Register voice dictation router (push-to-talk speech-to-text)
from src.api.routes.transcribe import router as transcribe_router

app.include_router(transcribe_router)


# A message id that can name a Firestore document: the ids of the AI SDK, of the backend
# and of a merged chat ("m_<chat>_<id>"). Firestore keeps `__name__` for itself.
_MESSAGE_ID = re.compile(r"(?!__.*__$)[A-Za-z0-9_-]{1,128}")


MAX_MESSAGE_CHARS = 8_000


def _content_exceeds_max_chars(value: object, limit: int) -> bool:
    """Return True if ``value`` exceeds ``limit`` characters without materializing ``str(value)``."""
    if isinstance(value, str):
        return len(value) > limit
    total = 0
    stack: list[object] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            total += len(item)
        elif isinstance(item, list):
            # Account for list brackets/separators (", ") as a lower bound on str() size.
            total += 2 + max(0, len(item) - 1) * 2
            stack.extend(reversed(item))
        elif isinstance(item, dict):
            total += 2 + max(0, len(item) - 1) * 2
            for k, v in item.items():
                total += 2  # ": "
                stack.append(k)
                stack.append(v)
        elif item is None or isinstance(item, (bool, int, float)):
            total += len(str(item))
        else:
            total += len(str(item))
        if total > limit:
            return True
    return False


class ChatMessage(BaseModel):
    # Client-supplied AI SDK message id. Persisted as the Firestore document id
    # for the user message so the streamed (optimistic) bubble and its stored row
    # share one identity — avoids the post-turn id swap that causes UI flicker.
    id: str | None = Field(None, max_length=128)
    role: str = Field(..., pattern=r'^(user|assistant|system|tool)$')
    content: str | list = Field(...)

    @field_validator('content')
    @classmethod
    def validate_content_size(cls, v):
        if isinstance(v, list) and len(v) > 20:
            raise ValueError('Message content exceeds maximum parts (20)')
        # Check size incrementally before calling str(v) so a huge multipart list
        # cannot spike memory prior to validation.
        if _content_exceeds_max_chars(v, MAX_MESSAGE_CHARS):
            raise ValueError(f'Message content exceeds maximum length ({MAX_MESSAGE_CHARS} chars)')
        if not isinstance(v, str) and len(str(v)) > MAX_MESSAGE_CHARS:
            raise ValueError(f'Message content exceeds maximum length ({MAX_MESSAGE_CHARS} chars)')
        return v


# Keys of mediaMetadata: the signed URLs of the turn's files (images and PDFs, plus videos).
# A signed URL is about 950 characters, 1300 with the longest chat id and extension.
MAX_MEDIA_METADATA_KEY_LENGTH = 2048
MAX_MEDIA_METADATA_ENTRIES = 2 * MAX_TURN_MEDIA


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(..., max_length=60)
    session_id: str = Field(..., alias="sessionId", min_length=1, max_length=128, pattern=r'^[a-zA-Z0-9_-]+$')
    # ✅ Support both images and videos
    media_urls: list[str] | None = Field(None, alias="mediaUrls", max_length=MAX_TURN_MEDIA)
    image_urls: list[str] | None = Field(None, alias="imageUrls", max_length=MAX_TURN_MEDIA)  # Backward compatibility
    media_types: list[str] | None = Field(None, alias="mediaTypes")  # Optional MIME type hints
    media_metadata: (
        dict[Annotated[str, StringConstraints(max_length=MAX_MEDIA_METADATA_KEY_LENGTH)], dict] | None
    ) = Field(None, alias="mediaMetadata")
    # 🎬 NEW: Native Video Support (File API URIs)
    # File API URIs from /upload endpoint
    video_file_uris: list[str] | None = Field(None, alias="videoFileUris", max_length=MAX_TURN_MEDIA)
    # Part of each video to watch; a video without one is watched from its start (MAX_VIDEO_SECONDS).
    video_clips: list[VideoClip] | None = Field(None, alias="videoClips", max_length=MAX_TURN_MEDIA)

    # 🏠 Room of the project this turn is about (Phase 138). Checked against the
    # project before use; an unknown room is dropped, never trusted.
    room_id: str | None = Field(None, alias="roomId", pattern=ROOM_ID_PATTERN)
    # A hidden turn the web client sends by itself (e.g. after the last confirmation on the
    # quote card): a signal, not a message of the client. Never saved to the chat; the agent
    # reads a fixed text (src/services/card_event.py), never the client's own.
    event: CardEvent | None = None
    # is_authenticated removed: auth state is derived exclusively from the verified JWT
    # via Depends(verify_token) → user_session.is_authenticated. Accepting it from the body
    # was redundant and opened a spoofing vector (client-controlled field bypassing JWT).

    model_config = {"populate_by_name": True, "arbitrary_types_allowed": True}
    user_session: UserSession | None = Field(None, exclude=True) # Injected by Depends(verify_token)

    @field_validator("messages")
    @classmethod
    def _check_saved_message_id(cls, v: list[ChatMessage]) -> list[ChatMessage]:
        """Only the last message is saved, under its id. The others are context: an old
        id in another format must not block the chat."""
        message_id = v[-1].id if v else None
        if message_id is not None and not _MESSAGE_ID.fullmatch(message_id):
            raise ValueError("Invalid message id")
        return v

    @field_validator("media_metadata", mode="before")
    @classmethod
    def _limit_media_metadata(cls, v: object) -> object:
        """Counted before the entries are validated: one error, not one for each entry."""
        if isinstance(v, dict) and len(v) > MAX_MEDIA_METADATA_ENTRIES:
            raise ValueError(f"mediaMetadata exceeds maximum entries ({MAX_MEDIA_METADATA_ENTRIES})")
        return v

    @model_validator(mode="before")
    @classmethod
    def _backfill_media_urls(cls, data: dict) -> dict:
        """Backward compatibility: promote imageUrls → mediaUrls when mediaUrls absent."""
        image_urls = data.get("imageUrls") or data.get("image_urls")
        if image_urls and not data.get("mediaUrls") and not data.get("media_urls"):
            data["mediaUrls"] = image_urls
        return data

@app.get("/health")
@app.get("/api/health")
def health_check():
    """Liveness probe — lightweight, no I/O. Cloud Run uses this to restart stuck containers."""
    return {"status": "ok", "service": "syd-brain"}


@app.get("/health/startup")
def startup_check(request: Request):
    """Startup probe for Cloud Run: 200 only once the background warm-up is done.

    Cloud Run routes no traffic to an instance until its startup probe passes,
    so users never wait on a half-initialized instance.
    """
    state = request.app.state
    warmup_task = getattr(state, "warmup_task", None)
    if warmup_task is None or not warmup_task.done():
        return JSONResponse(status_code=503, content={"status": "warming_up"})
    # An unexpected warm-up error is a bug (expected failures are absorbed by
    # src/core/warmup.py): keep the revision out of service; the stack is logged.
    if warmup_task.cancelled() or warmup_task.exception() is not None:
        return JSONResponse(status_code=503, content={"status": "warmup_failed"})
    # MODEL_VALIDATION_STRICT: a configured model the API does not serve keeps
    # the new revision out of service (the previous revision keeps serving).
    if settings.MODEL_VALIDATION_STRICT and getattr(state, "model_problems", None):
        return JSONResponse(
            status_code=503,
            # Public endpoint: details (model IDs, API errors) stay in the logs.
            content={"status": "model_unavailable"},
        )
    return {"status": "started"}


@app.get("/ready")
@app.get("/api/ready")
async def readiness_check():
    """
    Readiness probe for Cloud Run.
    Verifies Firestore connectivity with a 5-second timeout.
    Returns 200 OK when ready to serve traffic, 503 Service Unavailable otherwise.
    """
    import asyncio as _asyncio

    checks: dict[str, str] = {}

    def _ping_firestore():
        from src.db.firebase_client import get_firestore_client
        db = get_firestore_client()
        # Lightweight ping: fetch at most 1 doc from a sentinel collection
        list(db.collection("_health_probe").limit(1).stream())

    try:
        loop = _asyncio.get_event_loop()
        await _asyncio.wait_for(
            loop.run_in_executor(None, _ping_firestore),
            timeout=5.0,
        )
        checks["firestore"] = "ok"
    except TimeoutError:
        logger.warning("[/ready] Firestore ping timed out (>5s)")
        checks["firestore"] = "timeout"
    except Exception as _e:  # noqa: BLE001
        logger.warning(f"[/ready] Firestore check failed: {type(_e).__name__}")
        checks["firestore"] = "error"

    all_ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={"status": "ready" if all_ok else "not_ready", "checks": checks},
    )


async def chat_stream_generator(
    request: ChatRequest,
    user_session: UserSession,
    orchestrator: BaseOrchestrator,
):
    """
    Delegates streaming to the AgentOrchestrator.
    """
    # Pass user_session.uid as credentials for backward compatibility if needed,
    # but the orchestrator should ideally use request.user_session
    async for chunk in orchestrator.stream_chat(request, user_session):
        yield chunk



# Firestore errors worth one more try before a turn is refused (audit F-13).
# RetryError: the SDK already retried UNAVAILABLE/DEADLINE_EXCEEDED and gave up.
_TRANSIENT_SESSION_ERRORS = (ServiceUnavailable, DeadlineExceeded, InternalServerError, Aborted, RetryError)
_SESSION_RETRY_DELAY_SECONDS = 0.3


async def _ensure_chat_session(repo: Any, session_id: str, user_session: UserSession) -> None:
    """Open the chat session before the stream, fail closed.

    A session without its owner would let the turn run but lock the client out
    of its own chat (Firestore rules read `userId`), so a failure refuses the
    turn with `SessionUnavailable` (503). A transient Firestore error is tried
    once more first."""
    try:
        await repo.ensure_session(session_id, user_session.uid, is_guest=user_session.is_guest)
    except SessionUnavailable as exc:
        if not isinstance(exc.__cause__, _TRANSIENT_SESSION_ERRORS):
            raise
        logger.warning("ensure_session hit a transient Firestore error: retrying once")
        await asyncio.sleep(_SESSION_RETRY_DELAY_SECONDS)
        await repo.ensure_session(session_id, user_session.uid, is_guest=user_session.is_guest)


async def _is_project_room(project_id: str, room_id: str) -> bool:
    """True if the room belongs to the project; a failed lookup leaves the turn untagged."""
    try:
        return await get_room_repository().get_room(project_id, room_id) is not None
    except (GoogleAPICallError, ValidationError) as e:
        logger.error(f"Failed to check the room of the turn: {type(e).__name__}")
        return False


CHAT_TURN_QUOTA_TOOL = "chat_turn"
CARD_SIGNAL_QUOTA_TOOL = "card_signal"


async def _charge_chat_turn(user_session: UserSession, request: Request, *, signal: bool) -> None:
    """Count this turn against the account's daily chat turns (SYD-SEC-03:
    every turn runs the chat model, the per-minute rate limit alone let an
    account spend all day). Counted in the transaction that checks the limit,
    once the turn is accepted, and never given back. A hidden card signal
    (`signal`) counts against its own allowance: a client at the chat limit
    still gets the confirmation of the button just pressed. Raises like
    `reserve_quota` (429 with the renewal time, 503 when the quota store cannot
    answer); a guest at the chat limit is also told that an account writes more.
    A guest is also counted against what the guests of the same network share
    (SYD-SEC-06): a new anonymous uid does not bring a new day of messages."""
    tool = CARD_SIGNAL_QUOTA_TOOL if signal else CHAT_TURN_QUOTA_TOOL
    try:
        await reserve_quota(
            user_session.uid, tool, is_anonymous=user_session.is_guest, network=request_guest_network_key(request)
        )
    except GuestNetworkQuotaExceeded:
        raise  # its text already points to a free account
    except QuotaExceededError as exc:
        if user_session.is_guest and not signal:
            exc.message += (
                f" Con un account gratuito puoi scrivere fino a "
                f"{QUOTA_LIMITS_AUTHENTICATED[CHAT_TURN_QUOTA_TOOL]} messaggi al giorno."
            )
        raise


@app.post("/chat/stream")
@limiter.limit("30/minute")
async def chat_stream(
    request: Request,
    body: ChatRequest,
    background_tasks: BackgroundTasks,
    user_session: UserSession = Depends(verify_token),
    orchestrator: BaseOrchestrator = Depends(get_orchestrator)
):
    """
    Streaming chat endpoint - Secured by Internal JWT.
    Auth is enforced via Depends(verify_token).
    """
    body.user_session = user_session
    # Every log line of the request (this route, the stream, the tools) carries the same session_ref.
    bind_session(body.session_id)
    turn = start_turn(body.session_id, getattr(request.state, "t_arrival", None))
    turn.mark("handler")
    # 🛡️ Multimodal Rate Limiting Penalty (Token Bucket)
    # se la richiesta contiene immagini o video, consumiamo 4 token extra
    # per compensare l'alto costo computazionale di Gemini 2.5/3.0 Vision.
    has_media = bool(body.media_urls or body.video_file_uris)
    if has_media:
        # Il decorator ha già consumato 1 token. Consumiamone altri 4, sullo stesso
        # bucket dell'utente (security audit 2026-10-03, L9).
        try:
            charge_extra(request, f"{chat_stream.__module__}.{chat_stream.__name__}", cost=4)
        except RateLimitExceeded:
            logger.warning("Rate limit exceeded due to multimodal penalty.")
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Failed to apply multimodal rate limit penalty: {e}")
            # Non-blocking: we continue even if penalty fails to avoid crashing the whole stream

    # 🛡️ No device attestation (iPhone: reCAPTCHA failing), admitted by a strong
    # account: a third of the attested chat rate (src/middleware/app_check.py).
    charge_unattested(
        request, f"{chat_stream.__module__}.{chat_stream.__name__}",
        cost=settings.APP_CHECK_FALLBACK_CHAT_EXTRA_COST,
    )

    logger.info(
        "Chat stream request received. Starting StreamingResponse.",
        extra={"message_count": len(body.messages), "has_media": has_media},
    )

    # --- CHRONOLOGICAL ANCHOR: SAVE USER MESSAGE BEFORE GENERATOR ---
    # Session doc MUST exist with userId BEFORE streaming starts, otherwise
    # save_message (called by the orchestrator for assistant messages) creates
    # a session doc WITHOUT userId via set(merge=True), and Firestore security
    # rules permanently deny client reads (onSnapshot gets permission-denied).
    user_msg_text = ""
    user_msg_id = None
    if body.messages:
        last_content = body.messages[-1].content
        user_msg_text = last_content if isinstance(last_content, str) else str(last_content)
        # Reuse the client's AI SDK message id as the Firestore doc id (stable identity).
        user_msg_id = body.messages[-1].id

    from datetime import datetime, timedelta

    from src.repositories.conversation_repository import get_conversation_repository
    # Anchor timestamp: 100ms in the past guarantees user message sorts before assistant
    anchor_timestamp = datetime.now(UTC) - timedelta(milliseconds=100)

    # Extract attachments for persistence
    attachments = chat_attachments(body)

    # CRITICAL: ensure_session MUST run synchronously before streaming.
    # This sets userId on the session doc so Firestore security rules allow
    # client-side onSnapshot reads. Without this, the orchestrator's
    # save_message creates the doc first (without userId) and ensure_session
    # in the background task sees doc.exists=True and skips setting userId.
    repo = get_conversation_repository()
    # Only a room of this project tags the turn (the orchestrator reads body.room_id).
    # Looked up alongside the checks below: no extra round-trip before the first token.
    room_check = asyncio.create_task(_is_project_room(body.session_id, body.room_id)) if body.room_id else None
    # 🛡️ A registered user writes only in their chat (Phase 139): any other id —
    # a stale tab, an id the client picked — is a 409 the client recovers from by
    # asking /api/me/chat again. Checked before ensure_session, which would create
    # a session for an unknown id; a failed read fails the turn (fail closed).
    # 🛡️ PermissionDenied (session owned by another user) propagates as a 403
    # BEFORE the stream starts — the orchestrator must never load a foreign history.
    # ChatMerged (Phase 139: the chat now lives in the user's chat) as a 409.
    try:
        if not user_session.is_guest:
            await require_user_chat(get_async_firestore_client(), user_session.uid, body.session_id)
    except BaseException:
        if room_check is not None:
            room_check.cancel()
        raise
    # 🛡️ Fail closed (audit F-13): no session doc with its owner, no turn —
    # PermissionDenied 403, ChatMerged 409, SessionUnavailable 503.
    try:
        await _ensure_chat_session(repo, body.session_id, user_session)
    except BaseException:
        if room_check is not None:
            room_check.cancel()
        raise
    if room_check is not None and not await room_check:
        logger.warning("Unknown room for this project: turn not tagged")
        body.room_id = None
    turn.mark("session_ready")
    # 🛡️ Daily chat turns per account, after the checks above: a refused or
    # redirected turn (403/409) spends nothing.
    await _charge_chat_turn(user_session, request, signal=body.event is not None)

    # Resolved once the user message below is written (or failed): the room briefs,
    # scheduled when the reply is saved inside the stream, read the chat after it.
    user_message_saved: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    async def _persist_user_message():
        """Background: persist user message to Firestore without blocking the stream.

        After the stream, like before: the history the turn restores never holds
        this message twice."""
        try:
            await repo.save_message(
                session_id=body.session_id,
                role="user",
                content=user_msg_text or "",
                metadata={"user_id": user_session.uid, "source": "chat_stream_route"},
                attachments=attachments,
                timestamp=anchor_timestamp,
                # The chip's room, or the first room select_room picked in a turn sent
                # without one (the orchestrator sets it during the stream).
                room_id=body.room_id,
                message_id=user_msg_id,
                is_guest=user_session.is_guest,
            )
            logger.info("[Anchor] User message persisted")
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to pre-persist user message in route: {e}")
        finally:
            if not user_message_saved.done():
                user_message_saved.set_result(None)

    if body.event is None:
        background_tasks.add_task(_persist_user_message)
    else:
        # A signal is no message of the chat: nothing to save, so nothing for the briefs to wait for.
        user_message_saved.set_result(None)

    # Directly pass the async iterator to StreamingResponse.
    # The orchestrator emits the AI SDK v6 UI Message Stream protocol (SSE),
    # which @ai-sdk/react parses via x-vercel-ai-ui-message-stream: v1.
    return StreamingResponse(
        orchestrator.stream_chat(body, user_session, background_tasks, user_message_saved=user_message_saved),
        media_type="text/event-stream; charset=utf-8",
        headers={
            # No "Connection: close": the Next.js proxy keeps its connection to
            # Cloud Run alive across turns (no TLS handshake per message).
            "x-vercel-ai-ui-message-stream": "v1",
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-cache"
        },
        background=background_tasks
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
