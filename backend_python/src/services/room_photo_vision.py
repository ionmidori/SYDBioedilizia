"""
Measures of a room estimated from its photos when one is filed or the client picks the room.

A room is measured here, in the background, when `assign_media_to_room` files a photo in
it or `select_room` makes it active. The reference photo (`reference_photo_id`, else
the newest) is measured; each other photo is then compared with it, all
together, for what it adds (a wall, a window, damage). The result is stored with
the room's private data (`PhotoEstimate`), so it survives a restart: the quote reuses it for
the same reference photo, and the brief shows it as an estimate, never as the
client's value.

Nothing here reaches the reply: errors are logged and the chat goes on; the
quote asks for the measurement itself when no estimate fits. Both go through
`photo_measurement`: one call per photo, also when they ask at the same time.
"""
import asyncio
import hashlib
import logging

import httpx
from google.api_core.exceptions import GoogleAPIError
from google.genai import errors as genai_errors
from pydantic import ValidationError

from src.adk.background import run_in_background
from src.core.config import settings
from src.core.exceptions import ImageTooLargeError, RoomNotFoundError
from src.repositories.room_repository import get_room_repository
from src.schemas.room import DEFAULT_ROOM_ID, PhotoEstimate, RoomSchema
from src.services.photo_measurement import measure_photo_once, photo_hash
from src.utils.data_sanitizer import sanitize_line
from src.utils.datetime_utils import utc_now
from src.utils.download import MediaUnavailableError, download_session_media
from src.vision.measure_room import MeasurementError, format_measurements_for_insight
from src.vision.photo_difference import photo_difference

logger = logging.getLogger(__name__)

_Key = tuple[str, str]  # (project_id, room_id)
# Rooms being measured, and those scheduled again meanwhile (their photos may have
# changed: the running task measures them once more when it ends).
_running: dict[_Key, asyncio.Task[None]] = {}
_again: set[_Key] = set()

_Photo = tuple[bytes, str, str]  # (content, mime type, sha256 of the content)


def schedule_room_vision(project_id: str, room_id: str) -> asyncio.Task[None] | None:
    """Estimate the room's measures from its photos in the background; None when
    nothing was started ("Generale", disabled, or that room is being measured).
    Callers gate guests: only registered users have rooms."""
    if not settings.ROOM_VISION_ENABLED or room_id == DEFAULT_ROOM_ID:
        return None
    key = (project_id, room_id)
    if key in _running:
        _again.add(key)
        return None
    task = run_in_background(_run(key), name="room_photo_vision")
    _running[key] = task
    return task


async def _run(key: _Key) -> None:
    try:
        while True:
            _again.discard(key)
            outcome = await estimate_room(*key)
            (logger.info if not outcome.startswith("error") else logger.warning)(
                "[RoomVision] Estimate", extra={"event": "room_photo_vision", "outcome": outcome, "room_id": key[1]}
            )
            if key not in _again:
                return
    finally:
        # Same loop step as the check above (no await in between).
        _running.pop(key, None)
        _again.discard(key)


async def estimate_room(project_id: str, room_id: str) -> str:
    """Measure the room from its photos and store the estimate; the outcome
    ("ok", "unchanged", "no_photos", "error:<type>"), never an exception."""
    try:
        while (outcome := await _estimate(project_id, room_id)) is None:
            pass  # its photos changed meanwhile: from the start, with those of now
        return outcome
    except (
        TimeoutError, MeasurementError, GoogleAPIError, RoomNotFoundError,
        genai_errors.APIError, httpx.HTTPError, ValidationError,
    ) as exc:
        return f"error:{type(exc).__name__}"


async def _room_images(project_id: str, room_id: str) -> tuple[RoomSchema, list[dict]]:
    """The room and its images: the reference photo first, then newest first."""
    repo = get_room_repository()
    room, files = await asyncio.gather(
        repo.require_room(project_id, room_id), repo.files_for_room(project_id, room_id)  # newest first
    )
    images = [f for f in files if f.get("type") == "image"]
    images.sort(key=lambda f: f["id"] != room.reference_photo_id)  # stable
    return room, images


async def _estimate(project_id: str, room_id: str) -> str | None:
    """One pass of `estimate_room`; None when a photo was filed in the room or moved
    away meanwhile: checked before the measurement, the comparisons and storing."""
    repo = get_room_repository()
    room, images = await _room_images(project_id, room_id)

    async def changed() -> bool:
        _, now = await _room_images(project_id, room_id)
        return [f["id"] for f in now] != [f["id"] for f in images]

    photos = await _read_photos(project_id, images)
    if await changed():
        return None
    if not photos:
        if room.photo_estimate is not None:
            await repo.update_photo_estimate(project_id, room_id, None)
        return "no_photos"
    source_hash = hashlib.sha256(b"".join(bytes.fromhex(p[2]) for p in photos)).hexdigest()
    stored = room.photo_estimate
    # An estimate made before P0.3 (`net` False) carries +5% scrap, and one that never
    # looked for windows lacks them: both measured again.
    if (stored is not None and stored.net and stored.measurements.windows is not None
            and stored.source_hash == source_hash):
        return "unchanged"

    (reference, mime, reference_hash), others = photos[0], photos[1:]
    measurements = await measure_photo_once(reference, mime, wait_seconds=None)
    if others and await changed():
        return None
    # Never raises: a comparison that fails gives no note. In the photos' order.
    compared = await asyncio.gather(*(_difference(reference, mime, other) for other in others))
    notes = [note for note in compared if note]
    if await changed():
        return None
    await repo.update_photo_estimate(project_id, room_id, PhotoEstimate(
        source_hash=source_hash, reference_hash=reference_hash, measurements=measurements, notes=notes, at=utc_now(),
        net=True,
    ))
    return "ok"


async def _read_photos(project_id: str, images: list[dict]) -> list[_Photo]:
    """The first `ROOM_VISION_MAX_PHOTOS` readable images, in order; an unreadable one is skipped."""
    photos: list[_Photo] = []
    for image in images:
        if len(photos) >= settings.ROOM_VISION_MAX_PHOTOS:
            break
        ref = str((image.get("metadata") or {}).get("storage_path") or "")
        try:
            content, mime = await download_session_media(ref, project_id)
        except MediaUnavailableError:
            continue
        if mime.startswith("image/"):
            photos.append((content, mime, photo_hash(content)))
    return photos


async def _difference(reference: bytes, mime: str, other: _Photo) -> str:
    """What one other photo adds ("" when it fails: the others still count)."""
    try:
        return await asyncio.wait_for(
            photo_difference(reference, mime, other[0], other[1]), timeout=settings.PHOTO_DIFF_TIMEOUT_SECONDS
        )
    except (TimeoutError, ImageTooLargeError, genai_errors.APIError, httpx.HTTPError) as exc:
        logger.warning("[RoomVision] Comparison failed", extra={"error_type": type(exc).__name__})
        return ""


def photo_estimate_block(estimate: PhotoEstimate) -> str:
    """The estimate as the quote reads it: the measures, then what the other photos add."""
    notes = "".join(f"\n- {sanitize_line(note)}" for note in estimate.notes)
    return format_measurements_for_insight(estimate.measurements) + (
        f"\n\n**Dalle altre foto della stanza**:{notes}" if notes else ""
    )
