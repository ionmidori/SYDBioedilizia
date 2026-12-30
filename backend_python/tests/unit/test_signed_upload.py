"""Unit tests for quarantined D1-B resumable uploads and multipart upload hardening (PR-4)."""
from __future__ import annotations

import io
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from main import app
from pypdf import PdfWriter
from src.auth.jwt_handler import verify_token
from src.core.exceptions import DocumentRejectedError
from src.core.media_policy import MAX_DOCUMENT_SIZE, MAX_VIDEO_SIZE
from src.db import transactions
from src.repositories.conversation_repository import ConversationRepository
from src.schemas.internal import UserSession
from src.services import signed_upload
from src.tools.quota import QuotaDecision, QuotaReservation
from src.utils.datetime_utils import utc_now
from tests.unit.firestore_fakes import FakeDb, run_fake_transaction

PID = "sess_signed_1"
UID = "owner-uid-1234567890123"
_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
_HEIC = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 128


def _minimal_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _FakeStagedBlob:
    def __init__(self, payload: bytes, *, generation: int = 42) -> None:
        self.payload = payload
        self.size = len(payload)
        self.generation = generation
        self.content_type: str | None = None
        self.cache_control: str | None = None
        self.content_disposition: str | None = None
        self.deleted = False
        self.patched = False
        self.download_calls: list[dict] = []

    def download_as_bytes(self, **kwargs) -> bytes:
        self.download_calls.append(kwargs)
        start = kwargs.get("start")
        end = kwargs.get("end")
        if start is not None and end is not None:
            return self.payload[start : end + 1]
        return self.payload

    def delete(self) -> None:
        self.deleted = True

    def patch(self) -> None:
        self.patched = True

    def generate_signed_url(self, **_kwargs) -> str:
        return "https://storage.googleapis.com/app-bucket/user-uploads/signed-get"


class _FakeBucket:
    def __init__(self) -> None:
        self.name = "app-bucket"
        self.blobs: dict[str, _FakeStagedBlob] = {}
        self.resumable_calls: list[dict] = []
        self.copied: list[tuple[str, str]] = []

    def blob(self, path: str, **_kwargs):
        bucket = self

        class _Handle:
            def __init__(self, p: str) -> None:
                self.path = p

            def create_resumable_upload_session(self, **kwargs) -> str:
                bucket.resumable_calls.append({"path": self.path, **kwargs})
                return f"https://storage.googleapis.com/upload/storage/v1/b/{bucket.name}/o?upload_id=gcs-{self.path}"

            def delete(self) -> None:
                b = bucket.blobs.pop(self.path, None)
                if b is not None:
                    b.deleted = True

        return _Handle(path)

    def get_blob(self, path: str) -> _FakeStagedBlob | None:
        return self.blobs.get(path)

    def copy_blob(self, source, _dest_bucket, new_name: str, **_kwargs) -> _FakeStagedBlob:
        staged = self.blobs[source.path]
        copied = _FakeStagedBlob(staged.payload)
        self.blobs[new_name] = copied
        self.copied.append((source.path, new_name))
        return copied


def _own_repo(*, save_returns: str | None = "saved-id") -> ConversationRepository:
    doc = MagicMock(exists=True)
    doc.to_dict.return_value = {"userId": UID}
    fs = MagicMock()
    fs.collection.return_value.document.return_value.get = AsyncMock(return_value=doc)
    repo = ConversationRepository()
    repo._get_async_db = MagicMock(return_value=fs)  # type: ignore[method-assign]
    repo.save_file_metadata = AsyncMock(return_value=save_returns)  # type: ignore[method-assign]
    return repo


