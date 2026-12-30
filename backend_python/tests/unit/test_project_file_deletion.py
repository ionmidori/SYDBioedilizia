"""Unit tests for verified GCS-first project file deletion and POST /files deprecation (PR-4)."""
from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from google.api_core.exceptions import InternalServerError, NotFound
from httpx import ASGITransport, AsyncClient
from main import app
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.db import transactions
from src.db.projects import media as project_media
from src.repositories import room_repository
from src.schemas.internal import UserSession
from src.schemas.room import PhotoEstimate, RoomMeasurements, RoomSchema
from src.services import project_file_deletion
from src.services.project_file_deletion import deletable_project_blob_path
from tests.unit.firestore_fakes import FakeDb, run_fake_transaction

PID = "proj_del_1"
T0 = datetime(2026, 12, 1, tzinfo=UTC)
BUCKET = "test-bucket.firebasestorage.app"


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeDb, MagicMock]:
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", BUCKET)
    monkeypatch.setattr(transactions, "run_transaction", run_fake_transaction)
    app.dependency_overrides[verify_token] = lambda: UserSession(uid="owner-uid", is_authenticated=True)

    fake_db = FakeDb()
    fake_db.put("projects", PID, {"userId": "owner-uid", "thumbnailUrl": "https://signed-a", "originalImageUrl": "https://signed-orig"})
    fake_db.put("sessions", PID, {"userId": "owner-uid", "thumbnailUrl": "https://signed-a", "originalImageUrl": "https://signed-orig"})
    fake_db.put("projects", "foreign", {"userId": "other-uid"})

    fake_bucket = MagicMock()
    with (
        patch("src.api.routes.projects_router.get_async_firestore_client", return_value=fake_db),
        patch("src.api.routes.projects_router.emit_audit_event"),
        patch.object(room_repository, "get_async_firestore_client", return_value=fake_db),
        patch.object(project_media, "get_async_firestore_client", return_value=fake_db),
        patch.object(project_file_deletion.fb_storage, "bucket", return_value=fake_bucket),
    ):
        yield fake_db, fake_bucket

    app.dependency_overrides.clear()


async def _call(method: str, url: str, **kwargs):
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, url, **kwargs)


# ── Path validation / anti-IDOR / anti-traversal matrix ──────────────────────


