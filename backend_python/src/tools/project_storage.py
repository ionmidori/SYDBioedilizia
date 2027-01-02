"""
Ownership check and file listing shared by the gallery and project-files tools.

Synchronous (Firebase Admin SDK): callers run it in a thread.
"""
from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

from firebase_admin import firestore, storage
from src.utils.download import session_media_path, session_storage_prefixes

logger = logging.getLogger(__name__)

# Projects store the owner as `userId` (conversation_repository.ensure_session);
# `user_id` / `uid` are legacy spellings, accepted only if they match too.
_OWNER_FIELDS = ("userId", "user_id", "uid")

# How long a link of `signed_url` works.
SIGNED_URL_TTL = timedelta(hours=1)


class ProjectAccessError(Exception):
    """The project does not exist or is not owned by the caller."""


class ProjectNotFoundError(ProjectAccessError):
    """The project document does not exist."""


def project_document(session_id: str) -> dict[str, Any]:
    """The `projects/{id}` document. Raises ProjectNotFoundError when it does not exist."""
    snap = firestore.client().collection("projects").document(session_id).get()
    if not snap.exists:
        raise ProjectNotFoundError("Project not found")
    return snap.to_dict() or {}


def project_owner(project: dict[str, Any]) -> str | None:
    """Owner uid of a project document (None when no owner field is set)."""
    return next((project[f] for f in _OWNER_FIELDS if project.get(f)), None)


def assert_project_owner(session_id: str, user_id: str) -> None:
    if not user_id:
        raise ProjectAccessError("User not authenticated")
    if project_owner(project_document(session_id)) != user_id:
        # No ids in the log: a session id is an access token (CodeQL py/clear-text-logging).
        logger.warning("[Tool] Project access denied (caller is not the owner)")
        raise ProjectAccessError("Access Denied")


def iter_project_blobs(session_id: str) -> Iterator:
    """Every file of the project, across all its storage prefixes."""
    bucket = storage.bucket()
    for prefix in session_storage_prefixes(session_id):
        for blob in bucket.list_blobs(prefix=prefix):
            if not blob.name.endswith("/"):
                yield blob


def signed_url(session_id: str, path: str) -> str | None:
    """Fresh 1-hour V4 URL of one of the project's objects (stored URLs expire).

    None for any other path: the path comes from a `files` document and the
    Admin SDK ignores storage.rules, so only the project's own media are ever
    signed (`session_media_path`). Quote PDFs (`projects/{id}/quotes/`) are not
    media: the client gets them only through quote_routes, once sent.
    """
    own = session_media_path(path, session_id)
    if own is None:
        return None
    return storage.bucket().blob(own).generate_signed_url(expiration=SIGNED_URL_TTL, version="v4")
