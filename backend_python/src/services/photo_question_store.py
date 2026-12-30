"""
The photo questions of a project, `projects/{pid}/private_data/photo_questions` (1.1-bis):
the ones waiting for an answer and the keys already asked, so a question is asked once.

A document of its own: a field on the quote would break an instance not yet updated,
which reads it with `extra="forbid"`. The client never reads it (`private_data`).
Best-effort: the draft is saved before, so a failure here only means no question.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.cloud.firestore import async_transactional
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.core.exceptions import ChatFrozen
from src.db.projects.freeze import ensure_not_frozen
from src.services.photo_doubts import PhotoQuestion

logger = logging.getLogger(__name__)

PHOTO_QUESTIONS_DOC = "photo_questions"
_AT_ONCE = 2  # in one reply
# Firestore down, bad credentials, or a transaction that gave up (ValueError).
_FIRESTORE_ERRORS = (GoogleAPIError, GoogleAuthError, ValueError)


class OpenPhotoQuestion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    section_key: str
    key: str
    text: str


class StoredPhotoQuestions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    open: list[OpenPhotoQuestion] = Field(default_factory=list)  # waiting for an answer
    asked: list[str] = Field(default_factory=list)  # keys, never asked again
    asked_at: datetime | None = None


def _ref(db: Any, project_id: str) -> Any:
    return db.collection("projects").document(project_id).collection("private_data").document(PHOTO_QUESTIONS_DOC)


def _parsed(snap: Any) -> StoredPhotoQuestions:
    if not snap.exists:
        return StoredPhotoQuestions()
    try:
        return StoredPhotoQuestions.model_validate(snap.to_dict() or {})
    except ValidationError:
        logger.warning("[PhotoQuestions] Stored questions not valid: read as none.")
        return StoredPhotoQuestions()


async def _transact(db: Any, body: Any) -> Any:
    """Run `body(transaction)` in a Firestore transaction (retried on contention).
    Single seam for the in-memory fakes used by the unit tests."""

    @async_transactional
    async def _txn(transaction: Any) -> Any:
        return await body(transaction)

    return await _txn(db.transaction())


async def read_photo_questions(db: Any, project_id: str) -> StoredPhotoQuestions:
    """Empty when there are none, or they cannot be read."""
    try:
        return _parsed(await _ref(db, project_id).get())
    except _FIRESTORE_ERRORS as exc:
        logger.warning("[PhotoQuestions] Read failed.", extra={"error": type(exc).__name__})
        return StoredPhotoQuestions()


async def settle_photo_questions(
    db: Any, project_id: str, candidates: Sequence[PhotoQuestion], *, now: datetime
) -> list[PhotoQuestion]:
    """After a saved draft: close the open questions and open the candidates never asked, at
    most two. Returns the ones to ask; none when the write fails (none is better than twice)."""

    async def body(transaction: Any) -> list[PhotoQuestion]:
        await ensure_not_frozen(db, project_id, transaction=transaction)
        ref = _ref(db, project_id)
        stored = _parsed(await ref.get(transaction=transaction))
        new = [q for q in candidates if q.key not in stored.asked][:_AT_ONCE]
        if not new and not stored.open:
            return []
        transaction.set(ref, StoredPhotoQuestions(
            open=[OpenPhotoQuestion(section_key=q.section_key, key=q.key, text=q.text) for q in new],
            asked=[*stored.asked, *(q.key for q in new)],
            asked_at=now if new else stored.asked_at,
        ).model_dump())
        return new

    try:
        asked: list[PhotoQuestion] = await _transact(db, body)
    except (*_FIRESTORE_ERRORS, ChatFrozen) as exc:
        logger.warning("[PhotoQuestions] Not asked.", extra={"error": type(exc).__name__})
        return []
    if asked:
        logger.info(
            "[PhotoQuestions] Asked.",
            extra={"count": len(asked), "doubts": [f"{q.doubt.kind}:{q.doubt.reason}" for q in asked]},
        )
    return asked


async def close_photo_questions(
    db: Any, project_id: str, *, section_key: str | None = None, forget: bool = False
) -> None:
    """Close the open questions of a section (None: all). `forget`: the talk is cleared, so
    they may be asked again."""

    async def body(transaction: Any) -> None:
        await ensure_not_frozen(db, project_id, transaction=transaction)
        ref = _ref(db, project_id)
        stored = _parsed(await ref.get(transaction=transaction))
        still_open = [q for q in stored.open if section_key is not None and q.section_key != section_key]
        asked = stored.asked if not forget else [
            key for key in stored.asked if section_key is not None and not key.startswith(f"{section_key}:")
        ]
        if still_open != stored.open or asked != stored.asked:
            transaction.set(ref, stored.model_copy(update={"open": still_open, "asked": asked}).model_dump())

    try:
        await _transact(db, body)
    except (*_FIRESTORE_ERRORS, ChatFrozen) as exc:
        logger.warning("[PhotoQuestions] Not closed.", extra={"error": type(exc).__name__})
