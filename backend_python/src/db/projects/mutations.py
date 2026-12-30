"""
Write operations for Projects: the documents of a new chat, construction details.
"""
import logging
from datetime import datetime
from typing import Any

from src.core.exceptions import ChatFrozen
from src.db.firebase_client import get_async_firestore_client
from src.db.projects.constants import PROJECTS_COLLECTION
from src.db.projects.freeze import is_frozen
from src.models.project import ProjectDetails, ProjectStatus
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)


def project_projection(session_id: str, owner_id: str, title: str, now: datetime) -> dict[str, Any]:
    """Public projection `projects/{id}` of a project (same shape as the chat
    path in conversation_repository.ensure_session)."""
    return {
        "id": session_id,
        "name": title,
        "userId": owner_id,
        "createdAt": now,
        "updatedAt": now,
        "status": "active",
    }


def new_session_document(session_id: str, owner_id: str, title: str, now: datetime) -> dict[str, Any]:
    """`sessions/{id}` of a chat created by the backend outside a chat turn (the
    user's chat): written together with `project_projection`.

    S1 FIX: explicit null initialization for ALL fields.
    """
    return {
        "sessionId": session_id,
        "userId": owner_id,
        "title": title,
        "status": ProjectStatus.DRAFT.value,
        "thumbnailUrl": None,
        "originalImageUrl": None,
        "constructionDetails": None,
        "messageCount": 0,
        "is_deleted": False,
        "createdAt": now,
        "updatedAt": now,
    }


async def update_project_details(session_id: str, user_id: str, details: ProjectDetails) -> bool:
    """
    Update construction site details for a project.

    This stores comprehensive project information that serves as the
    Single Source of Truth for AI context generation.

    Args:
        session_id: Project ID.
        user_id: UID for ownership verification.
        details: Construction site details to store.

    Returns:
        True if updated, False if not found or unauthorized. ChatFrozen (409) in a frozen chat.
    """
    try:
        db = get_async_firestore_client()

        doc_ref = db.collection(PROJECTS_COLLECTION).document(session_id)
        doc = await doc_ref.get()

        if not doc.exists:
            logger.warning("[Projects] Cannot update details for non-existent project")
            return False

        # Ownership check
        if (doc.to_dict() or {}).get("userId") != user_id:
            logger.warning("[Projects] User not authorized to update details", extra={"actor_uid": user_id})
            return False
        if is_frozen(doc.to_dict()):
            raise ChatFrozen()

        # Convert Pydantic model to dict for Firestore
        details_dict = {
            "id": details.id,
            "footage_sqm": details.footage_sqm,
            "property_type": details.property_type,
            "address": {
                "street": details.address.street,
                "city": details.address.city,
                "zip": details.address.zip,
            },
            "budget_cap": details.budget_cap,
            "technical_notes": details.technical_notes,
            "renovation_constraints": details.renovation_constraints,
        }

        await doc_ref.update({
            "constructionDetails": details_dict,
            "updatedAt": utc_now(),
        })

        logger.info("[Projects] Updated construction details")
        return True

    except ChatFrozen:
        raise
    except Exception as e:
        logger.error(f"[Projects] Error updating project details: {str(e)}", exc_info=True)
        return False