@pytest.fixture()
def ctx(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    monkeypatch.setattr(transactions, "run_transaction", run_fake_transaction)
    app.dependency_overrides[verify_token] = lambda: UserSession(uid=UID, is_authenticated=True)

    fake_db = FakeDb()
    fake_bucket = _FakeBucket()
    repo = _own_repo()
    reserve = AsyncMock(return_value=QuotaReservation(QuotaDecision(True, 4, utc_now()), utc_now()))
    release = AsyncMock()
    audit = MagicMock()

    with (
        patch.object(signed_upload, "get_async_firestore_client", return_value=fake_db),
        patch.object(signed_upload.fb_storage, "bucket", return_value=fake_bucket),
        patch.object(signed_upload, "get_conversation_repository", return_value=repo),
        patch.object(signed_upload, "reserve_quota", new=reserve),
        patch.object(signed_upload, "release_quota", new=release),
        patch.object(signed_upload, "emit_audit_event", new=audit),
        patch("src.api.routes.upload.get_conversation_repository", return_value=repo),
    ):
        yield fake_db, fake_bucket, repo, reserve, release, audit

    app.dependency_overrides.clear()


async def _post(path: str, **kwargs):
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(path, **kwargs)


# ── D1-B full lifecycle: video, PDF, image ───────────────────────────────────


async def test_signed_upload_video_range_reads_header_promotes_and_deletes_staging(ctx) -> None:
    db, bucket, repo, reserve, release, audit = ctx

    init = await _post(
        "/api/upload/signed/init",
        headers={"Origin": "https://sydbioedilizia.vercel.app"},
        json={
            "session_id": PID,
            "media_kind": "video",
            "filename": "soggiorno.mp4",
            "mime_type": "video/mp4",
            "size_bytes": len(_MP4),
        },
    )
    assert init.status_code == 200, init.text
    init_body = init.json()
    upload_id = init_body["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.mp4"

    assert bucket.resumable_calls[0]["path"] == staging_path
    assert bucket.resumable_calls[0]["size"] == len(_MP4)
    assert bucket.resumable_calls[0]["origin"] == "https://sydbioedilizia.vercel.app"
    reserve.assert_awaited_once_with(UID, "upload_video", is_anonymous=False, network=None)

    # Simulate browser PUT into GCS staging
    staged = _FakeStagedBlob(_MP4)
    bucket.blobs[staging_path] = staged

    complete = await _post(
        "/api/upload/signed/complete",
        json={"session_id": PID, "upload_id": upload_id},
    )
    assert complete.status_code == 200, complete.text
    asset = complete.json()
    final_path = f"user-uploads/{PID}/{upload_id}.mp4"
    assert asset["asset_type"] == "video"
    assert asset["file_path"] == final_path
    assert asset["file_uri"] == f"gs://app-bucket/{final_path}"
    assert staged.download_calls[0]["start"] == 0
    assert staged.download_calls[0]["end"] == len(_MP4) - 1
    assert staging_path not in bucket.blobs
    assert bucket.blobs[final_path].content_disposition == 'inline; filename="soggiorno.mp4"'
    assert db.get_data("projects", PID, "private_data", f"pending_upload_{upload_id}") is None
    repo.save_file_metadata.assert_awaited_once()
    audit.assert_called_once()
    release.assert_not_awaited()

    # Duplicate /complete must be rejected cleanly
    dup = await _post("/api/upload/signed/complete", json={"session_id": PID, "upload_id": upload_id})
    assert dup.status_code == 404
    assert dup.json()["error_code"] == "UPLOAD_SESSION_NOT_FOUND"


async def test_signed_upload_pdf_sets_attachment_disposition_and_scans(ctx) -> None:
    _, bucket, _, _, release, _ = ctx
    pdf_bytes = _minimal_pdf()

    init = await _post(
        "/api/upload/signed/init",
        headers={"Origin": "https://evil.example.com"},
        json={
            "session_id": PID,
            "media_kind": "document",
            "filename": "planimetria.pdf",
            "mime_type": "application/pdf",
            "size_bytes": len(pdf_bytes),
        },
    )
    assert init.status_code == 200, init.text
    # Untrusted Origin is never forwarded to GCS resumable session
    assert bucket.resumable_calls[0]["origin"] is None
    upload_id = init.json()["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.pdf"
    bucket.blobs[staging_path] = _FakeStagedBlob(pdf_bytes)

    complete = await _post("/api/upload/signed/complete", json={"session_id": PID, "upload_id": upload_id})
    assert complete.status_code == 200, complete.text
    final_path = f"user-uploads/{PID}/{upload_id}.pdf"
    assert bucket.blobs[final_path].content_disposition == 'attachment; filename="planimetria.pdf"'
    assert staging_path not in bucket.blobs
    release.assert_not_awaited()


async def test_signed_upload_rejects_spoofed_heic_as_video_deletes_staging_and_releases_quota(ctx) -> None:
    _, bucket, repo, _, release, _ = ctx

    init = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "video",
            "filename": "fake.mp4",
            "mime_type": "video/mp4",
            "size_bytes": len(_HEIC),
        },
    )
    upload_id = init.json()["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.mp4"
    bucket.blobs[staging_path] = _FakeStagedBlob(_HEIC)

    complete = await _post("/api/upload/signed/complete", json={"session_id": PID, "upload_id": upload_id})
    assert complete.status_code == 400
    assert staging_path not in bucket.blobs
    repo.save_file_metadata.assert_not_awaited()
    release.assert_awaited_once()


async def test_signed_upload_document_rejected_keeps_quota_consumed_and_deletes_staging(ctx) -> None:
    _, bucket, _, _, release, _ = ctx
    pdf_bytes = _minimal_pdf()

    init = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "document",
            "filename": "bad.pdf",
            "mime_type": "application/pdf",
            "size_bytes": len(pdf_bytes),
        },
    )
    upload_id = init.json()["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.pdf"
    bucket.blobs[staging_path] = _FakeStagedBlob(pdf_bytes)

    with patch.object(signed_upload, "ensure_pdf_is_safe", new=AsyncMock(side_effect=DocumentRejectedError())):
        complete = await _post("/api/upload/signed/complete", json={"session_id": PID, "upload_id": upload_id})

    assert complete.status_code == 422
    assert complete.json()["error_code"] == "DOCUMENT_REJECTED"
    assert staging_path not in bucket.blobs
    release.assert_not_awaited()


async def test_signed_upload_expired_session_returns_410_and_releases_quota(ctx) -> None:
    db, bucket, _, _, release, _ = ctx
    init = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "video",
            "filename": "old.mp4",
            "mime_type": "video/mp4",
            "size_bytes": len(_MP4),
        },
    )
    upload_id = init.json()["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.mp4"
    bucket.blobs[staging_path] = _FakeStagedBlob(_MP4)
    # Expire the pending doc in FakeDb
    pending = db.get_data("projects", PID, "private_data", f"pending_upload_{upload_id}")
    db.put(
        "projects",
        PID,
        "private_data",
        f"pending_upload_{upload_id}",
        {**pending, "expires_at": utc_now() - timedelta(minutes=1)},
    )

    complete = await _post("/api/upload/signed/complete", json={"session_id": PID, "upload_id": upload_id})
    assert complete.status_code == 410
    assert complete.json()["error_code"] == "UPLOAD_SESSION_EXPIRED"
    assert staging_path not in bucket.blobs
    release.assert_awaited_once()


async def test_signed_upload_size_mismatch_rejects_and_cleans_up(ctx) -> None:
    _, bucket, _, _, release, _ = ctx
    init = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "video",
            "filename": "clip.mp4",
            "mime_type": "video/mp4",
            "size_bytes": len(_MP4),
        },
    )
    upload_id = init.json()["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.mp4"
    bucket.blobs[staging_path] = _FakeStagedBlob(_MP4 + b"\x00" * 10)  # size mismatch

    complete = await _post("/api/upload/signed/complete", json={"session_id": PID, "upload_id": upload_id})
    assert complete.status_code == 400
    assert staging_path not in bucket.blobs
    release.assert_awaited_once()


async def test_signed_upload_abort_deletes_staging_and_releases_quota_idempotently(ctx) -> None:
    _, bucket, _, _, release, _ = ctx
    init = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "video",
            "filename": "cancelled.mp4",
            "mime_type": "video/mp4",
            "size_bytes": len(_MP4),
        },
    )
    upload_id = init.json()["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.mp4"
    bucket.blobs[staging_path] = _FakeStagedBlob(_MP4)

    aborted = await _post("/api/upload/signed/abort", json={"session_id": PID, "upload_id": upload_id})
    assert aborted.status_code == 204
    assert staging_path not in bucket.blobs
    release.assert_awaited_once()

    # Second abort is idempotent (no double quota release)
    aborted_again = await _post("/api/upload/signed/abort", json={"session_id": PID, "upload_id": upload_id})
    assert aborted_again.status_code == 204
    release.assert_awaited_once()


async def test_signed_upload_init_rejects_oversized_and_bad_mime(ctx) -> None:
    _, _, _, reserve, _, _ = ctx

    big_pdf = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "document",
            "filename": "huge.pdf",
            "mime_type": "application/pdf",
            "size_bytes": MAX_DOCUMENT_SIZE + 1,
        },
    )
    assert big_pdf.status_code == 413
    assert big_pdf.json()["error_code"] == "DOCUMENT_TOO_LARGE"

    big_vid = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "video",
            "filename": "huge.mp4",
            "mime_type": "video/mp4",
            "size_bytes": MAX_VIDEO_SIZE + 1,
        },
    )
    assert big_vid.status_code == 413

    bad_mime = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "image",
            "filename": "xss.svg",
            "mime_type": "image/svg+xml",
            "size_bytes": 128,
        },
    )
    assert bad_mime.status_code == 400
    reserve.assert_not_awaited()