@pytest.mark.parametrize(
    ("file_data", "expected"),
    [
        ({"metadata": {"storage_path": f"user-uploads/{PID}/a.jpg"}}, f"user-uploads/{PID}/a.jpg"),
        ({"metadata": {"storage_path": f"projects/{PID}/uploads/legacy.png"}}, f"projects/{PID}/uploads/legacy.png"),
        ({"metadata": {"storage_path": f"renders/{PID}/r1.png"}}, f"renders/{PID}/r1.png"),
        (
            {"url": f"https://storage.googleapis.com/{BUCKET}/projects/{PID}/uploads/old.jpg?X-Goog-Signature=sig"},
            f"projects/{PID}/uploads/old.jpg",
        ),
        (
            {"url": f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/projects%2F{PID}%2Fuploads%2Fold.jpg?alt=media&token=t"},
            f"projects/{PID}/uploads/old.jpg",
        ),
    ],
)
def test_deletable_project_blob_path_accepts_owned_media(
    monkeypatch: pytest.MonkeyPatch, file_data: dict, expected: str
) -> None:
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", BUCKET)
    assert deletable_project_blob_path(PID, file_data) == expected


@pytest.mark.parametrize(
    "file_data",
    [
        {"metadata": {"storage_path": f"user-uploads/{PID}/../victim/a.jpg"}},
        {"metadata": {"storage_path": f"user-uploads/{PID}/%2e%2e/victim/a.jpg"}},
        {"metadata": {"storage_path": f"user-uploads/{PID}\\..\\victim\\a.jpg"}},
        {"metadata": {"storage_path": f"user-uploads/{PID}//a.jpg"}},
        {"metadata": {"storage_path": f"user-uploads/{PID}/a\x00.jpg"}},
        {"metadata": {"storage_path": f"/user-uploads/{PID}/a.jpg"}},
        {"metadata": {"storage_path": f"user-uploads/{PID}/"}},
        {"metadata": {"storage_path": f"projects/{PID}2/uploads/a.jpg"}},
        {"metadata": {"storage_path": f"projects/{PID}/quotes/PRV-2026-0001.pdf"}},
        {"metadata": {"storage_path": f"projects/{PID}/quote.pdf"}},
        {"metadata": {"storage_path": "portfolio/hero.webp"}},
        {"metadata": {"storage_path": "users/owner-uid/avatar.webp"}},
        {"metadata": {"storage_path": f"upload-staging/{PID}/tmp.mp4"}},
        {"metadata": {"storage_path": "user-uploads/other_proj/a.jpg"}},
        {"url": f"https://storage.googleapis.com/other-bucket/user-uploads/{PID}/a.jpg"},
        {"url": f"https://storage.googleapis.com/{BUCKET}/projects/{PID}/uploads/%252e%252e/victim/a.jpg"},
        {"url": "https://evil.example.com/user-uploads/proj_del_1/a.jpg"},
    ],
)
def test_deletable_project_blob_path_rejects_unsafe_paths(
    monkeypatch: pytest.MonkeyPatch, file_data: dict
) -> None:
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", BUCKET)
    assert deletable_project_blob_path(PID, file_data) is None


# ── DELETE /api/projects/{id}/files/{file_id} ────────────────────────────────


async def test_delete_file_deletes_gcs_blob_first_clears_room_refs_and_resets_cover(env) -> None:
    db, bucket = env
    room = RoomSchema(
        room_id="bagno1",
        label="Bagno",
        room_type="bagno",
        reference_photo_id="f1",
        created_at=T0,
        updated_at=T0,
    )
    db.put("projects", PID, "rooms", "bagno1", room.model_dump())
    db.put(
        "projects", PID, "private_data", "room_bagno1",
        {
            "doc_type": "room",
            "photo_estimate": PhotoEstimate(
                source_hash="a" * 64,
                reference_hash="b" * 64,
                measurements=RoomMeasurements(
                    room_type="bagno",
                    estimated_floor_mq=6.0,
                    estimated_walls_mq=24.0,
                    estimated_ceiling_mq=6.0,
                    estimated_perimeter_ml=10.0,
                ),
                at=T0,
            ).model_dump(),
        },
    )
    db.put(
        "projects", PID, "files", "f1",
        {
            "type": "image",
            "roomId": "bagno1",
            "url": "https://signed-a",
            "uploadedAt": T0,
            "metadata": {"storage_path": f"user-uploads/{PID}/f1.jpg"},
        },
    )

    resp = await _call("DELETE", f"/api/projects/{PID}/files/f1")

    assert resp.status_code == 200, resp.text
    bucket.blob.assert_called_once_with(f"user-uploads/{PID}/f1.jpg")
    bucket.blob.return_value.delete.assert_called_once()
    assert db.get_data("projects", PID, "files", "f1") is None
    assert db.get_data("projects", PID, "rooms", "bagno1")["reference_photo_id"] is None
    assert db.get_data("projects", PID, "private_data", "room_bagno1")["photo_estimate"] is None
    assert db.get_data("sessions", PID)["thumbnailUrl"] is None
    assert db.get_data("sessions", PID)["originalImageUrl"] is None
    assert db.get_data("projects", PID)["thumbnailUrl"] is None


async def test_delete_file_is_idempotent_when_blob_already_missing(env) -> None:
    db, bucket = env
    bucket.blob.return_value.delete.side_effect = NotFound("gone")
    db.put(
        "projects", PID, "files", "f_gone",
        {
            "type": "document",
            "url": "https://signed-doc",
            "uploadedAt": T0,
            "metadata": {"storage_path": f"projects/{PID}/uploads/f_gone.pdf"},
        },
    )

    resp = await _call("DELETE", f"/api/projects/{PID}/files/f_gone")

    assert resp.status_code == 200, resp.text
    assert db.get_data("projects", PID, "files", "f_gone") is None


async def test_delete_file_fails_closed_without_deleting_firestore_on_gcs_outage(env) -> None:
    db, bucket = env
    bucket.blob.return_value.delete.side_effect = InternalServerError("storage down")
    db.put(
        "projects", PID, "files", "f_err",
        {
            "type": "image",
            "url": "https://signed-a",
            "uploadedAt": T0,
            "metadata": {"storage_path": f"user-uploads/{PID}/f_err.jpg"},
        },
    )

    resp = await _call("DELETE", f"/api/projects/{PID}/files/f_err")

    assert resp.status_code == 502, resp.text
    assert resp.json()["error_code"] == "STORAGE_DELETE_FAILED"
    # Firestore metadata kept intact so the user can retry and no blob is orphaned.
    assert db.get_data("projects", PID, "files", "f_err") is not None


async def test_delete_file_rejects_foreign_project_and_missing_file(env) -> None:
    db, bucket = env
    db.put("projects", "foreign", "files", "f1", {"type": "image", "metadata": {"storage_path": "user-uploads/foreign/f1.jpg"}})

    forbidden = await _call("DELETE", "/api/projects/foreign/files/f1")
    missing = await _call("DELETE", f"/api/projects/{PID}/files/does-not-exist")
    reserved = await _call("DELETE", f"/api/projects/{PID}/files/__reserved__")

    assert forbidden.status_code == 403
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "FILE_NOT_FOUND"
    assert reserved.status_code == 422
    bucket.blob.assert_not_called()


# ── POST /api/projects/{id}/files deprecation (D3) ───────────────────────────


async def test_post_project_files_returns_410_gone(env) -> None:
    resp = await _call(
        "POST",
        f"/api/projects/{PID}/files",
        json={"file_id": "f1", "url": "https://evil.example/x.jpg", "name": "x.jpg", "type": "image", "size": 10},
    )

    assert resp.status_code == 410, resp.text
    assert resp.json()["error_code"] == "ENDPOINT_DEPRECATED"
