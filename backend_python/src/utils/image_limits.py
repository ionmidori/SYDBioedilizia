"""The size limit of a photo, checked on its header before any decoding."""
from __future__ import annotations

import io

from PIL import Image
from src.core.exceptions import ImageTooLargeError
from src.core.media_policy import MAX_IMAGE_PIXELS


def open_image(data: bytes) -> Image.Image:
    """`Image.open` (which reads the header only) for a photo within MAX_IMAGE_PIXELS.

    Raises ImageTooLargeError over the limit, and Pillow's own errors for a file it cannot read.
    """
    try:
        image = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as exc:  # Pillow's own limit, far above ours
        raise ImageTooLargeError() from exc
    if image.width * image.height > MAX_IMAGE_PIXELS:
        image.close()
        raise ImageTooLargeError()
    return image


def ensure_image_within_limit(data: bytes) -> None:
    """Refuse a photo over the limit; one Pillow cannot read is left to the other checks."""
    try:
        open_image(data).close()
    except (OSError, ValueError, SyntaxError, EOFError):
        return
