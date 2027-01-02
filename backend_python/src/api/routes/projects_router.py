"""
Projects API Router for Dashboard.

Provides REST endpoints for the user's chat seen as a project (Phase 139: one chat
per user, chosen by the backend; it is not created, renamed or deleted here):
- Get project details, construction details, files
- The chat history of a project, read only
- Rooms of a project and the room of each file (Phase 138)
- The confirmation card: measures and works the client confirms (Phase 140 step 3)
- The sheet of one room: brief, section of the card, works without prices (card-recap PR C)
"""
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from src.auth.jwt_handler import verify_token
from src.core.context import bind_session
from src.core.exceptions import EndpointDeprecatedError, PermissionDenied
from src.core.rate_limit import limiter
from src.db import projects as projects_db
from src.db.firebase_client import get_async_firestore_client
from src.db.ownership import is_owner
from src.db.projects.freeze import ensure_not_frozen
from src.db.storage_paths import is_safe_id
from src.models.project import (
    ProjectDetailsUpdate,
    ProjectDocument,
)
from src.repositories.room_repository import get_room_repository
from src.schemas.confirmation import ConfirmationResult, ConfirmationState, ConfirmationUpdate
from src.schemas.internal import UserSession
from src.schemas.project_reads import ChatHistoryResponse, ProjectFilesResponse
from src.schemas.room import ROOM_ID_PATTERN, FileRoomUpdate, RoomCreate, RoomSchema, RoomUpdate
from src.schemas.room_sheet import RoomSheet
from src.services.audit import AuditAction, AuditResourceType, emit_audit_event
from src.services.confirmation_service import confirm_section, confirmation_state
from src.services.project_file_deletion import delete_project_file_and_blob
from src.services.project_reads import (
    read_chat_history,
    read_project_files,
    require_readable_chat,
    require_readable_project,
)
from src.services.room_sheet_service import room_sheet

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects", tags=["projects"])


async def _require_owned_project(session_id: str, user_id: str) -> Any:
    """Reference of a project owned by the user: 404 if missing, 403 if someone else's."""
    bind_session(session_id)
    project_ref = get_async_firestore_client().collection("projects").document(session_id)
    project_doc = await project_ref.get()
    if not project_doc.exists:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Progetto non trovato")

    project_data = project_doc.to_dict() or {}
    if not is_owner(project_data, user_id):
        # Never the project id: for a guest's project it is an access token.
        logger.warning("[API] Project access denied: not the owner.", extra={"user_id": user_id})
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Accesso negato")
    return project_ref


@router.get("/{session_id}", response_model=ProjectDocument)
@limiter.limit("60/minute")
async def get_project(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    user_session: UserSession = Depends(verify_token)
) -> ProjectDocument:
    """
    Get detailed project information.

    Args:
        session_id: Project ID.

    Returns:
        Full project document.

    Raises:
        404: Project not found or not owned by user.
        502: The project could not be read (PROJECT_READ_FAILED).
    """
    user_id = user_session.uid
    logger.info("[API] get_project request")

    project = await projects_db.get_project(session_id, user_id)

    if (not project):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="PROGETTO_NON_TROVATO_BACKEND"
        )

    return project


@router.patch("/{session_id}/details", response_model=dict)
@limiter.limit("20/minute")
async def update_project_details(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    details: ProjectDetailsUpdate,
    user_session: UserSession = Depends(verify_token)
) -> dict:
    """
    Update construction site details for a project.

    This endpoint stores comprehensive project information that serves as
    the Single Source of Truth for AI context generation.

    Args:
        session_id: Project ID.
        details: Construction site details (footage, property type, address, budget, etc.).

    Returns:
        Success status.

    Raises:
        404: Project not found or not owned by user.
        422: Validation error (handled by Pydantic).
    """
    user_id = user_session.uid
    logger.info("[API] update_project_details request")

    # Ensure the details ID matches the session_id
    if details.id != session_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Project details ID must match session ID"
        )

    success = await projects_db.update_project_details(session_id, user_id, details)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Progetto non trovato o non autorizzato"
        )

    logger.info("[API] Successfully updated construction details")
    return {"success": True, "message": "Dettagli del cantiere aggiornati con successo"}


@router.get("/{session_id}/files", response_model=ProjectFilesResponse)
@limiter.limit("30/minute")
async def list_project_files(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    user_session: UserSession = Depends(verify_token),
) -> ProjectFilesResponse:
    """The newest files of the project, each with a link signed now (404 if the project
    is missing or not the caller's)."""
    await require_readable_project(session_id, user_session.uid)
    return await read_project_files(session_id)


@router.get("/{session_id}/messages", response_model=ChatHistoryResponse)
@limiter.limit("30/minute")
async def list_chat_messages(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    user_session: UserSession = Depends(verify_token),
) -> ChatHistoryResponse:
    """The newest messages of the chat, oldest first (404 if the chat is missing or not
    the caller's)."""
    await require_readable_chat(session_id, user_session.uid)
    return await read_chat_history(session_id, limit)


@router.post("/{session_id}/files", response_model=dict)
@limiter.limit("10/minute")
async def add_project_file(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,  # pyright: ignore[reportUnusedParameter]
    user_session: UserSession = Depends(verify_token),  # pyright: ignore[reportUnusedParameter]
) -> dict:
    """Retired legacy endpoint (410 Gone). All uploads must go through /api/upload/*."""
    raise EndpointDeprecatedError()


