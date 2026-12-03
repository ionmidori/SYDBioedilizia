"""Foto sorgente del render: proporzioni, orientamento e dimensione (audit F-04)."""

import io
from unittest.mock import patch

import pytest
from PIL import Image
from src.utils.render_image import (
    FALLBACK_ASPECT_RATIO,
    MAX_RENDER_SOURCE_SIDE,
    nearest_aspect_ratio,
    prepare_render_source,
)


def _image_bytes(width: int, height: int, fmt: str = "JPEG", exif: Image.Exif | None = None) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), (120, 90, 60))
    if exif is not None:
        img.save(buf, format=fmt, exif=exif)
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (1600, 1200, "4:3"),
        (1920, 1080, "16:9"),
        (1200, 1600, "3:4"),
        (1080, 1920, "9:16"),
        (1000, 1000, "1:1"),
        (1500, 1000, "4:3"),
    ],
)
def test_landscape_photo_is_4_3(width: int, height: int, expected: str) -> None:
    assert nearest_aspect_ratio(width, height) == expected


def test_large_photo_is_downscaled_to_1536() -> None:
    source = prepare_render_source(_image_bytes(4000, 3000), "image/jpeg")

    with Image.open(io.BytesIO(source.data)) as out:
        assert max(out.size) == MAX_RENDER_SOURCE_SIDE
    assert source.mime_type == "image/jpeg"
    assert source.aspect_ratio == "4:3"


def test_small_photo_bytes_untouched() -> None:
    data = _image_bytes(800, 600, fmt="PNG")

    source = prepare_render_source(data, "image/png")

    assert source.data == data
    assert source.mime_type == "image/png"
    assert source.aspect_ratio == "4:3"


def test_exif_rotated_portrait_is_portrait() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: ruotata di 90° (foto da telefono in verticale)

    source = prepare_render_source(_image_bytes(1200, 900, exif=exif), "image/jpeg")

    assert source.aspect_ratio == "3:4"
    assert source.mime_type == "image/jpeg"
    with Image.open(io.BytesIO(source.data)) as out:
        assert out.size == (900, 1200)


def test_unreadable_bytes_fall_back() -> None:
    source = prepare_render_source(b"not an image", "image/jpeg")

    assert source.data == b"not an image"
    assert source.mime_type == "image/jpeg"
    assert source.aspect_ratio == FALLBACK_ASPECT_RATIO


def test_decompression_bomb_falls_back() -> None:
    """A photo declaring a huge size (Pillow's DecompressionBombError) still renders
    from the original bytes, like any photo Pillow cannot read."""
    data = _image_bytes(200, 200, fmt="PNG")
    with patch.object(Image, "MAX_IMAGE_PIXELS", 100):
        source = prepare_render_source(data, "image/png")

    assert source.data == data
    assert source.aspect_ratio == FALLBACK_ASPECT_RATIO
