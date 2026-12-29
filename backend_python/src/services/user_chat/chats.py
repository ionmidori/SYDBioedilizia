"""The user's chats: start a new one, open an earlier one, list them.

One chat = one quote, as in the Claude apps. The user works in one chat at a time, the
one `users/{uid}.chat_id` names. Leaving it for another freezes it (`FROZEN_AT`,
src/db/projects/freeze.py): nothing in it is copied, changed or deleted, the client and
SYD stop there and the team goes on with its quote. Opening it again brings it back as
it is now. A new chat takes only the address and the house data of
`sessions/{id}.constructionDetails` (`_HOUSE_FIELDS`) and the floor and lift of
`sessions/{id}.siteDetails`; an empty chat is used again, never piled up.

Both moves run in one transaction on the user document, like `resolve_user_chat`: the
marks and the pointer change together, and two requests at once make one move.
"""
import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import DELETE_FIELD
from google.cloud.firestore_v1.base_query import FieldFilter

from src.core.exceptions import ChatNotOpenable, ResourceNotFound
from src.db import transactions
from src.db.projects.constants import FILES_PARENT_COLLECTION, FROZEN_AT, PROJECTS_COLLECTION, USED_AT
from src.db.projects.freeze import is_frozen
from src.db.projects.mutations import new_session_document, project_projection
from src.db.session_retention import last_activity
from src.models.project import DEFAULT_CHAT_TITLE
from src.repositories.conversation_repository import ARCHIVED_FIELD
from src.schemas.room import DEFAULT_ROOM_ID
from src.schemas.site_details import SiteDetails
from src.schemas.user_chat import UserChatListItem
from src.services.audit import AuditAction, AuditResourceType, emit_audit_event
from src.services.client_quote_view import client_view_source
from src.services.quote_drafts import quote_doc_ref
from src.services.quote_state import QuoteStatus
from src.services.site_details import SITE_DETAILS, site_from_session
from src.services.user_chat.service import (
    CHAT_ASSIGNED_AT,
    CHAT_ID,
    ChatState,
    UserChat,
    chat_state,
    pointed_chat_id,
    read_session,
    resolve_user_chat,
    session_ref,
    user_ref,
)
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)

_DETAILS = "constructionDetails"
# Of the house; budget, technical notes and constraints are of the works in the chat left.
_HOUSE_FIELDS = ("address", "footage_sqm", "property_type")
_JOB_FIELDS = ("budget_cap", "technical_notes", "renovation_constraints")
# The newest chats shown, and how much of a chat its title is read from.
MAX_LISTED_CHATS = 50
_TITLE_LENGTH = 60
_TITLE_ROOMS = 3
_TITLE_MESSAGES = 200  # read up to the first one not cleared
EMPTY_CHAT_TITLE = "Nuova chat"

_Doc = tuple[str, dict[str, Any]]
_OpenChat = tuple[str, dict[str, Any], dict[str, Any] | None]  # id, session, project


def _project_ref(db: Any, chat_id: str) -> Any:
    return db.collection(FILES_PARENT_COLLECTION).document(chat_id)


async def _read(ref: Any, transaction: Any) -> dict[str, Any] | None:
    snap = await ref.get(transaction=transaction)
    return (snap.to_dict() or {}) if snap.exists else None


async def _user_sessions(db: Any, uid: str, transaction: Any) -> list[_Doc]:
    query = db.collection(PROJECTS_COLLECTION).where(filter=FieldFilter("userId", "==", uid))
    return [(snap.id, snap.to_dict() or {}) async for snap in query.stream(transaction=transaction)]


async def _is_empty(db: Any, chat_id: str, session: dict[str, Any], transaction: Any) -> bool:
    """Nothing in it yet: no turn, message, file, quote (a deleted one counts), room or
    house form filled in there (it has a budget; the house of the chat before has none).
    "Generale" is no content: listing the rooms of a new chat creates it."""
    if session.get(USED_AT) or session.get("messageCount"):
        return False
    details = session.get(_DETAILS)
    if isinstance(details, dict) and any(details.get(key) for key in _JOB_FIELDS):
        return False
    project = _project_ref(db, chat_id)
    for contents in (session_ref(db, chat_id).collection("messages"), project.collection("files")):
        async for _ in contents.limit(1).stream(transaction=transaction):
            return False
    async for room in project.collection("rooms").limit(2).stream(transaction=transaction):
        if room.id != DEFAULT_ROOM_ID:
            return False
    return not (await quote_doc_ref(db, chat_id).get(transaction=transaction)).exists


