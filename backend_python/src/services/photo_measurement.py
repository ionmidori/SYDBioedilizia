"""
One measurement per photo, whoever asks for it (the quote, the room's estimate).

A measurement is one slow model call (17 s in a test, up to the timeout). The same photo is
measured by one call at a time, its result is kept, and a photo that failed is
left alone for a while instead of being tried again at every draft.

Everything is keyed by the hash of the image bytes, never by a path or URL: a
hit requires having read the photo first. In-process state: Cloud Run session
affinity keeps a chat on one instance.
"""
import asyncio
import hashlib
import logging
from collections import OrderedDict
from time import monotonic

import httpx
from google.auth.exceptions import GoogleAuthError
from google.genai import errors as genai_errors

from src.core.config import settings
from src.vision.measure_room import MeasurementError, RoomMeasurements, measure_room_from_photo

logger = logging.getLogger(__name__)

_CACHE_MAX = 128
# A slow photo or an unusable reply would most likely come back the same; a network
# or server error passes.
_FAILURE_PAUSE_SECONDS = 600.0
_PASSING_ERROR_PAUSE_SECONDS = 60.0


class MeasurementPendingError(MeasurementError):
    """Still running after `wait_seconds`: it goes on in the background."""


class MeasurementTimedOutError(MeasurementError):
    """The measurement ran out of `MEASURE_ROOM_TIMEOUT_SECONDS`, now or within the
    pause: another photo would be as slow."""


class MeasurementFailedError(MeasurementError):
    """The measurement failed, now or within the pause: another photo may work."""


_measured: OrderedDict[str, RoomMeasurements] = OrderedDict()  # least recently used first
_measuring: dict[str, asyncio.Task[RoomMeasurements]] = {}  # holds the task until it ends
_paused: dict[str, tuple[float, type[MeasurementError]]] = {}  # until when, and why


def photo_hash(content: bytes) -> str:
    """The key of a photo here, and of `PhotoEstimate.reference_hash`."""
    return hashlib.sha256(content).hexdigest()


def known_measurement(content: bytes) -> RoomMeasurements | None:
    """The photo's measures if it was already measured: never a model call, never a wait."""
    key = photo_hash(content)
    if (known := _measured.get(key)) is not None:
        _measured.move_to_end(key)
        logger.info("[MeasureRoom] Reusing the measurement of this photo.")
    return known


async def measure_photo_once(content: bytes, mime_type: str, *, wait_seconds: float | None) -> RoomMeasurements:
    """The photo's measures, from the cache, from the call already running or from a
    new one, waited for at most `wait_seconds` (None: until it ends).

    Raises MeasurementPendingError, MeasurementTimedOutError or MeasurementFailedError.
    """
    if (known := known_measurement(content)) is not None:
        return known
    key = photo_hash(content)
    if (reason := _pause_reason(key)) is not None:
        logger.info("[MeasureRoom] Failed a short time ago: not measured again yet.")
        raise reason("not measured again yet after a failure")
    task = _measuring.get(key)
    if task is None:
        task = asyncio.create_task(_measure(content, mime_type), name="measure_photo")
        _measuring[key] = task
        task.add_done_callback(lambda done: _finished(key, done))
    # `wait` never cancels the task: who stops waiting, or is itself cancelled
    # (the client left), leaves the measurement running.
    await asyncio.wait({task}, timeout=wait_seconds)
    if not task.done():
        raise MeasurementPendingError("still measuring")
    if task.cancelled():
        raise MeasurementFailedError("cancelled")
    if (exc := task.exception()) is not None:
        # Only the type: the text may hold a signed URL (a bearer credential).
        raise _failure_kind(exc)(type(exc).__name__)
    return task.result()


async def _measure(content: bytes, mime_type: str) -> RoomMeasurements:
    try:
        async with asyncio.timeout(settings.MEASURE_ROOM_TIMEOUT_SECONDS) as deadline:
            return await measure_room_from_photo(content, mime_type)
    except TimeoutError:
        if not deadline.expired():
            raise  # a timeout inside the call (network), not our limit
        raise MeasurementTimedOutError(f"timed out after {settings.MEASURE_ROOM_TIMEOUT_SECONDS:g} s") from None


def _failure_kind(exc: BaseException) -> type[MeasurementError]:
    return MeasurementTimedOutError if isinstance(exc, MeasurementTimedOutError) else MeasurementFailedError


def _pause_seconds(exc: BaseException) -> float:
    if isinstance(exc, genai_errors.APIError):
        passing = exc.code in (408, 429) or exc.code >= 500
    else:
        # OSError: also ConnectionError and the TimeoutError of the call itself.
        passing = isinstance(exc, httpx.TransportError | GoogleAuthError | OSError)
    return _PASSING_ERROR_PAUSE_SECONDS if passing else _FAILURE_PAUSE_SECONDS


def _finished(key: str, task: asyncio.Task[RoomMeasurements]) -> None:
    """Keep the result, or pause the photo and log the failure: once, whoever waited."""
    if _measuring.get(key) is task:
        del _measuring[key]
    if task.cancelled():
        return
    if (exc := task.exception()) is None:
        _measured[key] = task.result()
        while len(_measured) > _CACHE_MAX:
            _measured.popitem(last=False)
        return
    now = monotonic()
    for old in [k for k, (until, _) in _paused.items() if until <= now]:
        del _paused[old]
    _paused[key] = (now + _pause_seconds(exc), _failure_kind(exc))
    # Never the text of a foreign error: it may hold a signed URL.
    logger.warning(
        "[MeasureRoom] Measurement failed.",
        extra={"error_type": type(exc).__name__, "error": str(exc)[:200] if isinstance(exc, MeasurementError) else ""},
    )


def _pause_reason(key: str) -> type[MeasurementError] | None:
    """Why the photo is not measured now; None when it may be."""
    until, reason = _paused.get(key, (0.0, None))
    return reason if monotonic() < until else None
