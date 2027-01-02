"""Read-only routes of the owner's data: the files of a project with fresh links
(GET /api/projects/{id}/files) and the chat history (GET /api/projects/{id}/messages)."""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.auth.exceptions import TransportError
from httpx import ASGITransport, AsyncClient, Response
from main import app
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.repositories.conversation_repository import ConversationRepository
from src.schemas.internal import UserSession
from src.services import project_reads
from src.tools import project_storage
from tests.unit.firestore_fakes import FakeBlob, FakeBucket, FakeDb, signed_url_of

PID = "proj1"
UID = "uid-of-the-owner"
T0 = datetime(2026, 12, 1, tzinfo=UTC)
STALE = "X-Goog-Signature=stale"


class SigningBucket(FakeBucket):
    """Records which objects are signed and how many at once; `refuse` cannot be signed."""

    def __init__(self) -> None:
        super().__init__()
        self.signed: list[str] = []
        self.refuse: set[str] = set()
        self.delay = 0.0
        self.peak = 0
        self._running = 0
        self._lock = threading.Lock()

    def blob(self, name: str) -> FakeBlob:
        bucket = self

        class _Blob(FakeBlob):
            def generate_signed_url(self, expiration: Any = None, version: str = "v4") -> str:
                with bucket._lock:
                    bucket._running += 1
                    bucket.peak = max(bucket.peak, bucket._running)
                time.sleep(bucket.delay)
                with bucket._lock:
                    bucket._running -= 1
                    bucket.signed.append(name)
                if name in bucket.refuse:
                    raise TransportError(f"cannot sign {signed_url_of(name)}")
                return signed_url_of(name)

        return _Blob(name, bucket=self)


@pytest.fixture()
def bucket(monkeypatch: pytest.MonkeyPatch) -> SigningBucket:
    fake = SigningBucket()
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", "test-bucket")
    monkeypatch.setattr(project_storage.storage, "bucket", lambda: fake)
    return fake


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch, bucket: SigningBucket) -> Iterator[FakeDb]:
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    fake = FakeDb()
    monkeypatch.setattr(project_reads, "get_async_firestore_client", lambda: fake)
    app.dependency_overrides[verify_token] = lambda: UserSession(uid=UID, is_authenticated=True)
    fake.put("projects", PID, {"userId": UID})
    fake.put("projects", "foreign", {"userId": "someone-else"})
    monkeypatch.setattr(ConversationRepository, "_get_async_db", lambda self: fake)
    fake.put("sessions", PID, {"userId": UID})
    fake.put("sessions", "foreign", {"userId": "someone-else"})
    yield fake
    app.dependency_overrides.clear()


async def _get(path: str) -> Response:
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


def _put_file(db: FakeDb, file_id: str, path: str | None, *, minutes: int = 0, **fields: Any) -> None:
    db.put("projects", PID, "files", file_id, {
        "type": "image", "name": f"{file_id}.jpg", "size": 10, "uploadedBy": UID,
        "url": f"https://storage.googleapis.com/test-bucket/{path or 'none'}?{STALE}",
        "uploadedAt": T0 + timedelta(minutes=minutes),
        "metadata": {"storage_path": path} if path else {}, **fields,
    })


def _answer(resp: Response) -> tuple[int, dict[str, Any]]:
    """Status and body, without the id every error answer gets for itself."""
    return resp.status_code, {key: value for key, value in resp.json().items() if key != "request_id"}


def _logged(caplog: pytest.LogCaptureFixture) -> str:
    """Every field of every log record, not only the message."""
    return "\n".join(repr(vars(record)) for record in caplog.records)


# ── Files ────────────────────────────────────────────────────────────────────