async def _open_chats(
    db: Any, uid: str, sessions: list[_Doc], pointer: str | None, transaction: Any
) -> list[_OpenChat]:
    """The user's chats not frozen yet, to freeze when they go to another one: the
    pointed one (also with a legacy owner field, which the query does not find) and any
    left from before there was one chat at a time."""
    found = dict(sessions)
    if pointer is not None and pointer not in found and (data := await read_session(db, pointer, transaction)):
        found[pointer] = data
    return [
        (chat_id, data, await _read(_project_ref(db, chat_id), transaction))
        for chat_id, data in found.items() if chat_state(data, uid) is ChatState.VALID
    ]


def _freeze(
    transaction: Any, db: Any, uid: str, chat_id: str, session: dict[str, Any], project: dict[str, Any] | None,
    now: datetime,
) -> None:
    """The mark on both documents. `updatedAt` stays: the list shows the last activity."""
    transaction.set(session_ref(db, chat_id), {FROZEN_AT: now}, merge=True)
    # A legacy chat may lack its projection: the checks read the mark there.
    missing = {} if project is not None else project_projection(
        chat_id, uid, session.get("title") or DEFAULT_CHAT_TITLE, now
    )
    transaction.set(_project_ref(db, chat_id), {**missing, FROZEN_AT: now}, merge=True)


def _unfreeze(transaction: Any, db: Any, chat_id: str, changes: dict[str, Any] | None = None) -> None:
    transaction.set(session_ref(db, chat_id), {FROZEN_AT: DELETE_FIELD, **(changes or {})}, merge=True)
    transaction.set(_project_ref(db, chat_id), {FROZEN_AT: DELETE_FIELD}, merge=True)


def _house_details(session: dict[str, Any] | None, chat_id: str) -> dict[str, Any] | None:
    """The address and the house data, for another chat (`id` names the chat they are in)."""
    details = (session or {}).get(_DETAILS)
    house = {key: details[key] for key in _HOUSE_FIELDS if details.get(key)} if isinstance(details, dict) else {}
    return {**house, "id": chat_id} if house else None


def _house_site(session: dict[str, Any], house: dict[str, Any] | None) -> dict[str, Any] | None:
    """The floor and the lift, for another chat: every field, so a chat used again never
    mixes two houses. None: nothing to say about the house, that chat keeps its own."""
    site = site_from_session(session)
    if house is None and site == SiteDetails():
        return None
    return SiteDetails(
        floor_number=site.floor_number,
        second_floor=None if site.floors_to_check else site.second_floor,
        has_elevator=site.has_elevator,
        lift_to_check=site.lift_to_check,  # a doubtful answer stays doubtful
    ).model_dump()


async def start_new_chat(db: Any, uid: str, from_chat_id: str, *, now: datetime | None = None) -> UserChat:
    """Leave `from_chat_id` (frozen) for an empty chat, which becomes the user's.

    `from_chat_id` is the chat the client was showing: when the user's chat is already
    another one (a double click, another device), that one is the answer and nothing is
    written. An empty chat is not left: it is the new one.
    """
    now = now or utc_now()
    # A pointer missing or not valid is put right first: below there is a chat to leave.
    await resolve_user_chat(db, uid, now=now)

    async def body(transaction: Any) -> tuple[UserChat, bool]:
        current = pointed_chat_id(await user_ref(db, uid).get(transaction=transaction))
        if current is not None and current != from_chat_id:
            return UserChat(current, created=False), False
        session = await read_session(db, current, transaction) if current is not None else None
        if current is not None and session is not None and await _is_empty(db, current, session, transaction):
            return UserChat(current, created=False), False
        sessions = await _user_sessions(db, uid, transaction)
        left = await _open_chats(db, uid, sessions, current, transaction)
        reused = None
        for chat_id, data in sessions:
            if chat_state(data, uid) is ChatState.FROZEN and await _is_empty(db, chat_id, data, transaction):
                reused = chat_id
                break

        # Reads done: writes from here on.
        for left_id, data, project in left:
            _freeze(transaction, db, uid, left_id, data, project, now)
        chat_id = reused or str(uuid.uuid4())
        house = _house_details(session, chat_id)
        site = _house_site(session or {}, house)
        # None: a chat used again keeps the house data it has.
        details = {name: value for name, value in ((_DETAILS, house), (SITE_DETAILS, site)) if value}
        if reused is not None:
            _unfreeze(transaction, db, chat_id, {**details, "updatedAt": now})
        else:
            transaction.set(
                session_ref(db, chat_id), new_session_document(chat_id, uid, DEFAULT_CHAT_TITLE, now) | details
            )
            transaction.set(_project_ref(db, chat_id), project_projection(chat_id, uid, DEFAULT_CHAT_TITLE, now))
        transaction.set(user_ref(db, uid), {CHAT_ID: chat_id, CHAT_ASSIGNED_AT: now}, merge=True)
        return UserChat(chat_id, created=reused is None), True

    chat, moved = await transactions.run_transaction(db, body)
    if moved:
        _record(AuditAction.USER_CHAT_NEW, uid, created=chat.created)
    return chat


