"""Room measurement in the quote tool (10 Oct 2026, production test):
runs of 40–143 s with no timeout, the same photo re-measured at every draft
regeneration, "Empty response from Gemini" when the JSON came only from code
execution, and the full signed photo URL written to the logs. Since Phase 138
the photo is read by Storage path, among the session's own files only."""
import asyncio
import logging
from unittest.mock import AsyncMock, patch

import pytest
from google.genai import types
from src.schemas.room import PhotoEstimate
from src.services import photo_measurement
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from src.utils.download import MediaUnavailableError
from src.vision.measure_room import RoomMeasurements, response_text

BUCKET = "test-bucket"
URL = f"https://storage.googleapis.com/{BUCKET}/user-uploads/s1/photo.jpg?X-Goog-Signature=SECRET"
MEASURES = RoomMeasurements(
    room_type="cucina",
    estimated_floor_mq=12.0,
    estimated_walls_mq=30.0,
    estimated_ceiling_mq=12.0,
    estimated_perimeter_ml=14.0,
)


async def _read_photo(ref, session_id, **_):
    return b"jpeg-bytes", "image/jpeg"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(quote_tools.settings, "FIREBASE_STORAGE_BUCKET", BUCKET)
    monkeypatch.setattr(quote_tools, "download_session_media", _read_photo)


async def test_slow_measurement_is_cut_by_the_timeout(monkeypatch):
    monkeypatch.setattr(quote_tools.settings, "MEASURE_ROOM_TIMEOUT_SECONDS", 0.05)

    async def never_ends(*_args):
        await asyncio.sleep(10)

    with patch.object(photo_measurement, "measure_room_from_photo", new=never_ends):
        started = asyncio.get_running_loop().time()
        assert await quote_tools._run_measurement_vision([URL], "s1") == quote_tools.NO_MEASUREMENT
        assert asyncio.get_running_loop().time() - started < 2


async def test_the_quote_does_not_wait_for_a_slow_measurement(monkeypatch):
    """9 Dec 2026: the quote waited the whole 60 s timeout (a 118 s turn, ~100 s
    silent, "Load failed" on iPhone). It now waits briefly and goes on; the
    measurement ends in the background and the next draft reuses it."""
    monkeypatch.setattr(quote_tools.settings, "QUOTE_MEASURE_WAIT_SECONDS", 0.05)
    release = asyncio.Event()
    calls = 0

    async def slow(*_args):
        nonlocal calls
        calls += 1
        await release.wait()
        return MEASURES

    with patch.object(photo_measurement, "measure_room_from_photo", new=slow):
        async with asyncio.timeout(2):
            assert await quote_tools._run_measurement_vision([URL], "s1") == quote_tools.NO_MEASUREMENT
            # A second draft while it is still running: same task, not a second call.
            assert await quote_tools._run_measurement_vision([URL], "s1") == quote_tools.NO_MEASUREMENT
            release.set()
            await asyncio.gather(*photo_measurement._measuring.values())
            later = await quote_tools._run_measurement_vision([URL], "s1")
    assert later.measurements == MEASURES
    assert calls == 1
    assert not photo_measurement._measuring


async def test_a_timed_out_measurement_does_not_try_the_next_photo(monkeypatch):
    """The next photo would be as slow: one timeout ends the search."""
    monkeypatch.setattr(quote_tools.settings, "MEASURE_ROOM_TIMEOUT_SECONDS", 0.05)
    calls = 0

    async def never_ends(*_args):
        nonlocal calls
        calls += 1
        await asyncio.sleep(10)

    other = URL.replace("photo.jpg", "other.jpg")
    reads = iter([(b"one", "image/jpeg"), (b"two", "image/jpeg")])
    monkeypatch.setattr(quote_tools, "download_session_media", AsyncMock(side_effect=lambda *a, **k: next(reads)))
    with patch.object(photo_measurement, "measure_room_from_photo", new=never_ends):
        assert await quote_tools._run_measurement_vision([URL, other], "s1") == quote_tools.NO_MEASUREMENT
    assert calls == 1


def _photos_by_name(monkeypatch) -> tuple[str, str]:
    """Two photos whose bytes are their file names; the first one is the slow one."""
    async def read(path, session_id, **_):
        return path.rsplit("/", 1)[-1].encode(), "image/jpeg"

    monkeypatch.setattr(quote_tools, "download_session_media", read)
    return URL.replace("photo.jpg", "slow.jpg"), URL.replace("photo.jpg", "known.jpg")


