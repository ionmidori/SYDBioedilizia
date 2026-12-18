"""
Unit tests for the show_project_gallery tool.
Tests cover: access control, metadata filtering, JSON response format, error handling.
"""

import json
from unittest.mock import MagicMock

import pytest
from src.core.config import settings
from src.tools.gallery import show_project_gallery
from src.tools.project_files_view import ProjectFilesView
from src.tools.project_storage import signed_url

# Mock Data
MOCK_USER_ID = "user_123"
MOCK_OTHER_USER_ID = "user_999"
MOCK_SESSION_ID = "project_abc"
MOCK_PROJECT_DATA = {"userId": MOCK_USER_ID, "title": "Test Project"}


@pytest.fixture
def mock_context_user(mocker):
    """The verified caller (ADK tool_context.user_id), passed explicitly."""
    return MOCK_USER_ID


@pytest.fixture
def mock_firebase(mocker):
    """Mock Firebase Firestore and Storage clients."""
    mock_firestore = mocker.patch("src.tools.project_storage.firestore.client")
    mock_storage = mocker.patch("src.tools.project_storage.storage.bucket")
    # One prefix in these tests; the multi-prefix listing has its own test.
    mocker.patch("src.tools.project_storage.session_storage_prefixes", return_value=("projects/x/",))
    return mock_firestore, mock_storage


def create_mock_blob(name: str, content_type: str, metadata: dict = None):
    """Helper to create a mock blob with metadata."""
    blob = MagicMock()
    blob.name = f"projects/{MOCK_SESSION_ID}/{name}"
    blob.content_type = content_type
    blob.metadata = metadata or {}
    blob.generate_signed_url.return_value = f"https://storage.googleapis.com/signed/{name}"
    return blob


def test_gallery_success_basic(mock_context_user, mock_firebase):
    """Test successful gallery retrieval with basic images."""
    mock_db, mock_bucket = mock_firebase

    # Mock Firestore: Project exists and user owns it
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = MOCK_PROJECT_DATA
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc

    # Mock Storage: Return 2 images
    blob1 = create_mock_blob("kitchen_1.jpg", "image/jpeg", {"room": "cucina"})
    blob2 = create_mock_blob("bathroom_1.png", "image/png", {"room": "bagno", "status": "approvato"})

    mock_bucket.return_value.list_blobs.return_value = [blob1, blob2]

    # Execute
    result = show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID)
    # Validate JSON structure
    data = json.loads(result)
    assert data["type"] == "gallery"
    assert data["projectId"] == MOCK_SESSION_ID
    assert len(data["items"]) == 2

    # Validate items
    item1 = data["items"][0]
    assert "kitchen_1.jpg" in item1["name"]
    # The editor needs the full object path (the name is only a label).
    assert item1["path"] == f"projects/{MOCK_SESSION_ID}/kitchen_1.jpg"
    assert item1["metadata"]["room"] == "cucina"
    assert "signed" in item1["url"]


def test_gallery_room_filtering(mock_context_user, mock_firebase):
    """Test filtering images by room metadata."""
    mock_db, mock_bucket = mock_firebase

    # Authorize
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = MOCK_PROJECT_DATA
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc

    # 3 images: 2 kitchen, 1 bathroom
    blobs = [
        create_mock_blob("kitchen_1.jpg", "image/jpeg", {"room": "cucina"}),
        create_mock_blob("kitchen_2.jpg", "image/jpeg", {"room": "cucina"}),
        create_mock_blob("bathroom.jpg", "image/jpeg", {"room": "bagno"}),
    ]
    mock_bucket.return_value.list_blobs.return_value = blobs

    # Filter for kitchen
    result = show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID, room="cucina")

    data = json.loads(result)
    assert len(data["items"]) == 2
    assert all("kitchen" in item["name"] for item in data["items"])


def test_gallery_status_filtering(mock_context_user, mock_firebase):
    """Test filtering images by status metadata."""
    mock_db, mock_bucket = mock_firebase

    # Authorize
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = MOCK_PROJECT_DATA
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc

    # 3 images: 1 approved, 2 draft
    blobs = [
        create_mock_blob("final.jpg", "image/jpeg", {"status": "approvato"}),
        create_mock_blob("draft1.jpg", "image/jpeg", {"status": "bozza"}),
        create_mock_blob("draft2.jpg", "image/jpeg", {"status": "bozza"}),
    ]
    mock_bucket.return_value.list_blobs.return_value = blobs

    # Filter for approved only
    result = show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID, status="approvato")

    data = json.loads(result)
    assert len(data["items"]) == 1
    assert data["items"][0]["name"] == "final.jpg"


def test_gallery_access_denied(mock_context_user, mock_firebase):
    """Test access control: user does not own project."""
    mock_db, _ = mock_firebase

    # Project owned by someone else
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = {"userId": MOCK_OTHER_USER_ID}
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc

    result = show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID)

    assert "Access Denied" in result