async def open_chat(db: Any, uid: str, chat_id: str, *, now: datetime | None = None) -> UserChat:
    """Make an earlier chat the user's again and freeze the one they leave (every other
    open one: the pointer may be missing, or name a chat merged into another).

    Raises ResourceNotFound (no such chat, or someone else's) and ChatNotOpenable (in
    the bin, merged, or its quote was deleted). Opening the user's chat changes nothing.
    """
    now = now or utc_now()

    async def body(transaction: Any) -> bool:
        current = pointed_chat_id(await user_ref(db, uid).get(transaction=transaction))
        target = await read_session(db, chat_id, transaction)
        state = chat_state(target, uid)
        if state in (ChatState.GONE, ChatState.FOREIGN):
            raise ResourceNotFound("Questa chat non esiste.")
        if state in (ChatState.DELETED, ChatState.MERGED):
            raise ChatNotOpenable()
        if current == chat_id and state is ChatState.VALID:
            return False
        quote = await _read(quote_doc_ref(db, chat_id), transaction)
        if quote is not None and quote.get("status") == QuoteStatus.DELETED:
            raise ChatNotOpenable()
        left = await _open_chats(db, uid, await _user_sessions(db, uid, transaction), current, transaction)

        # Reads done: writes from here on.
        for left_id, data, project in left:
            if left_id != chat_id:
                _freeze(transaction, db, uid, left_id, data, project, now)
        if is_frozen(target):
            _unfreeze(transaction, db, chat_id)
        transaction.set(user_ref(db, uid), {CHAT_ID: chat_id, CHAT_ASSIGNED_AT: now}, merge=True)
        return True

    if await transactions.run_transaction(db, body):
        _record(AuditAction.USER_CHAT_OPEN, uid)
    return UserChat(chat_id, created=False)


def _record(action: AuditAction, uid: str, **metadata: Any) -> None:
    # No chat id: it is an access token in the logs.
    emit_audit_event(action, AuditResourceType.USER, uid, user_id=uid, metadata=metadata)
    logger.info("[UserChat] The user's chat changed", extra={"uid": uid, "action": action.value})


def _cut(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= _TITLE_LENGTH else line[: _TITLE_LENGTH - 1].rstrip() + "…"


async def _title(db: Any, chat_id: str, session: dict[str, Any]) -> str:
    """The chat's own title, else its rooms, else the client's first message (not what
    they cleared)."""
    title = session.get("title")
    if isinstance(title, str) and title.strip() and title != DEFAULT_CHAT_TITLE:
        return _cut(title)
    rooms = _project_ref(db, chat_id).collection("rooms").order_by("created_at")
    labels = [
        label async for room in rooms.stream()
        if room.id != DEFAULT_ROOM_ID and not (data := room.to_dict() or {}).get("cleared_at")
        and isinstance(label := data.get("label"), str)
    ]
    if labels:
        return _cut(", ".join(labels[:_TITLE_ROOMS]))
    messages = session_ref(db, chat_id).collection("messages").order_by("timestamp").limit(_TITLE_MESSAGES)
    async for message in messages.stream():
        data = message.to_dict() or {}
        if data.get(ARCHIVED_FIELD) is True:
            continue
        content = data.get("content")
        if data.get("role") == "user" and isinstance(content, str) and content.strip():
            return _cut(content)
    return EMPTY_CHAT_TITLE


async def _list_item(db: Any, chat_id: str, session: dict[str, Any], *, active: bool) -> UserChatListItem | None:
    """None for an empty chat the user left: there is nothing to go back to."""
    if not active and await _is_empty(db, chat_id, session, None):
        return None
    title, quote = await asyncio.gather(_title(db, chat_id, session), _read(quote_doc_ref(db, chat_id), None))
    if quote is not None:
        # As in "Preventivi": a revision in progress shows what the client received.
        quote = await client_view_source(db, chat_id, quote)
    return UserChatListItem(
        chat_id=chat_id,
        title=title,
        updated_at=last_activity(session),
        active=active,
        quote_number=(quote or {}).get("quote_number"),
        quote_status=(quote or {}).get("status"),
    )


async def list_chats(db: Any, uid: str) -> list[UserChatListItem]:
    """The user's chats, latest activity first (not the merged ones nor the bin)."""
    pointer, sessions = await asyncio.gather(user_ref(db, uid).get(), _user_sessions(db, uid, None))
    active = pointed_chat_id(pointer)
    chats = [
        (chat_id, data) for chat_id, data in sessions
        if chat_state(data, uid) in (ChatState.VALID, ChatState.FROZEN)
    ]
    chats.sort(key=lambda chat: last_activity(chat[1]), reverse=True)
    items = await asyncio.gather(*(
        _list_item(db, chat_id, data, active=chat_id == active) for chat_id, data in chats[:MAX_LISTED_CHATS]
    ))
    return [item for item in items if item is not None]