@pytest.mark.parametrize("limit", ["MEASURE_ROOM_TIMEOUT_SECONDS", "QUOTE_MEASURE_WAIT_SECONDS"])
async def test_a_slow_photo_does_not_hide_the_measures_of_another(monkeypatch, limit):
    """Timed out or still running: another photo already measured costs no model call."""
    slow, known = _photos_by_name(monkeypatch)
    calls: list[bytes] = []

    async def measure(content, mime_type):
        calls.append(content)
        if content == b"slow.jpg":
            await asyncio.sleep(10)
        return MEASURES

    with patch.object(photo_measurement, "measure_room_from_photo", new=measure):
        await quote_tools._run_measurement_vision([known], "s1")
        monkeypatch.setattr(quote_tools.settings, limit, 0.05)
        for _ in range(2):  # the second time the photo is paused, or still running
            assert (await quote_tools._run_measurement_vision([slow, known], "s1", same_room=True)).measurements == MEASURES
    assert calls == [b"known.jpg", b"slow.jpg"]


async def test_a_slow_photo_does_not_hide_the_stored_estimate_of_another(monkeypatch):
    monkeypatch.setattr(quote_tools.settings, "MEASURE_ROOM_TIMEOUT_SECONDS", 0.05)
    slow, known = _photos_by_name(monkeypatch)
    stored = PhotoEstimate(
        source_hash="0" * 64, reference_hash=photo_measurement.photo_hash(b"known.jpg"),
        measurements=MEASURES, notes=["parete con finestra"], at=utc_now(), net=True,
    )

    async def never_ends(*_args):
        await asyncio.sleep(10)

    with patch.object(photo_measurement, "measure_room_from_photo", new=never_ends):
        measured = await quote_tools._run_measurement_vision([slow, known], "s1", stored=stored, same_room=True)
    assert measured.measurements == MEASURES and "parete con finestra" in measured.block


async def test_after_a_slow_photo_only_a_few_others_are_read(monkeypatch):
    """The quote already waited: a chat with dozens of photos must not be read whole."""
    monkeypatch.setattr(quote_tools.settings, "MEASURE_ROOM_TIMEOUT_SECONDS", 0.05)
    read = AsyncMock(side_effect=lambda path, *_: (path.encode(), "image/jpeg"))
    monkeypatch.setattr(quote_tools, "download_session_media", read)

    async def never_ends(*_args):
        await asyncio.sleep(10)

    urls = [URL.replace("photo.jpg", f"{i}.jpg") for i in range(30)]
    with patch.object(photo_measurement, "measure_room_from_photo", new=never_ends):
        assert await quote_tools._run_measurement_vision(urls, "s1", same_room=True) == quote_tools.NO_MEASUREMENT
    assert read.await_count == 1 + quote_tools._QUOTE_MEDIA_MAX


async def test_a_slow_photo_of_a_chat_without_rooms_takes_no_other_photo(monkeypatch):
    """The chat's other photos may be of another room: its measures would be wrong here."""
    slow, bathroom = _photos_by_name(monkeypatch)

    async def measure(content, mime_type):
        if content == b"slow.jpg":
            await asyncio.sleep(10)
        return MEASURES

    with patch.object(photo_measurement, "measure_room_from_photo", new=measure):
        await quote_tools._run_measurement_vision([bathroom], "s1")
        monkeypatch.setattr(quote_tools.settings, "QUOTE_MEASURE_WAIT_SECONDS", 0.05)
        assert await quote_tools._run_measurement_vision([slow, bathroom], "s1") == quote_tools.NO_MEASUREMENT


