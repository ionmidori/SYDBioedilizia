"""The photo sent to a vision model: upright, within the side asked, JPEG."""

import asyncio
import io
import struct
import threading
import time
from unittest.mock import patch

import pytest
from PIL import Image
from src.core.exceptions import ImageTooLargeError
from src.utils.vision_image import VISION_MAX_SIDE, downscale_image, prepare_vision_image

_EXIF_ORIENTATION = 0x0112


def _jpeg(width: int, height: int, orientation: int | None = None) -> bytes:
    image = Image.new("RGB", (width, height), (120, 110, 100))
    exif = Image.Exif()
    if orientation is not None:
        exif[_EXIF_ORIENTATION] = orientation
    out = io.BytesIO()
    image.save(out, format="JPEG", exif=exif)
    return out.getvalue()


def _size_and_orientation(data: bytes) -> tuple[tuple[int, int], int | None]:
    with Image.open(io.BytesIO(data)) as image:
        return image.size, image.getexif().get(_EXIF_ORIENTATION)


def test_a_small_rotated_jpeg_is_straightened():
    data, mime = downscale_image(_jpeg(800, 600, orientation=6), "image/jpeg", VISION_MAX_SIDE)

    assert mime == "image/jpeg"
    assert _size_and_orientation(data) == ((600, 800), None)


def test_a_small_upright_jpeg_keeps_its_bytes():
    photo = _jpeg(800, 600, orientation=1)

    assert downscale_image(photo, "image/jpeg", VISION_MAX_SIDE) == (photo, "image/jpeg")


def test_a_large_photo_fits_the_side():
    data, mime = downscale_image(_jpeg(4032, 3024), "image/jpeg", VISION_MAX_SIDE)

    assert mime == "image/jpeg"
    assert _size_and_orientation(data)[0] == (1536, 1152)


def test_an_unreadable_file_is_left_as_it_is():
    assert downscale_image(b"jpeg", "image/webp", VISION_MAX_SIDE) == (b"jpeg", "image/webp")


def test_a_photo_over_the_pixel_limit_is_refused():
    photo = _jpeg(20, 20)

    with patch("src.utils.image_limits.MAX_IMAGE_PIXELS", 100), pytest.raises(ImageTooLargeError):
        downscale_image(photo, "image/jpeg", VISION_MAX_SIDE)


async def test_the_async_version_uses_the_side_asked():
    data, _ = await prepare_vision_image(_jpeg(2000, 1000), "image/jpeg", max_side=768)

    assert _size_and_orientation(data)[0] == (768, 384)


class _Decodes:
    """A slow `downscale_image` that counts how many run at once."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = 0
        self.peak = 0

    def __call__(self, data: bytes, mime_type: str, max_side: int) -> tuple[bytes, str]:
        with self._lock:
            self._running += 1
            self.peak = max(self.peak, self._running)
        time.sleep(0.05)
        with self._lock:
            self._running -= 1
        return data, mime_type


def _prepare() -> asyncio.Task[tuple[bytes, str]]:
    return asyncio.create_task(prepare_vision_image(b"x", "image/png"))


async def test_photos_are_decoded_two_at_a_time():
    decodes = _Decodes()
    with patch("src.utils.vision_image.downscale_image", new=decodes):
        await asyncio.gather(*(_prepare() for _ in range(6)))

    assert decodes.peak == 2


async def test_a_cancelled_turn_does_not_free_its_decode_early():
    decodes = _Decodes()
    with patch("src.utils.vision_image.downscale_image", new=decodes):
        for _ in range(3):
            left = [_prepare(), _prepare()]
            await asyncio.sleep(0.01)
            for task in left:
                task.cancel()
            await asyncio.gather(*left, return_exceptions=True)
        await _prepare()

    assert decodes.peak == 2


def _jpeg_with_exif_tag(tag: int, kind: int, count: int, value: int) -> bytes:
    """A rotated JPEG whose EXIF also carries one badly written tag."""
    entries = sorted([(_EXIF_ORIENTATION, 3, 1, 6), (tag, kind, count, value)])
    body = b"".join(struct.pack("<HHII", *entry) for entry in entries)
    head = b"Exif\0\0II*\0" + struct.pack("<IH", 8, len(entries))
    out = io.BytesIO()
    Image.new("RGB", (16, 8)).save(out, format="JPEG", exif=head + body + bytes(4) + bytes(range(1, 200)))
    return out.getvalue()


@pytest.mark.parametrize(
    ("tag", "kind", "count", "value"),
    [
        (291, 2, 4, 80),  # struct.error
        (529, 2, 1, 5),  # TypeError
        (315, 10, 1, 0),  # AttributeError
        (262, 12, 2, 80),  # KeyError
        (45579, 12, 2, 8),  # OverflowError
    ],
)
def test_a_photo_with_broken_exif_is_left_as_it_is(tag: int, kind: int, count: int, value: int):
    photo = _jpeg_with_exif_tag(tag, kind, count, value)

    assert downscale_image(photo, "image/jpeg", VISION_MAX_SIDE) == (photo, "image/jpeg")


def test_a_transparent_photo_goes_on_white_without_copies_of_it(monkeypatch: pytest.MonkeyPatch):
    """A 50 MP RGBA photo takes about 200 MB: each full-size copy adds as much."""
    size = (400, 300)
    source = io.BytesIO()
    Image.new("RGBA", size, (255, 0, 0, 0)).save(source, format="PNG")
    copies: list[str] = []
    for name in ("copy", "getchannel", "split"):
        real = getattr(Image.Image, name)

        def spy(image: Image.Image, *args: object, _real=real, _name=name):
            if image.size == size:
                copies.append(_name)
            return _real(image, *args)

        monkeypatch.setattr(Image.Image, name, spy)

    data, mime = downscale_image(source.getvalue(), "image/png", VISION_MAX_SIDE)

    assert copies == []
    with Image.open(io.BytesIO(data)) as result:
        assert (mime, result.getpixel((0, 0))) == ("image/jpeg", (255, 255, 255))