async def test_owner_gets_fresh_urls(db: FakeDb) -> None:
    own = f"user-uploads/{PID}/a.jpg"
    _put_file(db, "old", own, roomId="cucina")
    _put_file(db, "new", f"renders/{PID}/b.png", minutes=5, type="render")
    before = datetime.now(UTC)

    resp = await _get(f"/api/projects/{PID}/files")

    assert resp.status_code == 200
    body = resp.json()
    assert [f["id"] for f in body["files"]] == ["new", "old"]  # newest first
    assert body["truncated"] is False
    old = body["files"][1]
    expires = datetime.fromisoformat(old.pop("url_expires_at"))
    assert before + timedelta(minutes=59) < expires <= datetime.now(UTC) + timedelta(hours=1)
    # The whole answer: `uploadedBy` and the other stored fields stay out.
    assert old == {
        "id": "old", "type": "image", "name": "old.jpg", "url": signed_url_of(own), "size": 10,
        "uploaded_at": "2026-12-01T00:00:00Z", "room_id": "cucina",
    }


async def test_a_file_without_a_stored_path_is_signed_from_its_url(db: FakeDb) -> None:
    own = f"user-uploads/{PID}/a.jpg"
    _put_file(db, "f1", own, metadata={})

    resp = await _get(f"/api/projects/{PID}/files")

    assert resp.json()["files"][0]["url"] == signed_url_of(own)


async def test_a_file_with_missing_or_odd_fields_is_still_listed(db: FakeDb) -> None:
    db.put("projects", PID, "files", "f1", {"uploadedAt": T0, "size": "10", "metadata": "x", "roomId": 3})

    resp = await _get(f"/api/projects/{PID}/files")

    assert resp.json()["files"] == [{
        "id": "f1", "type": "image", "name": "", "url": None, "url_expires_at": None, "size": None,
        "uploaded_at": "2026-12-01T00:00:00Z", "room_id": None,
    }]


async def test_other_user_and_missing_project_answer_the_same_404(db: FakeDb, bucket: SigningBucket) -> None:
    db.put("projects", "foreign", "files", "f1", {
        "type": "image", "uploadedAt": T0, "metadata": {"storage_path": "user-uploads/foreign/a.jpg"},
    })

    foreign = await _get("/api/projects/foreign/files")
    missing = await _get("/api/projects/missing/files")
    malformed = await _get("/api/projects/not%20an%20id/files")

    assert foreign.status_code == 404
    assert _answer(foreign) == _answer(missing) == _answer(malformed)
    assert bucket.signed == []


async def test_quote_pdf_is_never_signed(db: FakeDb, bucket: SigningBucket) -> None:
    _put_file(db, "quote", f"projects/{PID}/quotes/q.pdf", type="document")

    file = (await _get(f"/api/projects/{PID}/files")).json()["files"][0]

    assert file["id"] == "quote"
    assert file["url"] is None and file["url_expires_at"] is None
    assert bucket.signed == []


@pytest.mark.parametrize("path", [
    "user-uploads/foreign/a.jpg",
    f"user-uploads/{PID}/../foreign/a.jpg",
    "gs://another-bucket/user-uploads/proj1/a.jpg",
])
async def test_path_of_another_project_is_never_signed(db: FakeDb, bucket: SigningBucket, path: str) -> None:
    _put_file(db, "f1", path)

    file = (await _get(f"/api/projects/{PID}/files")).json()["files"][0]

    assert file["url"] is None and file["url_expires_at"] is None
    assert bucket.signed == []


async def test_one_failed_signature_keeps_the_others(db: FakeDb, bucket: SigningBucket) -> None:
    bad, good = f"user-uploads/{PID}/bad.jpg", f"user-uploads/{PID}/good.jpg"
    _put_file(db, "bad", bad)
    _put_file(db, "good", good, minutes=1)
    bucket.refuse.add(bad)

    resp = await _get(f"/api/projects/{PID}/files")

    assert resp.status_code == 200
    assert {f["id"]: f["url"] for f in resp.json()["files"]} == {"good": signed_url_of(good), "bad": None}