@router.delete("/{session_id}/files/{file_id}", response_model=dict)
@limiter.limit("30/minute")
async def delete_project_file(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    file_id: str,
    user_session: UserSession = Depends(verify_token),
) -> dict:
    """
    Delete a single project file (verified GCS blob + Firestore document).
    Enforces ownership via JWT — delegates all auth to verify_token.
    """
    if not is_safe_id(session_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid project identifier")
    is_reserved_id = file_id.startswith("__") and file_id.endswith("__")
    if not file_id or file_id in (".", "..") or is_reserved_id or "/" in file_id or len(file_id) > 300:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid file identifier")

    user_id = user_session.uid
    project_ref = await _require_owned_project(session_id, user_id)
    db = get_async_firestore_client()
    await ensure_not_frozen(db, session_id)

    result = await delete_project_file_and_blob(
        db,
        project_ref,
        session_id=session_id,
        file_id=file_id,
    )
    logger.info("[API] Deleted project file", extra={"file_id": file_id, "blob_deleted": result.blob_deleted})
    emit_audit_event(
        AuditAction.FILE_DELETE,
        AuditResourceType.FILE,
        file_id,
        user_id=user_id,
        metadata={
            "project_id": session_id,
            "blob_deleted": result.blob_deleted,
            "already_gone": result.already_gone,
        },
    )
    return {"success": True}


# ── Rooms (Phase 138) ─────────────────────────────────────────────────────────


@router.get("/{session_id}/rooms", response_model=list[RoomSchema])
@limiter.limit("60/minute")
async def list_rooms(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    user_session: UserSession = Depends(verify_token),
) -> list[RoomSchema]:
    """Rooms of the project in creation order.

    A project without rooms (created before Phase 138) gets the "Generale"
    room on this first access, holding all its files.
    """
    await _require_owned_project(session_id, user_session.uid)
    repo = get_room_repository()
    rooms = await repo.list_rooms(session_id)
    return rooms or [await repo.ensure_default_room(session_id)]


@router.post("/{session_id}/rooms", response_model=RoomSchema, status_code=status.HTTP_201_CREATED)
@limiter.limit("20/minute")
async def create_room(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    data: RoomCreate,
    user_session: UserSession = Depends(verify_token),
) -> RoomSchema:
    """Add a room to the project (409 past the per-project limit)."""
    await _require_owned_project(session_id, user_session.uid)
    return await get_room_repository().create_room(session_id, data)


@router.patch("/{session_id}/rooms/{room_id}", response_model=RoomSchema)
@limiter.limit("30/minute")
async def update_room(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    data: RoomUpdate,
    room_id: str = Path(pattern=ROOM_ID_PATTERN),
    user_session: UserSession = Depends(verify_token),
) -> RoomSchema:
    """Rename a room and/or change its type (404 if it is not a room of the project)."""
    await _require_owned_project(session_id, user_session.uid)
    return await get_room_repository().update_room(session_id, room_id, data)


@router.patch("/{session_id}/files/{file_id}", response_model=dict)
@limiter.limit("30/minute")
async def assign_file_room(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    file_id: str,
    data: FileRoomUpdate,
    user_session: UserSession = Depends(verify_token),
) -> dict:
    """Move a project file to another room of the same project."""
    await _require_owned_project(session_id, user_session.uid)
    await get_room_repository().assign_file_to_room(session_id, file_id, data.room_id)
    return {"success": True}


# ── Confirmation card (Phase 140 step 3) ──────────────────────────────────────


async def _require_registered_owner(session_id: str, user_session: UserSession) -> None:
    """Registered owners only: a guest's project id is an access token, and a
    confirmation may write the quote draft."""
    if user_session.is_guest:
        raise PermissionDenied(message="Accedi per confermare misure e lavori.")
    await _require_owned_project(session_id, user_session.uid)


@router.get("/{session_id}/confirmations", response_model=ConfirmationState)
@limiter.limit("60/minute")
async def get_confirmations(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    user_session: UserSession = Depends(verify_token),
) -> ConfirmationState:
    """What the card shows: each section's measures and works, whether the quote
    can still change, the precision of its price range (never an amount)."""
    await _require_registered_owner(session_id, user_session)
    return await confirmation_state(session_id)


@router.put("/{session_id}/confirmations/{section_key}", response_model=ConfirmationResult)
@limiter.limit("30/minute")
async def put_confirmation(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    update: ConfirmationUpdate,
    section_key: str = Path(pattern=ROOM_ID_PATTERN),  # a room id, "generale" or "chat"
    user_session: UserSession = Depends(verify_token),
) -> ConfirmationResult:
    """Confirm one section; the draft is recomputed by code (no model call) once
    no section misses a measure. 404 unknown section, 409 quote with the team, chat frozen or
    windows changed since the card read them."""
    await _require_registered_owner(session_id, user_session)
    await ensure_not_frozen(get_async_firestore_client(), session_id)
    return await confirm_section(session_id, user_session.uid, section_key, update)


@router.get("/{session_id}/rooms/{room_id}/sheet", response_model=RoomSheet)
@limiter.limit("60/minute")
async def get_room_sheet(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    session_id: str,
    room_id: str = Path(pattern=ROOM_ID_PATTERN),
    user_session: UserSession = Depends(verify_token),
) -> RoomSheet:
    """The sheet of one room: its brief, its section of the card, its works without
    any price, the precision of the estimate. Never the spec nor the photo estimate.
    Registered owners only, like the card (404 if it is not a room of the project)."""
    await _require_registered_owner(session_id, user_session)
    return await room_sheet(session_id, room_id)
