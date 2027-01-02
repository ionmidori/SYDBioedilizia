"""
Portfolio image processing and storage (Phase 128, Fase 6.2b).

An admin uploads a photo for the public gallery. The server — not the browser —
decides what is stored:

* the bytes must really be an image (magic bytes are checked by the route, Pillow
  has to decode it here), within a pixel budget (decompression-bomb guard);
* it is re-encoded as WebP, scaled down to 1920 px on the long side, with the
  EXIF orientation applied and ALL metadata dropped — a phone photo carries the
  GPS position of the building, which must never reach a public website;
* it is stored as `portfolio/<ms>_<random>.webp` (the name changes whenever the
  picture does) with a one-hour cache, so a deleted photo leaves the web soon.

The gallery is public, so each of its objects is readable by anyone and served from
`storage.googleapis.com` without a token. The same bucket holds the clients' files:
only a single object named exactly `portfolio/<file>` can be made public here, never
the bucket, a folder or a default permission.
"""
from __future__ import annotations

import io
import logging
import secrets
import time

from firebase_admin import storage
from google.api_core.exceptions import GoogleAPIError, NotFound
from google.cloud.storage import Blob
from google.cloud.storage.retry import DEFAULT_RETRY
from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from src.core.exceptions import AppException
from src.core.media_policy import MAX_IMAGE_PIXELS
from src.schemas.admin_content import is_portfolio_path

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PIXELS = MAX_IMAGE_PIXELS
MAX_SIDE = 1920
WEBP_QUALITY = 85
FOLDER = "portfolio"
# Also how long a deleted photo can stay in Google's cache for public objects, which has
# no purge (docs.cloud.google.com/storage/docs/caching): one hour (owner, 2 Jan 2027).
CACHE_CONTROL = "public, max-age=3600"


class InvalidImageError(AppException):
    status_code = 422
    error_code = "INVALID_IMAGE"

    def __init__(self, reason: str) -> None:
        super().__init__(message=f"The file is not a usable image: {reason}")


def _to_srgb(image: Image.Image) -> Image.Image:
    """RGB/RGBA in the sRGB colour space, whatever the source mode or embedded profile.

    Dropping a profile without converting the pixels washes out a Display-P3 phone
    photo or an Adobe RGB export, so when one is embedded the pixels are converted
    first. Converting happens BEFORE resizing too: Pillow resizes palette and 1-bit
    images with nearest neighbour, which looks jagged.
    """
    has_alpha = image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info)
    target = "RGBA" if has_alpha else "RGB"
    icc = image.info.get("icc_profile")
    if icc and image.mode in ("RGB", "RGBA", "CMYK", "L", "LA"):
        try:
            alpha = image.getchannel("A") if has_alpha else None
            base = image.convert("RGB") if image.mode in ("RGBA", "L", "LA") else image
            converted = ImageCms.profileToProfile(
                base, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"), outputMode="RGB"
            )
            if converted is not None:
                if alpha is not None:
                    converted.putalpha(alpha)
                return converted
        except (ImageCms.PyCMSError, OSError, ValueError):
            # A broken or unusable profile must not reject the photo: use the pixels as they are.
            logger.warning("[Portfolio] Unusable colour profile, pixels kept as they are.")
    return image.convert(target)


def process_image(raw: bytes) -> tuple[bytes, int, int]:
    """Decode, normalise and re-encode. Returns (webp bytes, width, height). CPU-bound: run in a thread."""
    try:
        image = Image.open(io.BytesIO(raw))
        width, height = image.size
        if width * height > MAX_PIXELS:
            raise InvalidImageError(f"too many pixels ({width}x{height})")
        image.load()
    except InvalidImageError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise InvalidImageError(type(exc).__name__) from exc

    image = ImageOps.exif_transpose(image) or image
    image = _to_srgb(image)
    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)

    out = io.BytesIO()
    image.save(out, format="WEBP", quality=WEBP_QUALITY, method=4)  # no exif/icc passed: metadata is dropped
    return out.getvalue(), image.width, image.height


def new_blob_path() -> str:
    return f"{FOLDER}/{int(time.time() * 1000)}_{secrets.token_hex(4)}.webp"


def _require_portfolio_path(blob_path: str) -> None:
    """Refuse anything but `portfolio/<file>`, before Storage is called. The value is
    neither cleaned nor repeated in the error."""
    if not is_portfolio_path(blob_path):
        raise ValueError("Only a portfolio/<file> object can be public.")


def _portfolio_blob(blob_path: str) -> Blob:
    _require_portfolio_path(blob_path)
    return storage.bucket().blob(blob_path)


def public_url(bucket_name: str, blob_path: str) -> str:
    """The static link of a published photo: no token, no Firebase service."""
    _require_portfolio_path(blob_path)
    return f"https://storage.googleapis.com/{bucket_name}/{blob_path}"


def upload_sync(blob_path: str, data: bytes) -> None:
    """Store a photo that is public from the start. Writing and publishing are one
    request, so no photo is stored without being public. When it fails the answer may
    only have been lost: the photo is removed, or named in the log if it cannot be."""
    blob = _portfolio_blob(blob_path)
    blob.cache_control = CACHE_CONTROL
    try:
        blob.upload_from_string(data, content_type="image/webp", predefined_acl="publicRead")
    except (GoogleAPIError, OSError):
        try:
            blob.delete(timeout=10, retry=DEFAULT_RETRY.with_timeout(10))  # the caller is waiting
        except NotFound:
            pass
        except (GoogleAPIError, OSError) as exc:
            logger.error("[Portfolio] A failed upload may still be public: %s [%s].", blob_path, type(exc).__name__)
        raise


def is_public_sync(blob_path: str) -> bool:
    """Can anyone read this photo? Raises NotFound when it does not exist."""
    acl = _portfolio_blob(blob_path).acl
    acl.reload()
    return any(entry["entity"] == "allUsers" for entry in acl)


def publish_sync(blob_path: str) -> None:
    """Let anyone read a photo that is already stored; its other permissions stay. The
    cache time is set first: the photo is never public with the longer one it may have."""
    blob = _portfolio_blob(blob_path)
    blob.cache_control = CACHE_CONTROL
    blob.patch()
    blob.make_public()


def withdraw_sync(blob_path: str) -> None:
    """Undo `publish_sync`, to go back to the Firebase links, which stay open to anyone.
    To take a photo off the web delete it (`admin_content.delete_image_quietly`); either
    way caches may still serve it until `CACHE_CONTROL` expires."""
    _portfolio_blob(blob_path).make_private()
