"""Read-only views of the client's own data: the files of a project.

Nothing is written here. Links are signed on each read, only for media of the
same project (`project_storage.signed_url`). The log never names a link, a path
or a user.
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
from src.schemas.project_reads import ProjectFileRead, ProjectFilesResponse
from src.tools.project_storage import SIGNED_URL_TTL, signed_url
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)

MAX_FILES = 200
# Each signature is a call to IAM on Cloud Run.
_SIGN_CONCURRENCY = 8


async def require_readable_project(session_id: str, uid: str) -> None:
    """404 when the project is missing or someone else's: the answer does not tell which."""
    bind_session(session_id)
    data: dict[str, Any] = {}
    if is_safe_id(session_id):
        snap = await get_async_firestore_client().collection("projects").document(session_id).get()
        data = snap.to_dict() or {}
    if not is_owner(data, uid):
        raise ResourceNotFound("Progetto non trovato.")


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