async def test_slow_downloads_do_not_hold_the_quote_after_a_slow_photo(monkeypatch):
    monkeypatch.setattr(quote_tools.settings, "QUOTE_MEASURE_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(quote_tools, "_KNOWN_LOOKUP_SECONDS", 0.05)
    slow, other = _photos_by_name(monkeypatch)

    async def read(path, session_id, **_):
        if path.endswith("known.jpg"):
            await asyncio.sleep(10)
        return path.encode(), "image/jpeg"

    async def never_ends(*_args):
        await asyncio.sleep(10)

    monkeypatch.setattr(quote_tools, "download_session_media", read)
    with patch.object(photo_measurement, "measure_room_from_photo", new=never_ends):
        async with asyncio.timeout(2):
            measured = await quote_tools._run_measurement_vision([slow, other], "s1", same_room=True)
    assert measured == quote_tools.NO_MEASUREMENT


async def test_a_network_timeout_inside_the_call_tries_the_next_photo(monkeypatch, caplog):
    """A TimeoutError from the Gemini call itself is a failure, not our limit."""
    caplog.set_level(logging.WARNING, logger="src.services.photo_measurement")
    other = URL.replace("photo.jpg", "other.jpg")
    reads = iter([(b"one", "image/jpeg"), (b"two", "image/jpeg")])
    monkeypatch.setattr(quote_tools, "download_session_media", AsyncMock(side_effect=lambda *a, **k: next(reads)))
    measure = AsyncMock(side_effect=[TimeoutError("read timeout"), MEASURES])
    with patch.object(photo_measurement, "measure_room_from_photo", new=measure):
        assert (await quote_tools._run_measurement_vision([URL, other], "s1")).measurements == MEASURES
    assert any(getattr(r, "error_type", "") == "TimeoutError" for r in caplog.records)


async def test_a_quote_cancelled_mid_wait_leaves_the_measurement_running():
    release = asyncio.Event()

    async def slow(*_args):
        await release.wait()
        return MEASURES

    with patch.object(photo_measurement, "measure_room_from_photo", new=slow):
        quote = asyncio.create_task(quote_tools._run_measurement_vision([URL], "s1"))
        await asyncio.sleep(0.05)
        quote.cancel()
        with pytest.raises(asyncio.CancelledError):
            await quote
        (running,) = photo_measurement._measuring.values()
        release.set()
        assert await running == MEASURES
        later = await quote_tools._run_measurement_vision([URL], "s1")
    assert later.measurements == MEASURES, "the measurement is kept for the next draft"


async def test_the_same_photo_is_measured_once():
    measure = AsyncMock(return_value=MEASURES)
    with patch.object(photo_measurement, "measure_room_from_photo", new=measure):
        first = await quote_tools._run_measurement_vision([URL], "s1")
        # Same bytes, freshly re-signed URL → still a cache hit.
        second = await quote_tools._run_measurement_vision([URL.replace("SECRET", "OTHER")], "s1")
    assert first.block and first == second
    assert first.measurements == MEASURES
    measure.assert_awaited_once()


async def test_photo_is_read_by_path_after_the_signed_url_expired():
    """Phase 138: the history keeps 1-hour signed URLs; the tool reads the path."""
    reads: list[str] = []

    async def read(ref, session_id, **_):
        reads.append(ref)
        return b"jpeg-bytes", "image/jpeg"

    with patch.object(quote_tools, "download_session_media", new=read),          patch.object(photo_measurement, "measure_room_from_photo", new=AsyncMock(return_value=MEASURES)):
        assert (await quote_tools._run_measurement_vision([URL], "s1")).block
    assert reads == ["user-uploads/s1/photo.jpg"]


async def test_another_sessions_photo_is_never_read():
    """A URL planted in the chat cannot make the tool read another project's photo."""
    read = AsyncMock(return_value=(b"jpeg-bytes", "image/jpeg"))
    foreign = URL.replace("/s1/", "/s2/")
    with patch.object(quote_tools, "download_session_media", new=read),          patch.object(photo_measurement, "measure_room_from_photo", new=AsyncMock(return_value=MEASURES)):
        assert await quote_tools._run_measurement_vision([foreign], "s1") == quote_tools.NO_MEASUREMENT
    read.assert_not_awaited()


async def test_cache_never_answers_without_a_successful_read(monkeypatch):
    """The cache is keyed by the bytes: a photo that cannot be read (deleted,
    outside the session) never yields a cached measurement."""
    measure = AsyncMock(return_value=MEASURES)
    with patch.object(photo_measurement, "measure_room_from_photo", new=measure):
        assert (await quote_tools._run_measurement_vision([URL], "s1")).block  # photo cached

    async def missing(ref, session_id, **_):
        raise MediaUnavailableError("media file not found")

    monkeypatch.setattr(quote_tools, "download_session_media", missing)
    with patch.object(photo_measurement, "measure_room_from_photo", new=measure):
        assert await quote_tools._run_measurement_vision([URL], "s1") == quote_tools.NO_MEASUREMENT
    measure.assert_awaited_once()


async def test_renders_are_not_measured():
    render = f"https://storage.googleapis.com/{BUCKET}/renders/s1/r.png?X-Goog-Signature=SECRET"
    measure = AsyncMock(return_value=MEASURES)
    with patch.object(photo_measurement, "measure_room_from_photo", new=measure):
        assert await quote_tools._run_measurement_vision([render], "s1") == quote_tools.NO_MEASUREMENT
    measure.assert_not_awaited()


async def test_failures_never_log_the_signed_url(caplog):
    caplog.set_level(logging.WARNING, logger="src.services.photo_measurement")
    with patch.object(photo_measurement, "measure_room_from_photo", new=AsyncMock(side_effect=RuntimeError(URL))):
        assert await quote_tools._run_measurement_vision([URL], "s1") == quote_tools.NO_MEASUREMENT
    logged = " ".join(r.getMessage() + str(r.__dict__) for r in caplog.records)
    assert "Measurement failed" in logged
    assert "SECRET" not in logged and "photo.jpg" not in logged


def test_json_only_in_code_execution_output_is_found():
    response = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(executable_code=types.ExecutableCode(code="print(1)", language="PYTHON")),
                        types.Part(
                            code_execution_result=types.CodeExecutionResult(
                                outcome="OUTCOME_OK", output='{"room_type": "cucina"}'
                            )
                        ),
                    ],
                )
            )
        ]
    )
    assert '"room_type": "cucina"' in response_text(response)


def test_plain_text_response_is_used_as_is():
    response = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text="{}")]))]
    )
    assert response_text(response) == "{}"
