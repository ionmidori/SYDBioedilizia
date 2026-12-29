"""
Measures of a room estimated from its photos, when a quote needs them.

A room is measured here, in the background, when its measures are asked for a quote
(`request_room_vision`). The reference photo (`reference_photo_id`, else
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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from time import monotonic

import httpx
from google.api_core.exceptions import GoogleAPIError
from google.genai import errors as genai_errors
from pydantic import ValidationError

from src.adk.background import run_in_background
from src.core.config import settings
from src.core.exceptions import ImageTooLargeError, RoomNotFoundError
from src.db.projects.constants import FILE_ROOM_FIELD
from src.repositories.room_repository import get_room_repository
from src.schemas.room import DEFAULT_ROOM_ID, PhotoEstimate, RoomSchema
from src.services.photo_measurement import measure_photo_once, photo_hash
from src.services.room_measures import measures_covered
from src.services.window_measures import windows_need_the_photo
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

# How long a room asked without an estimate as a result (no photos, a failure, the client's
# measures) is left alone: as long as a photo that failed (`photo_measurement`).
_ASKED_SECONDS = 600.0


@dataclass(slots=True)
class _Asked:
    """What was asked for a project, with its time: a photo uploaded later is still seen.
    In-process state (Cloud Run session affinity); forgotten all together at `until`, so
    what failed is found again from the data in Firestore."""
    until: float
    seen: datetime | None = None  # the photos uploaded up to here were considered
    rooms: dict[str, tuple[datetime, bool]] = field(default_factory=dict)  # when, and if windows were named


_asked: dict[str, _Asked] = {}  # by project_id


def _asked_for(project_id: str) -> _Asked:
    now = monotonic()
    for old in [key for key, asked in _asked.items() if asked.until <= now]:
        del _asked[old]
    return _asked.setdefault(project_id, _Asked(until=now + _ASKED_SECONDS))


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


def request_room_vision(project_id: str, room_id: str, client_texts: Sequence[str]) -> asyncio.Task[None] | None:
    """`schedule_room_vision`, only when the photos can still add something: the room is
    read in the background to decide. `client_texts`: what the client wrote. None when
    that room is never measured ("Generale", disabled)."""
    if not settings.ROOM_VISION_ENABLED or room_id == DEFAULT_ROOM_ID:
        return None
    _asked_for(project_id).rooms[room_id] = (utc_now(), _windows_named(client_texts))
    return run_in_background(_request(project_id, room_id, tuple(client_texts)), name="room_vision_request")


def request_rooms_vision(
    project_id: str, rooms: Mapping[str, datetime | None], client_texts: Sequence[str]
) -> asyncio.Task[None] | None:
    """`request_room_vision` for the rooms of a project (id: its `measured_at`), at every
    quote turn. A room measured, or asked a short time ago, is not read again: one query
    finds the photos uploaded since, for all of them."""
    if not settings.ROOM_VISION_ENABLED or not rooms:
        return None
    return run_in_background(_request_rooms(project_id, dict(rooms), tuple(client_texts)), name="rooms_vision_request")


async def _request_rooms(project_id: str, rooms: dict[str, datetime | None], client_texts: tuple[str, ...]) -> None:
    now, asked, windows_named = utc_now(), _asked_for(project_id), _windows_named(client_texts)
    due: list[str] = []
    since: dict[str, datetime] = {}  # the other rooms: only a photo uploaded later matters
    for room_id, measured in rooms.items():
        asked_at, with_windows = asked.rooms.get(room_id, (None, False))
        known = [at for at in (measured, asked_at) if at is not None]
        if not known or (asked_at is not None and windows_named and not with_windows):
            due.append(room_id)
        else:
            since[room_id] = max([*known, asked.seen] if asked.seen is not None else known)
    requests = [request_room_vision(project_id, room_id, client_texts) for room_id in due]
    if since:
        try:
            photos = await get_room_repository().photos_uploaded_after(project_id, min(since.values()))
        except GoogleAPIError as exc:
            logger.warning("[RoomVision] New photos not read", extra={"error_type": type(exc).__name__})
        else:
            asked.seen = now
            newer = {r for f in photos if (r := f.get(FILE_ROOM_FIELD)) in since and f["uploadedAt"] > since[r]}
            requests += [request_room_vision(project_id, room_id, client_texts) for room_id in newer]
    await asyncio.gather(*(request for request in requests if request is not None))


def _windows_named(client_texts: Sequence[str]) -> bool:
    return windows_need_the_photo(client_texts, [])


async def _request(project_id: str, room_id: str, client_texts: tuple[str, ...]) -> None:
    try:
        room, images = await _room_images(project_id, room_id)
    except (RoomNotFoundError, GoogleAPIError, ValidationError) as exc:
        logger.warning(
            "[RoomVision] Room not read: no measurement asked",
            extra={"error_type": type(exc).__name__, "room_id": room_id},
        )
        _asked_for(project_id).rooms.pop(room_id, None)  # nothing was decided: the next turn asks again
        return
    if _estimate_holds(room.photo_estimate, images):
        return
    # The client's measures come first; windows they did not size still need the photo.
    spec = room.intervention_spec if room.cleared_at is None else None
    if measures_covered(room) and not windows_need_the_photo(client_texts, spec.windows if spec is not None else []):
        return
    if (task := schedule_room_vision(project_id, room_id)) is not None:
        await task


def _complete(estimate: PhotoEstimate) -> bool:
    """An estimate made before P0.3 (`net` False) carries +5% scrap, and one that never
    looked for windows lacks them: both are measured again."""
    return estimate.net and estimate.measurements.windows is not None


def measured_at(room: RoomSchema) -> datetime | None:
    """When the room's photos were measured; None without an estimate, or with one to redo."""
    estimate = room.photo_estimate
    return estimate.at if estimate is not None and _complete(estimate) else None


def _estimate_holds(estimate: PhotoEstimate | None, images: list[dict]) -> bool:
    """Whether the stored estimate is still the room's, without reading a photo. Moving
    a photo clears it; one uploaded straight into the room does not, so it is dated."""
    if estimate is None or not _complete(estimate):
        return False
    return not any((uploaded := f.get("uploadedAt")) is not None and uploaded > estimate.at for f in images)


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
    if stored is not None and _complete(stored) and stored.source_hash == source_hash:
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
