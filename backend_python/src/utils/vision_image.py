"""A photo ready for a vision model: upright, within a side, JPEG.

``downscale_image`` is synchronous (Pillow): async code uses ``prepare_vision_image``.
"""

import asyncio
import io
import logging
import struct
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageOps
from src.utils.image_limits import open_image

logger = logging.getLogger(__name__)

# Gemini 3 counts image tokens by media resolution, not by pixels: the side is for
# weight, memory and time, and keeps tile joints and writings readable.
VISION_MAX_SIDE = 1536

_EXIF_ORIENTATION = 0x0112
_JPEG_QUALITY = 82
# What Pillow raises on a damaged file, or on damaged EXIF while turning the photo.
_UNREADABLE = (
    OSError, ValueError, SyntaxError, EOFError, TypeError, AttributeError, KeyError, OverflowError, struct.error
)
# A large PNG takes about 200 MB while decoded, twice that when transparent, and a chat turn carries up to ten photos:
# two workers of their own, so a cancelled turn cannot start more while they still work.
_decoders = ThreadPoolExecutor(max_workers=2, thread_name_prefix="vision-decode")


def _rgb_on_white(image: Image.Image) -> Image.Image:
    """``image`` as RGB, its transparent pixels on white."""
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        # No copy of an RGBA photo: at 50 MP each one is another 200 MB.
        rgba = image if image.mode == "RGBA" else image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba)
        return background
    return image if image.mode == "RGB" else image.convert("RGB")


def downscale_image(data: bytes, mime_type: str, max_side: int) -> tuple[bytes, str]:
    """``data`` upright and within ``max_side``, as JPEG.

    A JPEG that already is comes back as it is, and so does a file Pillow cannot
    read. Raises ImageTooLargeError over MAX_IMAGE_PIXELS, before decoding.
    """
    try:
        with open_image(data) as raw:
            orientation = raw.getexif().get(_EXIF_ORIENTATION, 1)
            if mime_type == "image/jpeg" and orientation == 1 and max(raw.size) <= max_side:
                return data, mime_type
            # A large JPEG is decoded already reduced: less time and memory.
            raw.draft(None, (max_side, max_side))
            ImageOps.exif_transpose(raw, in_place=True)
            image = _rgb_on_white(raw)
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.save(out, format="JPEG", quality=_JPEG_QUALITY, optimize=True)
            return out.getvalue(), "image/jpeg"
    except _UNREADABLE as exc:
        logger.warning("[VisionImage] Photo sent as it is", extra={"error_type": type(exc).__name__})
        return data, mime_type


async def prepare_vision_image(
    data: bytes, mime_type: str, max_side: int = VISION_MAX_SIDE
) -> tuple[bytes, str]:
    """``downscale_image`` off the event loop, two photos at a time."""
    return await asyncio.get_running_loop().run_in_executor(_decoders, downscale_image, data, mime_type, max_side)
