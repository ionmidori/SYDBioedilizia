"""Read-only views of the client's own data: the files of a project and the chat history.

Nothing is written here. Links are signed on each read, only for media of the
same project (`project_storage.signed_url`). The log never names a link, a path,
a text or a user.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError

from src.core.context import bind_session
from src.core.exceptions import ResourceNotFound
from src.db.firebase_client import get_async_firestore_client
from src.db.ownership import is_owner
from src.db.projects.constants import FILE_ROOM_FIELD
from src.db.storage_paths import is_safe_id
from src.repositories.conversation_repository import ConversationRepository, is_archived
from src.schemas.project_reads import (
    ChatHistoryMessage,
    ChatHistoryResponse,
    ChatMessageAttachments,
    ChatMessageMetadata,
    ProjectFileRead,
    ProjectFilesResponse,
)
from src.tools.project_storage import SIGNED_URL_TTL, signed_url
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)

MAX_FILES = 200
# Each signature is a call to IAM on Cloud Run.
_SIGN_CONCURRENCY = 8


# The rows the client's own listener reads (web_client/hooks/useChatHistory.ts).
_HISTORY_SCAN_MULTIPLIER = 4
_HISTORY_SCAN_FLOOR = 200


async def _stored(collection: str, session_id: str) -> dict[str, Any]:
    """The document, empty when it does not exist."""
    bind_session(session_id)
    if not is_safe_id(session_id):
        return {}
    snap = await get_async_firestore_client().collection(collection).document(session_id).get()
    return snap.to_dict() or {}


async def require_readable_project(session_id: str, uid: str) -> None:
    """404 when the project is missing or someone else's: the answer does not tell which."""
    if not is_owner(await _stored("projects", session_id), uid):
        raise ResourceNotFound("Progetto non trovato.")


async def require_readable_chat(session_id: str, uid: str) -> None:
    """Same 404 for the chat. Its owner is `userId` of `sessions/{id}` only, as in firestore.rules."""
    session = await _stored("sessions", session_id)
    if not is_owner({"userId": session.get("userId")}, uid):
        raise ResourceNotFound("Questa chat non esiste.")


async def _sign_all(session_id: str, refs: Iterable[str]) -> dict[str, str]:
    """Fresh link of each reference that is a media of this project. One that is not,
    or whose signature fails, is left out: the others keep theirs."""
    limit = asyncio.Semaphore(_SIGN_CONCURRENCY)
    failures: list[str] = []

    async def sign(ref: str) -> tuple[str, str | None]:
        async with limit:
            try:
                return ref, await asyncio.to_thread(signed_url, session_id, ref)
            # AttributeError: credentials without a signer (a developer's own login).
            except (GoogleAuthError, GoogleAPIError, AttributeError, ValueError) as e:
                failures.append(type(e).__name__)
                return ref, None

    signed = await asyncio.gather(*(sign(ref) for ref in set(refs)))
    if failures:
        # Types only: the message of an error can hold the link.
        logger.error("[Reads] Some links could not be signed",
                     extra={"failed": len(failures), "error_types": sorted(set(failures))})
    return {ref: url for ref, url in signed if url}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _media_ref(data: dict[str, Any]) -> str | None:
    """Where the file is: its stored path, or its URL on older documents."""
    metadata = data.get("metadata")
    path = metadata.get("storage_path") if isinstance(metadata, dict) else None
    return _text(path) or _text(data.get("url"))


async def read_project_files(session_id: str) -> ProjectFilesResponse:
    """The newest files of a project the caller may read (`require_readable_project`)."""
    query = (
        get_async_firestore_client().collection("projects").document(session_id).collection("files")
        .order_by("uploadedAt", direction="DESCENDING")
        .limit(MAX_FILES + 1)  # one more than listed: tells whether older files were left out
    )
    rows = [(doc.id, doc.to_dict() or {}) async for doc in query.stream()]
    listed = rows[:MAX_FILES]

    expires_at = utc_now() + SIGNED_URL_TTL  # before signing: never later than the real one
    links = await _sign_all(session_id, [ref for _, data in listed if (ref := _media_ref(data))])

    files = []
    for file_id, data in listed:
        url = links.get(_media_ref(data) or "")
        size, uploaded_at = data.get("size"), data.get("uploadedAt")
        files.append(ProjectFileRead(
            id=file_id,
            type=_text(data.get("type")) or "image",
            name=_text(data.get("name")) or "",
            url=url,
            url_expires_at=expires_at if url else None,
            size=size if isinstance(size, int) else None,
            uploaded_at=uploaded_at if isinstance(uploaded_at, datetime) else None,
            room_id=_text(data.get(FILE_ROOM_FIELD)),
        ))
    return ProjectFilesResponse(files=files, truncated=len(rows) > MAX_FILES)


def _attachments(stored: object) -> ChatMessageAttachments | None:
    """The stored media references: three lists or, on older rows, a list of `{url, type}`."""
    if isinstance(stored, list):
        items = [item for item in stored if isinstance(item, dict)]
        by_kind = {f"{kind}s": [item.get("url") for item in items if item.get("type") == kind]
                   for kind in ("image", "video", "document")}
    elif isinstance(stored, dict):
        by_kind = stored
    else:
        return None

    def refs(kind: str) -> list[str]:
        values = by_kind.get(kind)
        return [ref for value in values if (ref := _text(value))] if isinstance(values, list) else []

    return ChatMessageAttachments(images=refs("images"), videos=refs("videos"), documents=refs("documents"))


def _history_message(row: dict[str, Any]) -> ChatHistoryMessage:
    timestamp, tool_calls, metadata = row.get("timestamp"), row.get("tool_calls"), row.get("metadata")
    return ChatHistoryMessage(
        id=row["id"],
        role=_text(row.get("role")) or "user",
        content=_text(row.get("content")) or "",
        timestamp=timestamp if isinstance(timestamp, datetime) else None,
        tool_calls=[call for call in tool_calls if isinstance(call, dict)] if isinstance(tool_calls, list) else None,
        tool_call_id=_text(row.get("tool_call_id")),
        attachments=_attachments(row.get("attachments")),
        metadata=ChatMessageMetadata(room_id=_text(metadata.get("room_id")) if isinstance(metadata, dict) else None),
    )


async def read_chat_history(session_id: str, limit: int) -> ChatHistoryResponse:
    """The newest `limit` messages of a chat the caller may read (`require_readable_chat`),
    in the window the client's listener shows. Errors propagate: a failed read is not an
    empty chat."""
    scan = max(limit * _HISTORY_SCAN_MULTIPLIER, _HISTORY_SCAN_FLOOR)
    rows = await ConversationRepository().list_for_admin(session_id, scan)
    shown = [row for row in rows if not is_archived(row)][-limit:]
    messages = [_history_message(row) for row in shown]

    media = [message.attachments for message in messages if message.attachments]
    links = await _sign_all(session_id, [ref for a in media for ref in (*a.images, *a.videos, *a.documents)])
    for a in media:
        # A reference that was not signed stays as stored: it opens nothing new.
        a.images = [links.get(ref, ref) for ref in a.images]
        a.videos = [links.get(ref, ref) for ref in a.videos]
        a.documents = [links.get(ref, ref) for ref in a.documents]
    return ChatHistoryResponse(messages=messages)