async def test_limit_sets_truncated(db: FakeDb, monkeypatch: pytest.MonkeyPatch) -> None:
    assert project_reads.MAX_FILES == 200
    monkeypatch.setattr(project_reads, "MAX_FILES", 2)
    for n in range(2):
        _put_file(db, f"f{n}", f"user-uploads/{PID}/{n}.jpg", minutes=n)
    assert (await _get(f"/api/projects/{PID}/files")).json()["truncated"] is False

    _put_file(db, "f2", f"user-uploads/{PID}/2.jpg", minutes=2)
    body = (await _get(f"/api/projects/{PID}/files")).json()

    assert body["truncated"] is True
    assert [f["id"] for f in body["files"]] == ["f2", "f1"]


async def test_at_most_eight_signatures_at_once(db: FakeDb, bucket: SigningBucket) -> None:
    bucket.delay = 0.01
    for n in range(30):
        _put_file(db, f"f{n}", f"user-uploads/{PID}/{n}.jpg", minutes=n)

    await _get(f"/api/projects/{PID}/files")

    assert len(bucket.signed) == 30
    assert 1 < bucket.peak <= 8


async def test_no_url_in_logs(db: FakeDb, bucket: SigningBucket, caplog: pytest.LogCaptureFixture) -> None:
    bad = f"user-uploads/{PID}/bad.jpg"
    _put_file(db, "bad", bad)
    _put_file(db, "good", f"user-uploads/{PID}/good.jpg")
    bucket.refuse.add(bad)

    with caplog.at_level(logging.DEBUG, logger="src"):
        await _get(f"/api/projects/{PID}/files")
        await _get("/api/projects/foreign/files")

    logged = _logged(caplog)
    assert "could not be signed" in logged
    for private in ("X-Goog-Signature", "storage.googleapis.com", bad, UID):
        assert private not in logged


# ── Chat history ─────────────────────────────────────────────────────────────


def _put_message(db: FakeDb, message_id: str, *, minutes: int = 0, chat: str = PID, **fields: Any) -> None:
    db.put("sessions", chat, "messages", message_id, {
        "role": "user", "content": message_id, "timestamp": T0 + timedelta(minutes=minutes), **fields,
    })


async def _ids(query: str) -> list[str]:
    resp = await _get(f"/api/projects/{PID}/messages{query}")
    assert resp.status_code == 200
    return [m["id"] for m in resp.json()["messages"]]


async def test_the_newest_messages_oldest_first(db: FakeDb) -> None:
    for n in range(60):
        _put_message(db, f"m{n:02}", minutes=n)

    assert await _ids("") == [f"m{n:02}" for n in range(10, 60)]  # 50 by default
    assert await _ids("?limit=2") == ["m58", "m59"]


async def test_same_window_as_the_client(db: FakeDb) -> None:
    """useChatHistory reads max(limit * 4, 200) rows, then leaves out the archived ones."""
    _put_message(db, "active")
    for n in range(200):
        _put_message(db, f"gone{n:03}", minutes=n + 1, archived=True)

    assert await _ids("?limit=50") == []  # row 201, out of the 200 read
    assert await _ids("?limit=51") == ["active"]  # 204 read


async def test_other_user_gets_404(db: FakeDb) -> None:
    _put_message(db, "m1", chat="foreign")

    foreign = await _get("/api/projects/foreign/messages")

    assert foreign.status_code == 404
    assert _answer(foreign) == _answer(await _get("/api/projects/missing/messages"))


async def test_missing_session_gets_404(db: FakeDb) -> None:
    """The chat belongs to `sessions/{id}`, as in the Firestore rules: its project is not enough."""
    db.put("projects", "orphan", {"userId": UID})
    _put_message(db, "m1", chat="orphan")

    assert (await _get("/api/projects/orphan/messages")).status_code == 404


async def test_only_the_field_of_the_rules_names_the_owner_of_a_chat(db: FakeDb) -> None:
    db.put("sessions", "legacy", {"userId": "someone-else", "uid": UID})

    assert (await _get("/api/projects/legacy/messages")).status_code == 404


