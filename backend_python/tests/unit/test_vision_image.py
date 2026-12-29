"""The photo sent to a vision model: upright, within the side asked, JPEG."""

import asyncio
import io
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


async def test_photos_are_decoded_two_at_a_time():
    lock, running, peak = threading.Lock(), 0, 0

    def _slow(data: bytes, mime_type: str, max_side: int) -> tuple[bytes, str]:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return data, mime_type

    with patch("src.utils.vision_image.downscale_image", new=_slow):
        await asyncio.gather(*(prepare_vision_image(b"x", "image/png") for _ in range(6)))

    assert peak == 2
