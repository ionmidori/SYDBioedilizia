"""One chat turn cannot fill the instance's memory with its media.

Every media of a turn is held in memory until the model call: the request
accepts a few of them, each stored file is read once, and all together they
stay under a byte limit checked before the download.
"""
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.genai import types
from main import ChatRequest
from PIL import Image
from pydantic import ValidationError
from src.adk import adk_orchestrator

SESSION = "sess-1"
BUCKET = "app-bucket"
_LIMIT = "src.adk.adk_orchestrator.MAX_TURN_MEDIA_BYTES"


# ── Number of media ──────────────────────────────────────────────────────────

def _body(field: str, count: int) -> dict:
    return {
        "sessionId": SESSION,
        "messages": [{"role": "user", "content": "ciao"}],
        field: [f"user-uploads/{SESSION}/{i}.jpg" for i in range(count)],
    }


@pytest.mark.parametrize("field", ["mediaUrls", "imageUrls", "videoFileUris"])
def test_a_turn_with_too_many_media_is_refused(field):
    with pytest.raises(ValidationError) as refused:
        ChatRequest.model_validate(_body(field, 11))
    assert {e["type"] for e in refused.value.errors()} == {"too_long"}


@pytest.mark.parametrize("field", ["mediaUrls", "imageUrls", "videoFileUris"])
def test_ten_media_are_accepted(field):
    ChatRequest.model_validate(_body(field, 10))


# ── Part of a video to watch ──────────────────────────────────────────────────

def _clip_body(*clips: dict) -> dict:
    return {"sessionId": SESSION, "messages": [{"role": "user", "content": "ciao"}], "videoClips": list(clips)}


def _clip(start: float = 0, end: float = 10) -> dict:
    return {"fileUri": f"gs://{BUCKET}/user-uploads/{SESSION}/a.mp4", "startSeconds": start, "endSeconds": end}


def test_the_part_of_a_video_is_read_from_the_request():
    [clip] = ChatRequest.model_validate(_clip_body(_clip(2.5, 7))).video_clips or []
    assert (clip.file_uri, clip.start_seconds, clip.end_seconds) == (_clip()["fileUri"], 2.5, 7)


@pytest.mark.parametrize(
    ("start", "end"), [(-1, 5), (5, 5), (9, 3), (float("nan"), 5), (0, float("inf")), (0, 10**9)],
)
def test_a_part_that_makes_no_sense_is_refused(start, end):
    with pytest.raises(ValidationError):
        ChatRequest.model_validate(_clip_body(_clip(start, end)))


def test_a_turn_with_too_many_parts_is_refused():
    with pytest.raises(ValidationError):
        ChatRequest.model_validate(_clip_body(*[_clip()] * 11))


# ── What is read from Storage ────────────────────────────────────────────────

class _Bucket:
    """The app bucket: objects by path, and the paths whose bytes were read.

    A file is given by its bytes, or by its size alone (unreadable as a photo).
    """

    def __init__(self, files: dict[str, int] | dict[str, bytes]):
        self._files = {
            path: f if isinstance(f, bytes) else b"\xff\xd8\xff".ljust(f, b"0") for path, f in files.items()
        }
        self.read: list[str] = []

    def get_blob(self, path: str) -> MagicMock | None:
        if path not in self._files:
            return None
        blob = MagicMock(size=len(self._files[path]), content_type="image/jpeg")

        def _download(**_options: object) -> bytes:
            self.read.append(path)
            return self._files[path]

        blob.download_as_bytes.side_effect = _download
        return blob


async def _no_events():
    for event in ():
        yield event


async def _turn_parts(bucket: _Bucket, media_urls: list[str], media_types: list[str] | None = None) -> list[types.Part]:
    """The parts the model receives for a turn with these media."""
    orch = adk_orchestrator.ADKOrchestrator.__new__(adk_orchestrator.ADKOrchestrator)
    orch.runner = MagicMock()
    orch.runner.run_async = MagicMock(return_value=_no_events())
    rooms = AsyncMock()
    rooms.list_rooms = AsyncMock(return_value=[])
    rooms.find_file_by_storage_path = AsyncMock(return_value=None)
    sessions = AsyncMock()
    sessions.get_session = AsyncMock(return_value=MagicMock())
    request = MagicMock(
        session_id=SESSION, messages=[MagicMock(content="ecco le foto")], media_urls=media_urls,
        media_types=media_types or [], video_file_uris=[], room_id=None,
    )
    storage = MagicMock()
    storage.bucket.return_value = bucket
    with patch.object(adk_orchestrator, "read_quote_status", new=AsyncMock(return_value=None)), \
         patch.object(adk_orchestrator, "get_room_repository", return_value=rooms), \
         patch.object(adk_orchestrator, "get_conversation_repository", return_value=AsyncMock()), \
         patch.object(adk_orchestrator, "get_session_service", return_value=sessions), \
         patch.object(adk_orchestrator, "get_async_firestore_client"), \
         patch("src.utils.download.settings.FIREBASE_STORAGE_BUCKET", BUCKET), \
         patch("src.utils.download.storage", storage):
        user = MagicMock(uid="uid-1", is_guest=False)
        _ = [chunk async for chunk in orch._stream_events(request, user, assistant_msg_id="a1")]
    return orch.runner.run_async.call_args.kwargs["new_message"].parts