async def test_unlisted_fields_are_dropped(db: FakeDb) -> None:
    call = {"id": "c1", "name": "show_project_gallery", "args": {"room": "bagno"}}
    _put_message(db, "m1", role="assistant", tool_calls=[call], expireAt=T0, merged_from="other",
                 metadata={"room_id": "bagno", "is_tool_call": True})
    _put_message(db, "m2", minutes=1, role="tool", tool_call_id="c1")

    body = (await _get(f"/api/projects/{PID}/messages")).json()

    assert body == {"messages": [
        {"id": "m1", "role": "assistant", "content": "m1", "timestamp": "2026-12-01T00:00:00Z",
         "tool_calls": [call], "tool_call_id": None, "attachments": None, "metadata": {"room_id": "bagno"}},
        {"id": "m2", "role": "tool", "content": "m2", "timestamp": "2026-12-01T00:01:00Z",
         "tool_calls": None, "tool_call_id": "c1", "attachments": None, "metadata": {"room_id": None}},
    ]}


async def test_attachments_of_this_chat_are_signed_again(db: FakeDb, bucket: SigningBucket) -> None:
    photo, video = f"user-uploads/{PID}/a.jpg", f"user-uploads/{PID}/v.mp4"
    stale = f"https://storage.googleapis.com/test-bucket/{photo}?{STALE}"
    _put_message(db, "m1", attachments={"images": [stale], "videos": [f"gs://test-bucket/{video}"]})
    # Older rows: a list of objects.
    _put_message(db, "m2", minutes=1, attachments=[{"url": stale, "type": "image"}, {"type": "document"}])

    first, second = (await _get(f"/api/projects/{PID}/messages")).json()["messages"]

    assert first["attachments"] == {
        "images": [signed_url_of(photo)], "videos": [signed_url_of(video)], "documents": [],
    }
    assert second["attachments"] == {"images": [signed_url_of(photo)], "videos": [], "documents": []}
    assert sorted(bucket.signed) == [photo, video]  # the same file once


async def test_foreign_attachment_is_left_unsigned(db: FakeDb, bucket: SigningBucket) -> None:
    foreign = f"https://storage.googleapis.com/test-bucket/user-uploads/foreign/a.jpg?{STALE}"
    _put_message(db, "m1", attachments={"images": [foreign]})

    message = (await _get(f"/api/projects/{PID}/messages")).json()["messages"][0]

    assert message["attachments"]["images"] == [foreign]  # as stored
    assert bucket.signed == []


@pytest.mark.parametrize("limit", ["0", "101", "x"])
async def test_limit_is_bounded(db: FakeDb, limit: str) -> None:
    assert (await _get(f"/api/projects/{PID}/messages?limit={limit}")).status_code == 422


async def test_a_failed_read_is_not_an_empty_chat(db: FakeDb, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(*_: object) -> None:
        raise ServiceUnavailable("down")

    monkeypatch.setattr(ConversationRepository, "list_for_admin", fail)

    assert (await _get(f"/api/projects/{PID}/messages")).status_code >= 500


async def test_no_text_or_url_of_the_chat_in_logs(
    db: FakeDb, bucket: SigningBucket, caplog: pytest.LogCaptureFixture
) -> None:
    bad = f"user-uploads/{PID}/bad.jpg"
    _put_message(db, "m1", content="il mio bagno", attachments={"images": [bad]})
    bucket.refuse.add(bad)

    with caplog.at_level(logging.DEBUG, logger="src"):
        await _get(f"/api/projects/{PID}/messages")
        await _get("/api/projects/foreign/messages")

    logged = _logged(caplog)
    assert "could not be signed" in logged
    for private in ("il mio bagno", "X-Goog-Signature", "storage.googleapis.com", bad, UID):
        assert private not in logged
