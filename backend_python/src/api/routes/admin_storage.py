from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from src.auth.admin import require_admin
from src.core.exceptions import ServiceError
from src.core.rate_limit import limiter
from src.schemas.internal import UserSession
from src.schemas.storage import SignedUrlRequest, SignedUrlResponse
from src.services.storage_service import StorageService, get_storage_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/storage", tags=["Admin Storage"])


@router.post("/signed-url", response_model=SignedUrlResponse)
@limiter.limit("60/hour")
async def generate_signed_url(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    payload: SignedUrlRequest,
    admin: UserSession = Depends(require_admin),  # pyright: ignore[reportUnusedParameter]
    storage_service: StorageService = Depends(get_storage_service),
) -> SignedUrlResponse:
    """
    Generate a direct-to-cloud PUT Signed URL for the Admin Panel.
    Enforces admin role (and MFA when ADMIN_REQUIRE_MFA is enabled).
    """
    try:
        response = await storage_service.generate_upload_url(payload)
        logger.info(
            "Generated admin signed URL",
            extra={"folder": payload.folder, "content_type": payload.content_type},
        )
        return response
    except Exception as exc:
        logger.error(
            "Failed to generate admin signed URL (%s)",
            type(exc).__name__,
            extra={"folder": payload.folder, "content_type": payload.content_type},
            exc_info=True,
        )
        raise ServiceError(
            message="Could not generate signed URL.",
            error_code="ADMIN_STORAGE_SIGN_FAILED",
        ) from exc
