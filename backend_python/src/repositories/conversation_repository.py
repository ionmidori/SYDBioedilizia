import logging
from datetime import datetime
from typing import Any

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore as async_firestore
from google.cloud.firestore_v1 import DELETE_FIELD, FieldFilter
from pydantic import BaseModel

from src.core.exceptions import ChatFrozen, ChatMerged, PermissionDenied, ResourceNotFound, SessionUnavailable
from src.db import transactions
from src.db.batching import BatchWriter
from src.db.firebase_client import get_async_firestore_client, get_firestore_client
from src.db.projects import sync_project_cover
from src.db.projects.constants import ARCHIVED_AT, FILE_ROOM_FIELD, HISTORY_REVISION, MERGED_INTO, USED_AT
from src.db.projects.freeze import is_frozen
from src.db.session_retention import clear_session_expiry, expiry_fields, needs_permanence
from src.models.project import DEFAULT_CHAT_TITLE
from src.utils.datetime_utils import utc_now
from src.utils.download import storage_path_from_url

logger = logging.getLogger(__name__)

# Room of a message (queried with `timestamp`, see firestore.indexes.json).
MESSAGE_ROOM_FIELD = 'metadata.room_id'
ARCHIVED_FIELD = "archived"
_ARCHIVE_SCAN_MULTIPLIER = 4
_ARCHIVE_SCAN_FLOOR = 250


def is_archived(data: dict[str, Any] | None) -> bool:
    """True only when explicitly soft-archived; legacy docs omit the field."""
    return (data or {}).get(ARCHIVED_FIELD) is True