def _media(parts: list[types.Part]) -> list[types.Part]:
    return [p for p in parts if p.inline_data]


async def test_the_same_file_is_read_once_whatever_the_form_of_its_reference():
    path = f"user-uploads/{SESSION}/a.jpg"
    bucket = _Bucket({path: 10})
    parts = await _turn_parts(bucket, [
        path,
        f"gs://{BUCKET}/{path}",
        f"https://storage.googleapis.com/{BUCKET}/{path}?X-Goog-Signature=one",
        f"https://storage.googleapis.com/{BUCKET}/{path}?X-Goog-Signature=two",
    ])
    assert bucket.read == [path]
    assert len(_media(parts)) == 1


async def test_a_dropped_duplicate_does_not_shift_the_mime_hints():
    first, second = f"user-uploads/{SESSION}/a.jpg", f"user-uploads/{SESSION}/b.png"
    parts = await _turn_parts(
        _Bucket({first: 10, second: 10}), [first, first, second], ["image/jpeg", "image/jpeg", "image/png"],
    )
    assert [p.inline_data.mime_type for p in _media(parts)] == ["image/jpeg", "image/png"]


async def test_media_over_the_turn_limit_are_never_downloaded():
    paths = [f"user-uploads/{SESSION}/{i}.jpg" for i in range(4)]
    bucket = _Bucket(dict.fromkeys(paths, 40))
    with patch(_LIMIT, 100):
        parts = await _turn_parts(bucket, paths)
    assert len(bucket.read) == 2  # 80 bytes: a third file would pass 100
    assert len(_media(parts)) == 2


async def test_the_model_is_told_of_the_media_left_out():
    path = f"user-uploads/{SESSION}/big.jpg"
    with patch(_LIMIT, 100):
        parts = await _turn_parts(_Bucket({path: 101}), [path])
    assert not _media(parts)
    assert any(p.text and "[File non letto" in p.text for p in parts)


async def test_media_that_fill_the_limit_exactly_are_read():
    paths = [f"user-uploads/{SESSION}/{i}.jpg" for i in range(2)]
    with patch(_LIMIT, 100):
        parts = await _turn_parts(_Bucket(dict.fromkeys(paths, 50)), paths)
    assert len(_media(parts)) == 2


# ── Weight of a photo ────────────────────────────────────────────────────────

def _image(width: int, height: int, fmt: str = "JPEG") -> bytes:
    out = BytesIO()
    Image.new("RGB", (width, height), (180, 170, 160)).save(out, format=fmt)
    return out.getvalue()


async def test_a_chat_photo_is_reduced():
    path = f"user-uploads/{SESSION}/a.png"
    [media] = _media(await _turn_parts(_Bucket({path: _image(3000, 2000, "PNG")}), [path], ["image/png"]))
    assert media.inline_data.mime_type == "image/jpeg"
    assert Image.open(BytesIO(media.inline_data.data)).size == (1536, 1024)


async def test_a_pdf_is_not_touched():
    path = f"user-uploads/{SESSION}/a.pdf"
    pdf = b"%PDF-1.7\n%%EOF"
    with patch.object(adk_orchestrator, "ensure_pdf_is_safe", new=AsyncMock(return_value=[pdf])):
        [media] = _media(await _turn_parts(_Bucket({path: pdf}), [path], ["application/pdf"]))
    assert (media.inline_data.mime_type, media.inline_data.data) == ("application/pdf", pdf)


async def test_a_photo_over_the_pixel_limit_is_told_to_the_client():
    path = f"user-uploads/{SESSION}/a.jpg"
    with patch("src.utils.image_limits.MAX_IMAGE_PIXELS", 100):
        parts = await _turn_parts(_Bucket({path: _image(20, 20)}), [path])
    assert not _media(parts)
    label, note = parts[-2:]
    assert label.text and label.text.strip().startswith("[Foto")
    assert note.text and "megapixel" in note.text