def test_gallery_project_not_found(mock_context_user, mock_firebase):
    """Test error handling: project does not exist."""
    mock_db, _ = mock_firebase

    # Non-existent project
    mock_doc = MagicMock()
    mock_doc.exists = False
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc

    result = show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID)

    assert "Project not found" in result


def test_gallery_no_images_found(mock_context_user, mock_firebase):
    """Test graceful handling when no images match filters."""
    mock_db, mock_bucket = mock_firebase

    # Authorize
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = MOCK_PROJECT_DATA
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc

    # Return no blobs
    mock_bucket.return_value.list_blobs.return_value = []

    result = show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID)

    assert "No images found" in result


def test_gallery_ignores_non_images(mock_context_user, mock_firebase):
    """Test that non-image files are filtered out."""
    mock_db, mock_bucket = mock_firebase

    # Authorize
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = MOCK_PROJECT_DATA
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc

    # Mixed content: 1 image, 1 video, 1 PDF
    blobs = [
        create_mock_blob("photo.jpg", "image/jpeg"),
        create_mock_blob("video.mp4", "video/mp4"),
        create_mock_blob("plan.pdf", "application/pdf"),
    ]
    mock_bucket.return_value.list_blobs.return_value = blobs

    result = show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID)

    data = json.loads(result)
    assert len(data["items"]) == 1
    assert data["items"][0]["name"] == "photo.jpg"


def test_gallery_max_limit(mock_context_user, mock_firebase):
    """Test that gallery respects the 12-item limit."""
    mock_db, mock_bucket = mock_firebase

    # Authorize
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = MOCK_PROJECT_DATA
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc

    # Return 20 images
    blobs = [create_mock_blob(f"photo_{i}.jpg", "image/jpeg") for i in range(20)]
    mock_bucket.return_value.list_blobs.return_value = blobs

    result = show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID)

    data = json.loads(result)
    assert len(data["items"]) == 12  # Should cap at 12


def test_gallery_unauthenticated_user(mock_firebase):
    """Test error when user is not authenticated."""
    result = show_project_gallery(MOCK_SESSION_ID, "")
    assert "not authenticated" in result


def test_gallery_includes_renders_and_backend_uploads(mocker, mock_firebase):
    """Regression: only projects/<id>/ was listed, so renders (renders/<id>/) and
    backend uploads (user-uploads/<id>/) never appeared."""
    mock_db, mock_bucket = mock_firebase
    mocker.patch(
        "src.tools.project_storage.session_storage_prefixes",
        return_value=(f"user-uploads/{MOCK_SESSION_ID}/", f"projects/{MOCK_SESSION_ID}/", f"renders/{MOCK_SESSION_ID}/"),
    )
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = MOCK_PROJECT_DATA
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc
    by_prefix = {
        f"user-uploads/{MOCK_SESSION_ID}/": [create_mock_blob("upload.jpg", "image/jpeg")],
        f"projects/{MOCK_SESSION_ID}/": [],
        f"renders/{MOCK_SESSION_ID}/": [create_mock_blob("render.png", "image/png")],
    }
    mock_bucket.return_value.list_blobs.side_effect = lambda prefix: by_prefix[prefix]

    data = json.loads(show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID))
    assert {i["name"] for i in data["items"]} == {"upload.jpg", "render.png"}


def test_gallery_owner_field_is_userid_as_stored_by_the_backend(mock_firebase):
    """Regression: the owner was read from user_id/uid, but projects store userId,
    so every owner got "Access Denied"."""
    mock_db, mock_bucket = mock_firebase
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = {"userId": MOCK_USER_ID}
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc
    mock_bucket.return_value.list_blobs.return_value = [create_mock_blob("a.jpg", "image/jpeg")]

    assert "Access Denied" not in show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID)


def _authorized(mock_db):
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = MOCK_PROJECT_DATA
    mock_db.return_value.collection.return_value.document.return_value.get.return_value = mock_doc


def test_gallery_items_carry_file_id_and_room(mock_context_user, mock_firebase, mocker):
    """Phase 138: the model passes file ids to the room tools."""
    mock_db, mock_bucket = mock_firebase
    _authorized(mock_db)
    mock_bucket.return_value.list_blobs.return_value = [
        create_mock_blob("bagno.jpg", "image/jpeg"), create_mock_blob("other.jpg", "image/jpeg"),
    ]
    view = ProjectFilesView(
        room_labels={"r_bagno": "Bagno"},
        files=[{"id": "f1", "roomId": "r_bagno", "metadata": {"storage_path": f"projects/{MOCK_SESSION_ID}/bagno.jpg"}}],
    )
    data = json.loads(show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID, view=view))
    assert [(i["id"], i["room"]) for i in data["items"]] == [("f1", "Bagno"), (None, None)]


