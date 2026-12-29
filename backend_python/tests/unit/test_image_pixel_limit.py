"""One limit on the size in pixels of a photo: at the upload, before the render, in the Architect.

The photos only declare their size in the header: nothing that big is ever in memory.
"""
from __future__ import annotations

import io
import struct
import zlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from main import app
from PIL import Image, UnidentifiedImageError
from src.auth.jwt_handler import verify_token
from src.core.exceptions import ImageTooLargeError
from src.core.media_policy import MAX_IMAGE_PIXELS
from src.schemas.internal import UserSession
from src.services import portfolio_images
from src.tools.generate_render import generate_render_wrapper
from src.tools.quota import QuotaDecision, QuotaReservation
from src.utils.datetime_utils import utc_now
from src.utils.image_limits import open_image
from src.utils.render_image import prepare_render_source
from src.utils.vision_image import downscale_image


def _png(width: int, height: int) -> bytes:
    """A PNG whose header declares width x height, with no pixels behind it."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


# Just over the limit, and over the size at which Pillow itself refuses to open the file.
TOO_LARGE = [(MAX_IMAGE_PIXELS // 5000 + 1, 5000), (30_000, 30_000)]


def _ico(png: bytes) -> bytes:
    """An icon declaring 16x16 around a PNG of any size: Pillow decodes it while opening."""
    return struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(png), 22) + png


def test_a_format_the_app_does_not_take_is_not_decoded() -> None:
    icon = _ico(_png(16, 16))

    with patch.object(Image.Image, "load", side_effect=AssertionError("decoded")):
        with pytest.raises(UnidentifiedImageError):
            open_image(icon)

    assert downscale_image(icon, "image/png", 1536) == (icon, "image/png")


@pytest.mark.parametrize("fmt", ["JPEG", "MPO", "PNG", "GIF", "WEBP"])
def test_the_formats_of_the_app_are_opened(fmt: str) -> None:
    frame, out = Image.new("RGB", (20, 10)), io.BytesIO()
    extra = {"save_all": True, "append_images": [frame.copy()]} if fmt == "MPO" else {}
    frame.save(out, format=fmt, **extra)

    with open_image(out.getvalue()) as image:
        assert image.size == (20, 10)


@pytest.mark.parametrize("size", TOO_LARGE)
def test_render_source_over_the_limit_is_refused_before_decoding(size: tuple[int, int]) -> None:
    with patch.object(Image.Image, "load", side_effect=AssertionError("decoded")), pytest.raises(ImageTooLargeError):
        prepare_render_source(_png(*size), "image/png")


@pytest.mark.parametrize("size", TOO_LARGE)
def test_architect_over_the_limit_is_refused_before_decoding(size: tuple[int, int]) -> None:
    with patch.object(Image.Image, "load", side_effect=AssertionError("decoded")), pytest.raises(ImageTooLargeError):
        downscale_image(_png(*size), "image/png", 1024)


def test_the_portfolio_uses_the_same_limit() -> None:
    assert portfolio_images.MAX_PIXELS == MAX_IMAGE_PIXELS


@pytest.mark.parametrize("size", TOO_LARGE)
async def test_render_stops_with_a_message_and_no_image(size: tuple[int, int]) -> None:
    architect, i2i, t2i = AsyncMock(), AsyncMock(), AsyncMock()
    with (
        patch("src.tools.generate_render.download_image_smart", AsyncMock(return_value=(_png(*size), "image/png"))),
        patch("src.tools.generate_render.generate_architectural_prompt", architect),
        patch("src.tools.generate_render.generate_image_i2i", i2i),
        patch("src.tools.generate_render.generate_image_t2i", t2i),
    ):
        out = await generate_render_wrapper(
            prompt="p", room_type="bagno", style="moderno", session_id="s1", mode="modification",
            source_image_url="https://storage.googleapis.com/b/user-uploads/s1/a.png",
        )

    # No `image_generated`: the caller gives the quota use back.
    assert out == {"status": "error", "error": ImageTooLargeError.message}
    for model in (architect, i2i, t2i):
        model.assert_not_awaited()


@pytest.fixture()
def _auth(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    app.dependency_overrides[verify_token] = lambda: UserSession(uid="owner-uid", is_authenticated=True)
    yield
    app.dependency_overrides.clear()


async def _upload(photo: bytes) -> tuple[int, dict, AsyncMock, MagicMock]:
    reservation = QuotaReservation(QuotaDecision(True, 1, utc_now()), utc_now())
    release = AsyncMock()
    store = MagicMock(return_value=("https://signed", "https://signed"))
    repo = MagicMock(assert_session_access=AsyncMock(), save_file_metadata=AsyncMock())
    with (
        patch("src.api.routes.upload.get_conversation_repository", return_value=repo),
        patch("src.api.routes.upload.reserve_quota", AsyncMock(return_value=reservation)),
        patch("src.api.routes.upload.release_quota", release),
        patch("src.api.routes.upload._firebase_upload", store),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/upload/image", data={"session_id": "sess-1"}, files={"file": ("a.png", photo, "image/png")}
            )
    return resp.status_code, resp.json(), release, store


@pytest.mark.usefixtures("_auth")
@pytest.mark.parametrize("size", TOO_LARGE)
async def test_upload_over_the_limit_is_refused_and_gives_the_quota_back(size: tuple[int, int]) -> None:
    status, body, release, store = await _upload(_png(*size))

    assert status == 413
    assert body["error_code"] == "IMAGE_TOO_LARGE"
    assert "50 megapixel" in body["message"]
    release.assert_awaited_once()
    store.assert_not_called()


@pytest.mark.usefixtures("_auth")
@pytest.mark.parametrize("size", [(4032, 3024), (5712, 4284), (8064, 6048), (8192, 6144), (2048, 1536)])
async def test_phone_photos_are_stored(size: tuple[int, int]) -> None:
    """12, 24, 48 and 50 megapixels, and the size the chat reduces a photo to before sending it."""
    status, _, release, store = await _upload(_png(*size))

    assert status == 200
    release.assert_not_awaited()
    store.assert_called_once()


def test_a_real_photo_is_still_prepared() -> None:
    buf = io.BytesIO()
    Image.new("RGB", (4032, 3024), (120, 90, 60)).save(buf, format="JPEG")
    assert prepare_render_source(buf.getvalue(), "image/jpeg").aspect_ratio == "4:3"
