"""Foto sorgente del render: orientamento, dimensione e proporzioni (audit F-04).

Funzioni sincrone (Pillow): nei percorsi async vanno chiamate con
``asyncio.to_thread``.
"""

import io
import logging
import math
from dataclasses import dataclass

from PIL import ImageOps, UnidentifiedImageError
from src.utils.image_limits import open_image

logger = logging.getLogger(__name__)

# Proporzioni che il modello immagine accetta per il render.
RENDER_ASPECT_RATIOS: tuple[str, ...] = ("1:1", "4:3", "3:4", "16:9", "9:16")
FALLBACK_ASPECT_RATIO = "9:16"
MAX_RENDER_SOURCE_SIDE = 1536

_EXIF_ORIENTATION = 0x0112
_JPEG_QUALITY = 90


@dataclass(frozen=True)
class RenderSource:
    """Foto pronta per Architect e per la generazione da foto."""

    data: bytes
    mime_type: str
    aspect_ratio: str


def _ratio_value(ratio: str) -> float:
    width, height = ratio.split(":")
    return int(width) / int(height)


def nearest_aspect_ratio(width: int, height: int) -> str:
    """La proporzione ammessa più vicina a ``width`` × ``height``."""
    if width <= 0 or height <= 0:
        return FALLBACK_ASPECT_RATIO
    target = math.log(width / height)
    return min(
        RENDER_ASPECT_RATIOS,
        key=lambda ratio: abs(target - math.log(_ratio_value(ratio))),
    )


def prepare_render_source(data: bytes, mime_type: str) -> RenderSource:
    """Raddrizza la foto (EXIF), la riduce a ``MAX_RENDER_SOURCE_SIDE`` e ne calcola le proporzioni.

    Ricodifica in JPEG solo se la foto va ruotata o ridotta; altrimenti tiene
    byte e mime originali. Se Pillow non apre la foto, il render parte lo
    stesso con i byte originali e ``FALLBACK_ASPECT_RATIO``. Una foto oltre
    ``MAX_IMAGE_PIXELS`` ferma invece il render (``ImageTooLargeError``).
    """
    try:
        with open_image(data) as opened:
            orientation = opened.getexif().get(_EXIF_ORIENTATION, 1)
            image = ImageOps.exif_transpose(opened)
            aspect_ratio = nearest_aspect_ratio(image.width, image.height)
            if orientation == 1 and max(image.size) <= MAX_RENDER_SOURCE_SIDE:
                return RenderSource(data=data, mime_type=mime_type, aspect_ratio=aspect_ratio)
            image = image.convert("RGB")
            image.thumbnail((MAX_RENDER_SOURCE_SIDE, MAX_RENDER_SOURCE_SIDE))
            buf = io.BytesIO()
            image.save(buf, format="JPEG", quality=_JPEG_QUALITY)
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError) as exc:
        logger.warning(
            "Foto del render non leggibile, uso i byte originali",
            extra={"mime_type": mime_type, "error": type(exc).__name__},
        )
        return RenderSource(data=data, mime_type=mime_type, aspect_ratio=FALLBACK_ASPECT_RATIO)
    return RenderSource(data=buf.getvalue(), mime_type="image/jpeg", aspect_ratio=aspect_ratio)