async def test_signed_upload_rolls_back_final_blob_when_metadata_save_returns_none(ctx) -> None:
    _, bucket, repo, _, release, _ = ctx
    repo.save_file_metadata = AsyncMock(return_value=None)  # type: ignore[method-assign]

    init = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "image",
            "filename": "bagno.png",
            "mime_type": "image/png",
            "size_bytes": len(_PNG),
        },
    )
    upload_id = init.json()["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.png"
    bucket.blobs[staging_path] = _FakeStagedBlob(_PNG)

    complete = await _post("/api/upload/signed/complete", json={"session_id": PID, "upload_id": upload_id})
    assert complete.status_code == 502
    assert complete.json()["error_code"] == "FILE_METADATA_SAVE_FAILED"
    assert f"user-uploads/{PID}/{upload_id}.png" not in bucket.blobs
    release.assert_awaited_once()


# ── Multipart upload hardening (GAP-07, GAP-10, GAP-11) ──────────────────────


async def test_multipart_image_derives_extension_from_magic_bytes_not_filename(ctx) -> None:
    _, _, repo, _, _, _ = ctx
    with (
        patch("src.api.routes.upload.reserve_quota", new=AsyncMock(return_value=QuotaReservation(QuotaDecision(True, 5, utc_now()), utc_now()))),
        patch("src.api.routes.upload.release_quota", new=AsyncMock()),
        patch("src.api.routes.upload._firebase_upload", return_value=("https://signed", "https://signed")),
    ):
        resp = await _post(
            "/api/upload/image",
            data={"session_id": PID},
            files={"file": ("exploit.html", _PNG, "image/png")},
        )

    assert resp.status_code == 200, resp.text
    assert resp.json()["file_path"].endswith(".png")
    repo.save_file_metadata.assert_awaited_once()


async def test_multipart_image_rolls_back_blob_and_quota_when_save_metadata_fails(ctx) -> None:
    _, _, repo, _, _, _ = ctx
    repo.save_file_metadata = AsyncMock(return_value=None)  # type: ignore[method-assign]
    release = AsyncMock()
    rollback = MagicMock()

    with (
        patch("src.api.routes.upload.reserve_quota", new=AsyncMock(return_value=QuotaReservation(QuotaDecision(True, 5, utc_now()), utc_now()))),
        patch("src.api.routes.upload.release_quota", new=release),
        patch("src.api.routes.upload._firebase_upload", return_value=("https://signed", "https://signed")),
        patch("src.api.routes.upload._delete_blob_best_effort", new=rollback),
    ):
        resp = await _post(
            "/api/upload/image",
            data={"session_id": PID},
            files={"file": ("photo.png", _PNG, "image/png")},
        )

    assert resp.status_code == 502
    assert resp.json()["error_code"] == "FILE_METADATA_SAVE_FAILED"
    rollback.assert_called_once()
    release.assert_awaited_once()


async def test_signed_upload_rolls_back_final_blob_if_patch_fails_after_copy_blob(ctx) -> None:
    _, bucket, repo, _, release, _ = ctx

    init = await _post(
        "/api/upload/signed/init",
        json={
            "session_id": PID,
            "media_kind": "image",
            "filename": "bagno.png",
            "mime_type": "image/png",
            "size_bytes": len(_PNG),
        },
    )
    upload_id = init.json()["upload_id"]
    staging_path = f"upload-staging/{PID}/{upload_id}.png"
    final_path = f"user-uploads/{PID}/{upload_id}.png"
    bucket.blobs[staging_path] = _FakeStagedBlob(_PNG)

    orig_copy = bucket.copy_blob

    def _copy_then_fail_patch(source, dest_bucket, new_name: str, **kwargs):
        copied = orig_copy(source, dest_bucket, new_name, **kwargs)
        copied.patch = MagicMock(side_effect=RuntimeError("transient GCS patch error"))  # type: ignore[method-assign]
        return copied

    bucket.copy_blob = _copy_then_fail_patch  # type: ignore[method-assign]

    complete = await _post("/api/upload/signed/complete", json={"session_id": PID, "upload_id": upload_id})
    assert complete.status_code == 500
    assert final_path not in bucket.blobs
    assert staging_path not in bucket.blobs
    repo.save_file_metadata.assert_not_awaited()
    release.assert_awaited_once()


async def test_upload_routes_invoke_charge_unattested(ctx) -> None:
    with (
        patch("src.api.routes.upload.charge_unattested") as charge,
        patch("src.api.routes.upload.reserve_quota", new=AsyncMock(return_value=QuotaReservation(QuotaDecision(True, 5, utc_now()), utc_now()))),
        patch("src.api.routes.upload._firebase_upload", return_value=("https://signed", "https://signed")),
    ):
        init = await _post(
            "/api/upload/signed/init",
            json={
                "session_id": PID,
                "media_kind": "video",
                "filename": "tour.mp4",
                "mime_type": "video/mp4",
                "size_bytes": len(_MP4),
            },
        )
        img = await _post(
            "/api/upload/image",
            data={"session_id": PID},
            files={"file": ("photo.png", _PNG, "image/png")},
        )

    assert init.status_code == 200, init.text
    assert img.status_code == 200, img.text
    charged_keys = [call.args[1] for call in charge.call_args_list]
    assert "src.api.routes.upload.signed_upload_init" in charged_keys
    assert "src.api.routes.upload.upload_image" in charged_keys
