"""
Public Content API — Testimonials, Portfolio & Company info.

These endpoints replace direct Firestore reads from the frontend,
enforcing the 3-Tier architecture boundary.
"""
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, ValidationError
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.core.logger import get_logger
from src.core.rate_limit import limiter
from src.db.firebase_client import get_firestore_client
from src.schemas.admin_content import portfolio_blob_path
from src.schemas.company_info_api import PublicCompanyInfo
from src.schemas.internal import UserSession
from src.services.company_info_service import CompanyInfoService
from starlette.concurrency import run_in_threadpool

logger = get_logger(__name__)
router = APIRouter(prefix="/api/content", tags=["Content"])


# ── Testimonials ─────────────────────────────────────────────────────────────

class TestimonialOut(BaseModel):
    id: str
    name: str
    location: str = ""
    text: str
    rating: int = 5


class TestimonialSubmit(BaseModel):
    # Optional: the form requires both, but the API stays permissive so the existing
    # text+rating-only client (and its regression test) keeps working unchanged.
    name: str | None = Field(None, max_length=80)
    location: str | None = Field(None, max_length=80)
    text: str = Field(..., min_length=10, max_length=2000)
    rating: int = Field(..., ge=1, le=5)


@router.get("/testimonials", response_model=list[TestimonialOut])
@limiter.limit("60/minute")  # no App Check on this public GET (see AppCheckMiddleware)
async def get_approved_testimonials(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
):
    """Return all approved testimonials (public, no auth required)."""
    def _query():
        db = get_firestore_client()
        return list(
            db.collection("testimonials")
            .where("status", "==", "approved")
            .stream()
        )

    try:
        docs = await run_in_threadpool(_query)
        return [
            TestimonialOut(
                id=doc.id,
                name=((doc.to_dict() or {}).get("name") or "Cliente SYD"),
                location=((doc.to_dict() or {}).get("location") or ""),
                text=((doc.to_dict() or {}).get("text") or ""),
                rating=((doc.to_dict() or {}).get("rating") or 5),
            )
            for doc in docs
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[testimonials] Firestore query failed: {e}")
        return []


@router.post("/testimonials", status_code=201)
@limiter.limit("5/hour")
async def submit_testimonial(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    body: TestimonialSubmit,
    user_session: UserSession = Depends(verify_token),
):
    """Submit a testimonial for admin approval (requires auth)."""
    if user_session.is_anonymous:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Login required")

    from google.cloud.firestore import SERVER_TIMESTAMP

    def _write():
        db = get_firestore_client()
        db.collection("testimonials").add({
            "userId": user_session.uid,
            "name": (body.name or "").strip() or user_session.claims.get("name") or "Utente SYD",
            "location": (body.location or "").strip(),
            "text": body.text.strip(),
            "rating": body.rating,
            "createdAt": SERVER_TIMESTAMP,
            "status": "pending",
        })

    try:
        await run_in_threadpool(_write)
        return {"status": "ok", "message": "Recensione inviata. Sarà visibile dopo l'approvazione."}
    except Exception as e:
        logger.error(f"[testimonials] Submit failed: {e}")
        raise HTTPException(status_code=500, detail="Errore durante l'invio della recensione.") from e


# ── Portfolio ────────────────────────────────────────────────────────────────

class PortfolioStats(BaseModel):
    area: str = ""
    duration: str = ""
    budget: str = ""


class PortfolioOut(BaseModel):
    """Public gallery item. Golden Sync: `portfolioItemSchema` in web_client/lib/portfolio/types.ts."""

    id: str
    title: str
    category: str
    location: str
    # None when the document has no image yet — lets the client render an explicit
    # placeholder instead of handing an empty string to next/image.
    image: str | None
    description: str
    stats: PortfolioStats


def _public_image(url: object) -> str | None:
    """The portfolio image URL if it points at our portfolio/ folder, else None (placeholder)."""
    if isinstance(url, str) and portfolio_blob_path(url, settings.FIREBASE_STORAGE_BUCKET or ""):
        return url
    return None


def _portfolio_from_doc(doc_id: str, d: dict) -> PortfolioOut:
    raw_stats = d.get("stats")
    stats = raw_stats if isinstance(raw_stats, dict) else {}
    return PortfolioOut(
        id=doc_id,
        title=d.get("title") or "",
        category=d.get("category") or "",
        location=d.get("location") or "",
        # None when the document has no (valid) image: the client shows a placeholder.
        # Defence in depth: the admin API only stores images of our portfolio/ folder,
        # but this URL ends up in the visitors' browsers, so it is checked again.
        image=_public_image(d.get("image_url")),
        description=d.get("description") or "",
        stats=PortfolioStats(
            area=str(stats.get("area") or ""),
            duration=str(stats.get("duration") or ""),
            budget=str(stats.get("budget") or ""),
        ),
    )


@router.get("/portfolio", response_model=list[PortfolioOut])
@limiter.limit("60/minute")  # no App Check on this public GET (see AppCheckMiddleware)
async def get_portfolio_projects(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
):
    """Return all active portfolio projects (public, no auth required)."""
    def _query():
        db = get_firestore_client()
        return list(
            db.collection("portfolio_projects")
            .where("active", "==", True)
            .order_by("order")
            .stream()
        )

    try:
        docs = await run_in_threadpool(_query)
        results = []
        for doc in docs:
            try:
                results.append(_portfolio_from_doc(doc.id, doc.to_dict() or {}))
            except ValidationError:
                # One malformed document must not blank the whole gallery.
                logger.warning("[portfolio] Skipping a malformed portfolio document.")
        if not results:
            logger.info("[portfolio] Query succeeded but no active projects found")
        return results
    except Exception as e:  # noqa: BLE001
        # The exception type matters: FailedPrecondition means the composite index on
        # (active, order) is missing, which is indistinguishable from an empty
        # collection at the HTTP layer — both return [].
        logger.warning(f"[portfolio] Firestore query failed [{type(e).__name__}]: {e}")
        return []


# ── Company info (Phase 141) ─────────────────────────────────────────────────

@router.get("/company-info", response_model=PublicCompanyInfo)
@limiter.limit("60/minute")  # no App Check on this public GET (see AppCheckMiddleware)
async def get_company_info(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
) -> PublicCompanyInfo:
    """The company info the site shows: served from the cache, never a Firestore read per request."""
    await CompanyInfoService.ensure_fresh()
    return PublicCompanyInfo(
        version=CompanyInfoService.version(),
        updated_at=CompanyInfoService.updated_at(),
        info=CompanyInfoService.snapshot(),
    )
