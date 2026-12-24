"""One measurement per photo, shared by the quote and the room estimate (A2).

9 Dec 2026: the quote and `room_photo_vision` measured the same photo at the same
time, both ran out of time after 60 s, and every new draft started again.
"""
import asyncio
import logging
from unittest.mock import AsyncMock

import httpx
import pytest
from google.genai import errors as genai_errors
from src.services import photo_measurement
from src.services.photo_measurement import (
    MeasurementFailedError,
    MeasurementPendingError,
    MeasurementTimedOutError,
    measure_photo_once,
)
from src.vision.measure_room import MeasurementError, RoomMeasurements

PHOTO = b"jpeg-bytes"
MEASURES = RoomMeasurements(
    room_type="cucina",
    estimated_floor_mq=12.0,
    estimated_walls_mq=30.0,
    estimated_ceiling_mq=12.0,
    estimated_perimeter_ml=14.0,
)


class _SlowModel:
    """A model call that ends when the test releases it."""

    def __init__(self) -> None:
        self.calls = 0
        self.release = asyncio.Event()

    async def __call__(self, content: bytes, mime_type: str) -> RoomMeasurements:
        self.calls += 1
        await self.release.wait()
        return MEASURES


@pytest.fixture
def slow_model(monkeypatch: pytest.MonkeyPatch) -> _SlowModel:
    model = _SlowModel()
    monkeypatch.setattr(photo_measurement, "measure_room_from_photo", model)
    return model


def _model(monkeypatch: pytest.MonkeyPatch, *results: object) -> AsyncMock:
    model = AsyncMock(side_effect=results)
    monkeypatch.setattr(photo_measurement, "measure_room_from_photo", model)
    return model


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The time the pause is counted with: `clock[0] += seconds` moves it on."""
    now = [1_000.0]
    monkeypatch.setattr(photo_measurement, "monotonic", lambda: now[0])
    return now


async def test_two_requests_at_once_make_one_call(slow_model: _SlowModel) -> None:
    both = asyncio.gather(
        measure_photo_once(PHOTO, "image/jpeg", wait_seconds=5),
        measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None),
    )
    await asyncio.sleep(0)
    slow_model.release.set()
    assert await both == [MEASURES, MEASURES]
    assert slow_model.calls == 1


async def test_a_measured_photo_is_not_measured_again(monkeypatch: pytest.MonkeyPatch) -> None:
    model = _model(monkeypatch, MEASURES)
    first = await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
    assert await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None) == first == MEASURES
    model.assert_awaited_once_with(PHOTO, "image/jpeg")


async def test_who_stops_waiting_leaves_the_measurement_running(slow_model: _SlowModel) -> None:
    with pytest.raises(MeasurementPendingError):
        await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=0.01)
    slow_model.release.set()
    assert await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None) == MEASURES
    assert slow_model.calls == 1


async def test_a_cancelled_request_leaves_the_measurement_running(slow_model: _SlowModel) -> None:
    request = asyncio.create_task(measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None))
    await asyncio.sleep(0.01)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    slow_model.release.set()
    assert await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None) == MEASURES
    assert slow_model.calls == 1


async def test_a_failed_photo_is_tried_again_only_after_the_pause(
    monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    model = _model(monkeypatch, MeasurementError("no json"), MEASURES)
    with pytest.raises(MeasurementFailedError):
        await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
    clock[0] += 599
    with pytest.raises(MeasurementFailedError):
        await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
    assert model.await_count == 1
    clock[0] += 2
    assert await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None) == MEASURES
    assert model.await_count == 2


@pytest.mark.parametrize("error", [
    genai_errors.ServerError(503, {"error": {"message": "overloaded"}}),
    genai_errors.ClientError(429, {"error": {"message": "rate limit"}}),
    httpx.ConnectError("connection lost"),
    TimeoutError("read timeout"),
])
async def test_a_passing_error_pauses_the_photo_for_a_minute_only(
    monkeypatch: pytest.MonkeyPatch, clock: list[float], error: Exception
) -> None:
    model = _model(monkeypatch, error, MEASURES)
    with pytest.raises(MeasurementFailedError):
        await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
    clock[0] += 59
    with pytest.raises(MeasurementFailedError):
        await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
    assert model.await_count == 1
    clock[0] += 2
    assert await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None) == MEASURES


async def test_a_refused_photo_waits_the_whole_pause(monkeypatch: pytest.MonkeyPatch, clock: list[float]) -> None:
    """A 400 (a photo the model rejects) comes back the same a minute later."""
    model = _model(monkeypatch, genai_errors.ClientError(400, {"error": {"message": "bad image"}}))
    for _ in range(2):
        with pytest.raises(MeasurementFailedError):
            await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
        clock[0] += 61
    assert model.await_count == 1


async def test_a_timeout_pauses_the_photo_and_is_told_apart(
    monkeypatch: pytest.MonkeyPatch, slow_model: _SlowModel
) -> None:
    """The quote stops at a slow photo (the next would be as slow), also during the pause."""
    monkeypatch.setattr(photo_measurement.settings, "MEASURE_ROOM_TIMEOUT_SECONDS", 0.01)
    for _ in range(2):
        with pytest.raises(MeasurementTimedOutError):
            await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
    assert slow_model.calls == 1


async def test_a_network_timeout_is_a_failure_not_our_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    _model(monkeypatch, TimeoutError("read timeout"))
    with pytest.raises(MeasurementFailedError):
        await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)


async def test_the_pause_of_one_photo_does_not_stop_another(monkeypatch: pytest.MonkeyPatch) -> None:
    _model(monkeypatch, MeasurementError("no json"), MEASURES)
    with pytest.raises(MeasurementFailedError):
        await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
    assert await measure_photo_once(b"other", "image/jpeg", wait_seconds=None) == MEASURES


async def test_a_failure_is_logged_once_without_foreign_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Only our own messages are logged: another error's text may hold a signed URL."""
    caplog.set_level(logging.WARNING, logger=photo_measurement.logger.name)
    _model(monkeypatch, RuntimeError("https://x/photo.jpg?X-Goog-Signature=SECRET"))
    for _ in range(2):
        with pytest.raises(MeasurementFailedError) as raised:
            await measure_photo_once(PHOTO, "image/jpeg", wait_seconds=None)
        assert "SECRET" not in str(raised.value)
    (record,) = caplog.records
    assert getattr(record, "error_type", "") == "RuntimeError"
    assert "SECRET" not in record.getMessage() + str(record.__dict__)


async def test_the_cache_forgets_the_oldest_photo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(photo_measurement, "_CACHE_MAX", 1)
    model = _model(monkeypatch, MEASURES, MEASURES, MEASURES)
    for photo in (PHOTO, b"other", PHOTO):
        await measure_photo_once(photo, "image/jpeg", wait_seconds=None)
    assert model.await_count == 3