def test_gallery_of_one_room_lists_only_its_photos_and_renders(mock_context_user, mock_firebase, mocker):
    mock_db, mock_bucket = mock_firebase
    _authorized(mock_db)
    signed = mocker.patch("src.tools.gallery.signed_url", side_effect=lambda s, p: f"https://signed/{p}")
    view = ProjectFilesView(
        room_labels={"r_bagno": "Bagno"},
        room_only=True,
        files=[
            {"id": "f1", "type": "image", "roomId": "r_bagno", "name": "a.jpg", "metadata": {"storage_path": "u/a.jpg"}},
            {"id": "v1", "type": "video", "roomId": "r_bagno", "metadata": {"storage_path": "u/v.mp4"}},
            {"id": "r1", "type": "render", "roomId": "r_bagno", "metadata": {"storage_path": "renders/r.png"}},
            {"id": "f2", "type": "image", "roomId": "r_bagno", "metadata": {}},  # no path: cannot be signed
        ],
    )
    data = json.loads(show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID, view=view))
    assert [i["id"] for i in data["items"]] == ["f1", "r1"]
    # No editor here: the room view reads Firestore, the editor patches Storage.
    assert all("path" not in i for i in data["items"])
    assert data["items"][0]["url"] == "https://signed/u/a.jpg" and data["items"][0]["room"] == "Bagno"
    mock_bucket.return_value.list_blobs.assert_not_called()
    assert signed.call_count == 2
    assert {call.args[0] for call in signed.call_args_list} == {MOCK_SESSION_ID}


def test_gallery_of_one_room_never_signs_a_file_outside_the_project(mock_context_user, mock_firebase, monkeypatch):
    """SYD-SEC-01: the path comes from a `files` document. A path of another project
    (or of another bucket folder) is never signed: the Admin SDK ignores storage.rules."""
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", "app-bucket")
    mock_db, mock_bucket = mock_firebase
    _authorized(mock_db)
    blob = mock_bucket.return_value.blob
    blob.return_value.generate_signed_url.return_value = "https://signed/own"
    own = f"user-uploads/{MOCK_SESSION_ID}/a.jpg"
    view = ProjectFilesView(
        room_labels={"r_bagno": "Bagno"},
        room_only=True,
        files=[
            {"id": "x1", "type": "image", "roomId": "r_bagno", "metadata": {"storage_path": "user-uploads/victim/a.jpg"}},
            {"id": "x2", "type": "image", "roomId": "r_bagno",
             "metadata": {"storage_path": f"user-uploads/{MOCK_SESSION_ID}/../victim/a.jpg"}},
            {"id": "x3", "type": "render", "roomId": "r_bagno", "metadata": {"storage_path": "portfolio/a.jpg"}},
            {"id": "x4", "type": "image", "roomId": "r_bagno", "metadata": {"storage_path": "gs://other-bucket/a.jpg"}},
            {"id": "f1", "type": "image", "roomId": "r_bagno", "metadata": {"storage_path": own}},
        ],
    )
    data = json.loads(show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID, view=view))
    assert [i["id"] for i in data["items"]] == ["f1"]
    blob.assert_called_once_with(own)


def test_signed_url_refuses_a_path_of_another_project(mock_firebase, monkeypatch):
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", "app-bucket")
    _, mock_bucket = mock_firebase
    assert signed_url(MOCK_SESSION_ID, "renders/victim/r.png") is None
    mock_bucket.assert_not_called()


def test_signed_url_refuses_the_project_quote_pdfs(mock_firebase, monkeypatch):
    """A quote PDF is in the project's Storage but is not media: the client gets
    it only through quote_routes, once sent (an unsent revision must stay hidden)."""
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", "app-bucket")
    _, mock_bucket = mock_firebase
    assert signed_url(MOCK_SESSION_ID, f"projects/{MOCK_SESSION_ID}/quotes/PRV-2026-0042_r2.pdf") is None
    assert signed_url(MOCK_SESSION_ID, f"projects/{MOCK_SESSION_ID}/other.png") is None
    mock_bucket.assert_not_called()


def test_signed_url_signs_every_media_prefix_of_the_project(mock_firebase, monkeypatch):
    monkeypatch.setattr(settings, "FIREBASE_STORAGE_BUCKET", "app-bucket")
    _, mock_bucket = mock_firebase
    mock_bucket.return_value.blob.return_value.generate_signed_url.return_value = "https://signed/own"
    for path in (
        f"user-uploads/{MOCK_SESSION_ID}/a.jpg",
        f"renders/{MOCK_SESSION_ID}/r.png",
        f"projects/{MOCK_SESSION_ID}/uploads/p.jpg",
    ):
        assert signed_url(MOCK_SESSION_ID, path) == "https://signed/own"


def test_gallery_of_an_empty_room(mock_context_user, mock_firebase):
    mock_db, _ = mock_firebase
    _authorized(mock_db)
    assert show_project_gallery(MOCK_SESSION_ID, MOCK_USER_ID, view=ProjectFilesView(room_only=True)) == (
        "No images found for this room"
    )
