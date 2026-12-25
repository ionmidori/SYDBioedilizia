"""A frozen chat (`FROZEN_AT`): the client opened another one.

Every write made for the client, or by a reply still running, checks it: with the
transaction of the write where there is one, so a chat frozen meanwhile stays as it
was left. The team's writes (`/api/admin`) never do.
"""
from typing import Any

from src.core.exceptions import ChatFrozen
from src.db.projects.constants import FILES_PARENT_COLLECTION, FROZEN_AT


def is_frozen(data: dict[str, Any] | None) -> bool:
    """Of a `sessions/{id}` or `projects/{id}` document: both carry the mark."""
    return bool(data) and data.get(FROZEN_AT) is not None


async def ensure_not_frozen(db: Any, project_id: str, *, transaction: Any | None = None) -> None:
    """Raise `ChatFrozen` when the project's chat is frozen. With `transaction`, a read of
    it: call it before the transaction's writes. A missing project is not frozen."""
    snap = await db.collection(FILES_PARENT_COLLECTION).document(project_id).get(transaction=transaction)
    if snap.exists and is_frozen(snap.to_dict()):
        raise ChatFrozen()