def _context_message(doc_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """A stored row as the agents and the background readers get it."""
    msg: dict[str, Any] = {
        'id': doc_id,
        'role': data.get('role', 'user'),
        'content': data.get('content', '')
    }
    if 'tool_calls' in data:
        msg['tool_calls'] = data['tool_calls']
    if 'tool_call_id' in data:
        msg['tool_call_id'] = data['tool_call_id']
    if 'attachments' in data:
        msg['attachments'] = data['attachments']
    msg_room_id = (data.get('metadata') or {}).get('room_id')
    if msg_room_id:
        msg['room_id'] = msg_room_id
    # When it was written: a cleared room is active again only through newer talk.
    msg['timestamp'] = data.get('timestamp')
    return msg


def _is_same_user_message(saved: dict[str, Any], message: dict[str, Any]) -> bool:
    """True when `message` is the saved row sent again ("Riprova"): the client's own
    message, still in the chat, with the same words. The retry carries no attachments,
    and may be saved before the message it repeats: only two different sets of
    attachments make two messages."""
    attachments = saved.get('attachments'), message.get('attachments')
    return (
        saved.get('role') == 'user'
        and not is_archived(saved)
        and saved.get('content') == message['content']
        and (None in attachments or attachments[0] == attachments[1])
    )


async def _create_if_absent(ref: Any, data: dict[str, Any]) -> bool:
    """Create the document; False, writing nothing, when it already exists (a
    concurrent request may create it after the caller read it as missing)."""
    try:
        await ref.create(data)
    except AlreadyExists:
        return False
    return True


async def _save_user_message(db: Any, messages_ref: Any, message_id: str, message: dict[str, Any]) -> bool:
    """Save the client's message under the id the client gave it; True when it is a new row.

    The same message sent again updates its own row (room, time) and keeps the saved
    attachments. An id that already names any other row is not reused: the message gets
    an id of its own. One transaction, so concurrent requests cannot both find it free.
    """
    async def body(transaction: Any) -> bool:
        row = messages_ref.document(message_id)
        snap = await row.get(transaction=transaction)
        saved = (snap.to_dict() or {}) if snap.exists else None
        if saved is None:
            transaction.set(row, message)
            return True
        if _is_same_user_message(saved, message):
            kept = {'attachments': saved['attachments']} if 'attachments' in saved else {}
            transaction.set(row, {**message, **kept})
            return False
        transaction.set(messages_ref.document(), message)
        return True

    return await transactions.run_transaction(db, body)


def _check_session_owner(session_id: str, current_owner: str, user_id: str | None) -> None:
    """🛡️ A session with an owner is never shared: not another account's, not a
    legacy `guest_*` one. Chats move between owners only through the guest
    claim, with proof (src/services/guest_claim)."""
    if user_id and current_owner and current_owner != user_id:
        logger.warning("[Repo] ⛔ Session owned by another user — access denied", extra={"actor_uid": user_id})
        raise PermissionDenied("Questa sessione appartiene a un altro utente.")

class ConversationRepository:
    """
    Repository for managing conversation data, sessions, and file metadata.
    Abstracts Firestore access for chat-related operations.
    """

    def __init__(self):
        # We could inject the db client here if we wanted to be pure,
        # but for now usage of the singleton getter is consistent with the codebase.
        pass

    def _get_db(self):
        """Returns the sync Firestore client (firebase-admin)."""
        return get_firestore_client()

    def _get_async_db(self):
        """Returns the async Firestore client (google-cloud-firestore)."""
        return get_async_firestore_client()

    async def _make_permanent_if_marked(
        self, db: Any, session_id: str, session_data: dict[str, Any] | None, *, is_guest: bool
    ) -> None:
        """A registered write on a session that still carries a guest expiry
        (claimed guest session, upgraded anonymous account) makes it permanent,
        messages included. See src/db/session_retention.py.

        Runs after the caller's essential writes: if it fails, the session stays
        marked and the next registered write (or activity touch) retries.
        """
        if is_guest or not needs_permanence(session_data):
            return
        cleared = await clear_session_expiry(db, session_id)
        logger.info(f"[Repo] Session is now permanent ({cleared} messages unmarked)")

    async def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        attachments: Any | None = None,
        timestamp: datetime | None = None,
        room_id: str | None = None,
        message_id: str | None = None,
        user_id: str | None = None,
        *,
        is_guest: bool,
    ) -> bool:
        """Save a message to Firestore with tool support and media attachments.

        Never raises: errors are logged and reported as False.

        When ``message_id`` is provided it is used as the Firestore document id
        instead of an auto-generated id (a user message never replaces another
        row: see ``_save_user_message``). This lets the streamed message and its
        persisted row share one identity, so the client never has to swap a
        temporary SDK id for a Firestore id after the turn — the swap is what
        re-mounts the bubble and causes flicker.

        ``is_guest`` (required) decides retention: only guest sessions and their
        messages carry ``expireAt`` (Firestore TTL).
        """
        try:
            if role == "user":
                logger.info(f"[Repo] Saving user message with timestamp {timestamp}")

            db = self._get_async_db()

            # 🛡️ Defense: Ensure Pydantic models are dumped
            if tool_calls:
                tool_calls = [tc.model_dump() if isinstance(tc, BaseModel) else tc for tc in tool_calls]

            if attachments and isinstance(attachments, list):
                attachments = [att.model_dump() if isinstance(att, BaseModel) else att for att in attachments]
            elif isinstance(attachments, BaseModel):
                attachments = attachments.model_dump()

            message_data = {
                'role': role,
                'content': content,
                'timestamp': timestamp if timestamp else async_firestore.SERVER_TIMESTAMP,
                **expiry_fields(is_guest=is_guest),
            }

            if room_id:
                metadata = metadata or {}
                metadata['room_id'] = room_id

            if metadata:
                message_data['metadata'] = metadata

            if tool_calls:
                message_data['tool_calls'] = tool_calls

            if tool_call_id:
                message_data['tool_call_id'] = tool_call_id

            if attachments:
                message_data['attachments'] = attachments

            # Add to messages subcollection.
            # Stable id → the row keeps the same identity as the streamed
            # message; otherwise let Firestore auto-generate one.
            messages_ref = db.collection('sessions').document(session_id).collection('messages')
            is_new_row = True
            if message_id and role == "user":
                is_new_row = await _save_user_message(db, messages_ref, message_id, message_data)
            elif message_id:
                await messages_ref.document(message_id).set(message_data)
            else:
                await messages_ref.add(message_data)

            # Update session metadata
            session_ref = db.collection('sessions').document(session_id)
            session_doc = await session_ref.get()
            session_data = session_doc.to_dict() if session_doc.exists else None

            session_update = {
                'updatedAt': async_firestore.SERVER_TIMESTAMP,
                'sessionId': session_id,
                **expiry_fields(is_guest=is_guest),
            }
            if is_new_row:
                session_update['messageCount'] = async_firestore.Increment(1)

            if not session_doc.exists:
                session_update['createdAt'] = async_firestore.SERVER_TIMESTAMP

            # SECURITY (F-12): stamp the owner on the session doc when it is not
            # already set, so the Firestore ownership rule (sessions/*/messages
            # read: exists(parent) && userId == uid) can authorize the owner's
            # direct client reads. Never overwrite an existing owner — that would
            # let one user hijack another's (already claimed) session.
            if user_id:
                existing_owner = (session_data or {}).get('userId')
                if not existing_owner:
                    session_update['userId'] = user_id

            await session_ref.set(session_update, merge=True)
            await self._make_permanent_if_marked(db, session_id, session_data, is_guest=is_guest)

            logger.info(f"[Repo] Saved {role} message")
            return True

        except Exception as e:
            logger.error(f"[Repo] Error saving message: {str(e)}", exc_info=True)
            return False

    async def get_context(
        self,
        session_id: str,
        limit: int = 10,
        room_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve conversation history including tool data and attachments.

        Args:
            session_id: Session to fetch messages from.
            limit: Max messages to return (the newest ones).
            room_id: If provided, only messages tagged with this room
                     (`metadata.room_id`): the filter runs in the query, before
                     the limit (composite index in firestore.indexes.json).
                     Untagged messages (project-wide talk, every turn before
                     Phase 138) are NOT included: callers that need them add an
                     unscoped read.
        """
        try:
            if limit <= 0:
                return []
            db = self._get_async_db()

            messages_ref: Any = db.collection('sessions').document(session_id).collection('messages')
            if room_id:
                messages_ref = messages_ref.where(filter=FieldFilter(MESSAGE_ROOM_FIELD, '==', room_id))
            scan_limit = max(limit * _ARCHIVE_SCAN_MULTIPLIER, _ARCHIVE_SCAN_FLOOR)
            messages_ref = (
                messages_ref
                .order_by('timestamp', direction=async_firestore.Query.DESCENDING)
                .limit(scan_limit)
            )

            # 🚀 Async iteration
            messages_reversed: list[dict[str, Any]] = []
            async for doc in messages_ref.stream():
                data = doc.to_dict() or {}
                if is_archived(data):
                    continue

                messages_reversed.append(_context_message(doc.id, data))
                if len(messages_reversed) >= limit:
                    break

            # Re-order chronologically for the LLM
            messages = messages_reversed[::-1]

            logger.info(f"[Repo] Retrieved {len(messages)} LATEST messages")
            return messages

        except Exception as e:
            logger.error(f"[Repo] Error retrieving messages: {str(e)}", exc_info=True)
            return []

    async def messages_since(
        self, session_id: str, moment: datetime, *, limit: int
    ) -> list[dict[str, Any]] | None:
        """The messages written from `moment` on (included), oldest first, in the
        shape of `get_context`. None when more than `limit` rows are there,
        archived ones counted. Errors propagate: a failed read is not an empty chat.
        """
        query = (
            self._get_async_db()
            .collection('sessions')
            .document(session_id)
            .collection('messages')
            .where(filter=FieldFilter('timestamp', '>=', moment))
            .order_by('timestamp', direction=async_firestore.Query.ASCENDING)
            .limit(limit + 1)
        )
        docs = [doc async for doc in query.stream()]
        if len(docs) > limit:
            return None
        rows = [(doc.id, doc.to_dict() or {}) for doc in docs]
        return [_context_message(doc_id, data) for doc_id, data in rows if not is_archived(data)]

    async def list_for_admin(self, session_id: str, limit: int) -> list[dict[str, Any]]:
        """The newest `limit` stored rows of the session, oldest first, each with
        its document `id` (admin dossier, src/services/admin_chat.py; the client's
        history, src/services/project_reads.py, which filters them). Whole rows,
        `timestamp` included; errors propagate: the admin must see a failed read,
        not an empty chat.

        Intentionally unfiltered on `archived`: soft-archived messages remain
        visible in the Admin Dossier so reviewers retain full quote context.
        """
        query = (
            self._get_async_db()
            .collection('sessions')
            .document(session_id)
            .collection('messages')
            .order_by('timestamp', direction=async_firestore.Query.DESCENDING)
            .limit(limit)
        )
        rows = [{**(doc.to_dict() or {}), 'id': doc.id} async for doc in query.stream()]
        return rows[::-1]

    async def latest_assistant_message_id(self, session_id: str) -> str | None:
        """Id of the newest non-archived assistant message of the session (None if none).

        The ADK orchestrator compares it with the last reply its in-memory
        session knows: a mismatch means another instance served later turns.
        Reads `role` and `archived` of the last messages (single-field timestamp
        index), enough to step over archived messages, tool rows and unanswered
        user turns that can follow a reply; errors propagate so the caller
        decides how to degrade.
        """
        db = self._get_async_db()
        messages_ref = (
            db.collection('sessions')
            .document(session_id)
            .collection('messages')
            .order_by('timestamp', direction=async_firestore.Query.DESCENDING)
            .select(['role', ARCHIVED_FIELD])
            .limit(60)
        )
        async for doc in messages_ref.stream():
            data = doc.to_dict() or {}
            if is_archived(data):
                continue
            if data.get('role') == 'assistant':
                return doc.id
        return None

    async def clear_messages(
        self,
        session_id: str,
        *,
        room_id: str | None,
        soft_archive: bool,
        archived_at: datetime,
    ) -> int:
        """Soft-archive or hard-delete active messages of a session (all or one room).

        Already-archived messages are skipped so repeated clears are idempotent
        and preserve original `archived_at` timestamps. Bumps `historyRevision`
        on the session document when it exists, and clamps `messageCount >= 0`
        on hard delete.
        """
        db = self._get_async_db()
        messages_ref: Any = db.collection('sessions').document(session_id).collection('messages')
        if room_id is not None:
            messages_ref = messages_ref.where(filter=FieldFilter(MESSAGE_ROOM_FIELD, '==', room_id))

        async with BatchWriter(db) as writer:
            async for doc in messages_ref.stream():
                if is_archived(doc.to_dict()):
                    continue
                if soft_archive:
                    await writer.update(doc.reference, {ARCHIVED_FIELD: True, ARCHIVED_AT: archived_at})
                else:
                    await writer.delete(doc.reference)

        session_ref = db.collection('sessions').document(session_id)
        snap = await session_ref.get()
        if snap.exists:
            session_update: dict[str, Any] = {
                HISTORY_REVISION: async_firestore.Increment(1),
                'updatedAt': async_firestore.SERVER_TIMESTAMP,
            }
            if not soft_archive and room_id is None:
                session_update[USED_AT] = DELETE_FIELD
            if not soft_archive and writer.written > 0:
                current_count = int((snap.to_dict() or {}).get('messageCount') or 0)
                session_update['messageCount'] = max(0, current_count - writer.written)
            await session_ref.update(session_update)

        logger.info(
            "[Repo] Cleared chat messages",
            extra={
                "room_id": room_id,
                "mode": "soft_archive" if soft_archive else "hard_delete",
                "affected_count": writer.written,
            },
        )
        return writer.written

    async def history_revision(self, session_id: str) -> int:
        """`historyRevision` of the session: bumped when its stored history changes
        other than by a new turn (a chat merged into it), 0 until then. Errors
        propagate so the caller decides how to degrade."""
        snap = await self._get_async_db().collection('sessions').document(session_id).get()
        value = (snap.to_dict() or {}).get(HISTORY_REVISION) if snap.exists else None
        return value if isinstance(value, int) else 0

    async def assert_session_access(
        self, session_id: str, user_id: str, *, require_existing: bool = False
    ) -> None:
        """Raise PermissionDenied if the session exists and belongs to another user,
        ChatFrozen if it is the caller's but they opened another chat.

        Read-only. A missing session is allowed (the caller is about to create
        it) unless `require_existing`: then it is a ResourceNotFound (404).
        """
        db = self._get_async_db()
        doc = await db.collection('sessions').document(session_id).get()
        if doc.exists:
            data = doc.to_dict() or {}
            _check_session_owner(session_id, data.get('userId', ''), user_id)
            if is_frozen(data):
                raise ChatFrozen()
        elif require_existing:
            raise ResourceNotFound("Questa chat non esiste.")

    async def ensure_session(self, session_id: str, user_id: str | None = None, *, is_guest: bool) -> None:
        """
        Ensure session document exists in Firestore.
        If user_id is provided and the session doesn't exist, it's created with that owner.

        ``is_guest`` (required) decides retention: a guest session expires 30 days
        after its last write; a registered user's session never does, and one that
        still carries an expiry becomes permanent here (claim or account upgrade).

        Fail closed (audit F-13): the session doc with its owner is what lets the
        client read the chat, so a failed read or write of it raises
        ``SessionUnavailable`` and the turn does not start. The project copy and
        the permanence cleanup are best effort: logged, never blocking.

        Raises:
            PermissionDenied: the session belongs to another user.
            ChatMerged: the chat was merged into the user's chat.
            ChatFrozen: the user opened another chat.
            SessionUnavailable: Firestore failed on the session doc.
        """
        expiry_update: dict[str, Any] = {}
        try:
            db = self._get_async_db()
            session_ref = db.collection('sessions').document(session_id)
            doc = await session_ref.get()
            session_data = (doc.to_dict() or {}) if doc.exists else None
            if session_data is None:
                owner_id = user_id if user_id else f"guest_{session_id[:8]}"
                created = await _create_if_absent(session_ref, {
                    'sessionId': session_id,
                    'userId': owner_id,
                    'title': DEFAULT_CHAT_TITLE,
                    'status': 'draft',
                    'thumbnailUrl': None,
                    'createdAt': async_firestore.SERVER_TIMESTAMP,
                    'updatedAt': async_firestore.SERVER_TIMESTAMP,
                    'messageCount': 0,
                    USED_AT: utc_now(),
                    **expiry_fields(is_guest=is_guest),
                })
                if created:
                    logger.info("[Repo] Created new session")
                else:
                    # Another first request of this chat came before: go on with its session.
                    session_data = (await session_ref.get()).to_dict() or {}
            if session_data is not None:
                current_owner = session_data.get('userId', '')
                _check_session_owner(session_id, current_owner, user_id)
                # A chat merged into the user's chat is kept as it was: a turn
                # written here would never reach the chat the user now reads.
                if session_data.get(MERGED_INTO):
                    raise ChatMerged()
                # Another device opened another chat after the turn's first check.
                if is_frozen(session_data):
                    raise ChatFrozen()

                # After the ownership check: a foreign session is never touched.
                update_data: dict[str, Any] = expiry_fields(is_guest=is_guest)
                if not session_data.get(USED_AT):
                    update_data[USED_AT] = utc_now()
                # An ownerless session gets its first writer as owner (like save_message).
                if user_id and not current_owner:
                    update_data['userId'] = user_id
                    update_data['updatedAt'] = async_firestore.SERVER_TIMESTAMP
                    await session_ref.update(update_data)
                    logger.info("[Repo] Session ownership transferred")
                else:
                    # The owner is already there: refreshing the expiry and the mark is not
                    # worth refusing the turn (done below, best effort).
                    expiry_update = update_data
        except (PermissionDenied, ChatMerged, ChatFrozen):
            raise
        except Exception as e:
            logger.error("[Repo] Error ensuring session", exc_info=True)
            raise SessionUnavailable() from e

        if expiry_update:
            try:
                await session_ref.update(expiry_update)
            except Exception:
                logger.warning("[Repo] Could not refresh the session expiry", exc_info=True)

        try:
            await self._sync_session_project(db, session_id, session_data, user_id)
        except Exception:
            logger.warning("[Repo] Could not sync the session's project", exc_info=True)
        if session_data is not None:
            try:
                # Last: claim and projection are done even if this cleanup fails.
                await self._make_permanent_if_marked(db, session_id, session_data, is_guest=is_guest)
            except Exception:
                logger.warning("[Repo] Could not make the session permanent", exc_info=True)

    async def _sync_session_project(
        self, db: Any, session_id: str, session_data: dict[str, Any] | None, user_id: str | None
    ) -> None:
        """Keep `projects/{id}` alongside its session: created with a new session,
        given the session's new owner, or backfilled when it is missing. A project
        without an owner (a photo's cover can be written first) gets what it misses."""
        if session_data is None:
            title, owner = DEFAULT_CHAT_TITLE, user_id or f"guest_{session_id[:8]}"
        else:
            title = session_data.get('title', 'Progetto Recuperato')
            owner = session_data.get('userId') or user_id or 'unknown'
        project = {
            'id': session_id,
            'name': title,
            'userId': owner,
            'createdAt': (session_data or {}).get('createdAt', async_firestore.SERVER_TIMESTAMP),
            'updatedAt': async_firestore.SERVER_TIMESTAMP,
            'status': 'active'
        }
        project_ref = db.collection('projects').document(session_id)
        project_snap = await project_ref.get()
        if not project_snap.exists:
            if await _create_if_absent(project_ref, project):
                logger.info("[Repo] 🚀 Sync: Created the session's project")
                return
            project_snap = await project_ref.get()

        saved = project_snap.to_dict() or {}
        if not saved.get('userId'):
            await project_ref.update({key: value for key, value in project.items() if not saved.get(key)})
            logger.info("[Repo] 🚀 Sync: Completed the session's project")
        elif session_data is not None and user_id and not session_data.get('userId'):
            await project_ref.update({'userId': user_id, 'updatedAt': async_firestore.SERVER_TIMESTAMP})

    async def save_file_metadata(
        self,
        project_id: str,
        file_data: dict[str, Any],
        *,
        file_id: str | None = None,
        room_id: str | None = None,
    ) -> str | None:
        """
        Save file metadata to the project's 'files' subcollection.

        Every file carries `metadata.storage_path` (media are read by path, the
        signed `url` expires) and, when known, the room it belongs to (`roomId`,
        see src/repositories/room_repository.py). `file_id` becomes the document
        id (stable: the upload's asset id). Returns the document id, or None
        when the file was already registered or the write failed (logged).
        """
        try:
            db = self._get_async_db()

            files_ref = db.collection('projects').document(project_id).collection('files')

            # Check for existing
            existing_docs = await files_ref.where('url', '==', file_data['url']).limit(1).get()
            if len(existing_docs) > 0:
                logger.debug(f"[Repo] File already exists: {file_data.get('name')}")
                return None

            metadata = dict(file_data.get('metadata') or {})
            if not metadata.get('storage_path'):
                path = storage_path_from_url(file_data['url'])
                if path:
                    metadata['storage_path'] = path

            doc_data = {
                'url': file_data['url'],
                'type': file_data.get('type', 'image'),
                'name': file_data.get('name', f"File {datetime.now().isoformat()}"),
                'size': file_data.get('size', 0),
                'uploadedBy': file_data.get('uploadedBy', 'system'),
                'uploadedAt': async_firestore.SERVER_TIMESTAMP,
                'mimeType': file_data.get('mimeType', 'application/octet-stream'),
                'metadata': metadata,
                'thumbnailUrl': file_data.get('thumbnailUrl')
            }
            # Absent (not null) when unknown: the default room picks up files without it.
            if room_id:
                doc_data[FILE_ROOM_FIELD] = room_id

            if file_id:
                doc_ref = files_ref.document(file_id)
                await doc_ref.set(doc_data)
            else:
                _, doc_ref = await files_ref.add(doc_data)
            logger.info(f"[Repo] 🖼️ Saved file metadata: {doc_data['name']}")

            # Trigger sync (Coupled for now)
            await sync_project_cover(project_id)
            return doc_ref.id

        except Exception as e:
            logger.error(f"[Repo] Error saving file metadata: {str(e)}", exc_info=True)
            return None

    def get_history_sync(self, session_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """
        SYNCHRONOUS retrieval for legacy wrappers (skips soft-archived messages).
        """
        try:
            if limit <= 0:
                return []
            db = self._get_db()
            scan_limit = max(limit * _ARCHIVE_SCAN_MULTIPLIER, 100)

            messages_ref = (
                db.collection('sessions')
                .document(session_id)
                .collection('messages')
                .order_by('timestamp', direction=async_firestore.Query.DESCENDING)
                .limit(scan_limit)
            )

            docs = messages_ref.stream()

            messages_reversed = []
            for doc in docs:
                data = doc.to_dict() or {}
                if is_archived(data):
                    continue
                messages_reversed.append({
                    'role': data.get('role', 'user'),
                    'content': data.get('content', '')
                })
                if len(messages_reversed) >= limit:
                    break

            return messages_reversed[::-1]

        except Exception as e:
            logger.error(f"[Repo] (sync) Error retrieving messages: {str(e)}", exc_info=True)
            return []

# Dependency Injection Helper
def get_conversation_repository() -> ConversationRepository:
    return ConversationRepository()
