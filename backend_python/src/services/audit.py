"""
Immutable audit trail for sensitive business operations.

Writes append-only records to the `audit_logs` Firestore collection.
Fire-and-forget: audit failures are logged at ERROR but never propagate
to callers — the primary operation must never fail because of auditing.

No TTL on audit_logs — records are retained indefinitely for compliance.
"""
import asyncio
import logging
from enum import StrEnum
from typing import Any

from src.core.context import get_request_id, get_session_id, get_user_id
from src.db.firebase_client import get_async_firestore_client
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)

AUDIT_COLLECTION = "audit_logs"


class AuditAction(StrEnum):
    """Enumeration of auditable actions."""
    PROJECT_HARD_DELETE = "project.hard_delete"
    PROJECT_CLAIM = "project.claim"
    FILE_UPLOAD = "file.upload"
    FILE_DELETE = "file.delete"
    USER_ERASE = "user.erase"
    QUOTE_APPROVE = "quote.approve"
    QUOTE_REJECT = "quote.reject"
    QUOTE_CLAIM = "quote.claim"
    QUOTE_RELEASE = "quote.release"
    QUOTE_EDIT = "quote.edit"
    QUOTE_APPLY_PROPOSAL = "quote.apply_proposal"
    QUOTE_RESTORE_REVISION = "quote.restore_revision"
    QUOTE_REOPEN = "quote.reopen"
    QUOTE_PDF = "quote.pdf"
    QUOTE_SEND = "quote.send"
    QUOTE_SUBMIT = "quote.submit"
    USER_CHAT_ASSIGN = "user_chat.assign"
    USER_CHAT_NEW = "user_chat.new"
    USER_CHAT_OPEN = "user_chat.open"
    CHAT_CLEAR = "chat.clear"
    PRICE_BOOK_UPDATE = "price_book.update"
    COMPANY_INFO_UPDATE = "company_info.update"
    PORTFOLIO_CREATE = "portfolio.create"
    PORTFOLIO_UPDATE = "portfolio.update"
    PORTFOLIO_UPLOAD = "portfolio.upload"
    PORTFOLIO_DELETE = "portfolio.delete"
    TESTIMONIAL_MODERATE = "testimonial.moderate"
    GDPR_LIFECYCLE_RUN = "gdpr.lifecycle_run"
    RETENTION_CLEANUP = "admin.retention_cleanup"


class AuditResourceType(StrEnum):
    """Resource types for audit records."""
    PROJECT = "project"
    USER = "user"
    QUOTE = "quote"
    FILE = "file"
    SYSTEM = "system"
    CONFIG = "config"
    CONTENT = "content"


async def _write_audit_record(record: dict[str, Any]) -> None:
    """Write a single audit record to Firestore. Never raises."""
    try:
        db = get_async_firestore_client()
        await db.collection(AUDIT_COLLECTION).add(record)
        logger.debug(
            "Audit record written",
            extra={"action": record.get("action")},
        )
    except Exception as exc:
        logger.error(
            f"[Audit] Failed to write audit record: {exc}",
            exc_info=True,
            extra={"action": record.get("action")},
        )


def _build_record(
    action: AuditAction,
    resource_type: AuditResourceType,
    resource_id: str,
    status: str,
    user_id: str | None,
    metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    """The audit document, with the request context captured from ContextVars."""
    return {
        "timestamp": utc_now(),
        "request_id": get_request_id(),
        "session_id": get_session_id() or "",
        "user_id": user_id or get_user_id() or "system",
        "action": action.value,
        "resource_type": resource_type.value,
        "resource_id": resource_id,
        "status": status,
        "metadata": metadata or {},
    }


async def write_audit_event(
    action: AuditAction,
    resource_type: AuditResourceType,
    resource_id: str,
    status: str = "success",
    user_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Awaited variant of `emit_audit_event`, for code that exits right after
    (CLI scripts): the record is written before returning. Never raises."""
    await _write_audit_record(_build_record(action, resource_type, resource_id, status, user_id, metadata))


def emit_audit_event(
    action: AuditAction,
    resource_type: AuditResourceType,
    resource_id: str,
    status: str = "success",
    user_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """
    Fire-and-forget audit event emission.

    Captures current context (request_id, session_id, user_id) from ContextVars
    and schedules the Firestore write as a background task.

    This function is synchronous to callers — it returns immediately.
    """
    record = _build_record(action, resource_type, resource_id, status, user_id, metadata)

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_write_audit_record(record))
    except RuntimeError:
        # No running event loop (e.g., called from sync context in tests).
        logger.warning(
            "[Audit] No event loop — audit record logged but not persisted",
            extra={"action": action.value},
        )
