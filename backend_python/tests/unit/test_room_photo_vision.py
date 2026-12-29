"""The client picks the room to start from: its photos are measured in the background.

Test chat of 18/11: several photos at once got a full analysis in the same turn,
and the quote measured the photo again later. Now the turn only lists the rooms
(prompt rule 2bis); when a room is picked (`select_room`), the room's reference
photo is measured, and each other photo is compared with it, all together.
The estimate is stored on the room, so the quote reuses it (also after a
restart) and the brief shows it as an estimate, never as the client's value.
"""
import asyncio
import hashlib
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError
from src.adk import tools
from src.core.config import Settings
from src.core.exceptions import ImageTooLargeError
from src.db import transactions
from src.repositories import room_repository
from src.repositories.room_repository import RoomRepository
from src.schemas.intervention_spec import RoomInterventionSpec, StoredMeasure
from src.schemas.room import DEFAULT_ROOM_ID, PhotoEstimate, RoomCreate, RoomSchema
from src.services import photo_measurement
from src.services import room_photo_vision as vision
from src.tools import quote_tools
from src.tools.room_tools import brief_lines
from src.utils.datetime_utils import utc_now
from src.utils.download import MediaUnavailableError
from src.vision.measure_room import MeasurementError, RoomMeasurements
from tests.unit.firestore_fakes import FakeDb, run_fake_transaction

PROJECT = "proj-1"
ROOM = "r_sogg"
MEASURES = RoomMeasurements(
    room_type="soggiorno",
    estimated_floor_mq=18.0,
    estimated_walls_mq=42.0,
    estimated_ceiling_mq=18.0,
    estimated_perimeter_ml=17.0,
    windows=[],
)


def _file(file_id: str, file_type: str = "image") -> dict:
    return {"id": file_id, "type": file_type, "metadata": {"storage_path": f"projects/{PROJECT}/{file_id}.jpg"}}


def _bytes(ref: str) -> bytes:
    return ref.encode()


def _hash(*refs: str) -> str:
    return hashlib.sha256(b"".join(hashlib.sha256(_bytes(r)).digest() for r in refs)).hexdigest()


def _room(reference: str | None = None, estimate: PhotoEstimate | None = None) -> RoomSchema:
    now = utc_now()
    return RoomSchema(
        room_id=ROOM, label="Soggiorno", room_type="soggiorno", created_at=now, updated_at=now,
        reference_photo_id=reference, photo_estimate=estimate,
    )


def _estimate(
    source_hash: str, reference: str = "f1", notes: list[str] | None = None, *, net: bool = True
) -> PhotoEstimate:
    return PhotoEstimate(
        source_hash=source_hash,
        reference_hash=hashlib.sha256(_bytes(f"projects/{PROJECT}/{reference}.jpg")).hexdigest(),
        measurements=MEASURES, notes=notes or [], at=utc_now(), net=net,
    )


def _repo(room: RoomSchema, files: list[dict]) -> MagicMock:
    repo = MagicMock()
    repo.require_room = AsyncMock(return_value=room)
    repo.files_for_room = AsyncMock(return_value=files)
    repo.update_photo_estimate = AsyncMock()
    repo.photos_uploaded_after = AsyncMock(return_value=[])
    return repo


async def _read(ref: str, session_id: str, **_):
    assert session_id == PROJECT
    return _bytes(ref), "image/jpeg"


@pytest.fixture
def env(monkeypatch):
    """Patches the room repository, the downloads and both vision calls."""
    def setup(room: RoomSchema, files: list[dict], *, measure=None, difference=None):
        repo = _repo(room, files)
        calls = MagicMock(
            repo=repo,
            measure=measure or AsyncMock(return_value=MEASURES),
            difference=difference or AsyncMock(side_effect=lambda ref, rm, other, om: f"nota {other.decode()[-6:-4]}"),
            read=AsyncMock(side_effect=_read),
        )
        monkeypatch.setattr(vision, "get_room_repository", lambda: repo)
        monkeypatch.setattr(vision, "download_session_media", calls.read)
        monkeypatch.setattr(photo_measurement, "measure_room_from_photo", calls.measure)
        monkeypatch.setattr(vision, "photo_difference", calls.difference)
        return calls
    return setup


async def test_one_photo_is_measured_without_a_difference_call(env):
    calls = env(_room(), [_file("f1")])
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    calls.measure.assert_awaited_once_with(_bytes(f"projects/{PROJECT}/f1.jpg"), "image/jpeg")
    calls.difference.assert_not_awaited()
    saved: PhotoEstimate = calls.repo.update_photo_estimate.await_args.args[2]
    assert calls.repo.update_photo_estimate.await_args.args[:2] == (PROJECT, ROOM)
    assert saved.measurements == MEASURES and saved.notes == []
    assert saved.source_hash == _hash(f"projects/{PROJECT}/f1.jpg")


async def test_the_reference_photo_is_measured_and_each_other_photo_compared_with_it(env):
    # files_for_room: newest first; the reference photo is the oldest one.
    calls = env(_room(reference="f1"), [_file("f3"), _file("f2"), _file("f1")])
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    ref = _bytes(f"projects/{PROJECT}/f1.jpg")
    calls.measure.assert_awaited_once_with(ref, "image/jpeg")
    compared = [c.args for c in calls.difference.await_args_list]
    assert compared == [
        (ref, "image/jpeg", _bytes(f"projects/{PROJECT}/f3.jpg"), "image/jpeg"),
        (ref, "image/jpeg", _bytes(f"projects/{PROJECT}/f2.jpg"), "image/jpeg"),
    ]
    saved: PhotoEstimate = calls.repo.update_photo_estimate.await_args.args[2]
    assert saved.notes == ["nota f3", "nota f2"]


async def test_the_comparisons_run_together(env):
    started: list[bytes] = []
    both_open = asyncio.Event()

    async def difference(_ref, _rm, other, _om):
        started.append(other)
        if len(started) == 2:
            both_open.set()
        await asyncio.wait_for(both_open.wait(), timeout=1)
        if other.endswith(b"f2.jpg"):
            await asyncio.sleep(0.01)  # ends after the other one
        return f"nota {other.decode()[-6:-4]}"

    calls = env(_room(), [_file("f3"), _file("f2"), _file("f1")], difference=AsyncMock(side_effect=difference))
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    # In the photos' order, whichever call ends first.
    assert calls.repo.update_photo_estimate.await_args.args[2].notes == ["nota f2", "nota f1"]


async def test_a_photo_that_adds_nothing_leaves_no_note(env):
    calls = env(_room(), [_file("f2"), _file("f1")], difference=AsyncMock(return_value=""))
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    assert calls.repo.update_photo_estimate.await_args.args[2].notes == []


async def test_a_photo_too_large_to_compare_keeps_the_others(env):
    async def difference(_ref, _rm, other, _om):
        if other.endswith(b"f2.jpg"):
            raise ImageTooLargeError()
        return "parete con finestra"

    calls = env(_room(), [_file("f3"), _file("f2"), _file("f1")], difference=AsyncMock(side_effect=difference))
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    assert calls.repo.update_photo_estimate.await_args.args[2].notes == ["parete con finestra"]


def test_a_room_is_read_from_three_photos_at_most():
    assert Settings.model_fields["ROOM_VISION_MAX_PHOTOS"].default == 3


async def test_renders_and_videos_are_never_read(env):
    calls = env(_room(), [_file("r1", "render"), _file("v1", "video"), _file("f1")])
    await vision.estimate_room(PROJECT, ROOM)
    assert [c.args[0] for c in calls.read.await_args_list] == [f"projects/{PROJECT}/f1.jpg"]


async def test_no_more_photos_than_the_configured_cap(env, monkeypatch):
    monkeypatch.setattr(vision.settings, "ROOM_VISION_MAX_PHOTOS", 2)
    calls = env(_room(), [_file("f4"), _file("f3"), _file("f2"), _file("f1")])
    await vision.estimate_room(PROJECT, ROOM)
    assert calls.read.await_count == 2 and calls.difference.await_count == 1


async def test_a_room_without_photos_is_not_measured(env):
    calls = env(_room(), [])
    assert await vision.estimate_room(PROJECT, ROOM) == "no_photos"
    calls.measure.assert_not_awaited()
    calls.repo.update_photo_estimate.assert_not_awaited()


async def test_the_same_photos_are_not_measured_again(env):
    stored = _estimate(_hash(f"projects/{PROJECT}/f2.jpg", f"projects/{PROJECT}/f1.jpg"))
    calls = env(_room(estimate=stored), [_file("f2"), _file("f1")])
    assert await vision.estimate_room(PROJECT, ROOM) == "unchanged"
    calls.measure.assert_not_awaited()
    calls.difference.assert_not_awaited()
    calls.repo.update_photo_estimate.assert_not_awaited()


async def test_an_estimate_that_never_looked_for_windows_is_measured_again(env):
    stored = _estimate(_hash(f"projects/{PROJECT}/f1.jpg"))
    stored.measurements = MEASURES.model_copy(update={"windows": None})
    calls = env(_room(estimate=stored), [_file("f1")])
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    calls.measure.assert_awaited_once()
    assert calls.repo.update_photo_estimate.await_args.args[2].measurements.windows == []


async def test_new_estimate_is_marked_net(env):
    calls = env(_room(), [_file("f1")])
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    assert calls.repo.update_photo_estimate.await_args.args[2].net is True


async def test_gross_estimate_with_same_photos_is_measured_again(env):
    """P0.3: an estimate stored before the fix carries +5%: the same photos are measured again."""
    stored = _estimate(_hash(f"projects/{PROJECT}/f1.jpg"), net=False)
    calls = env(_room(estimate=stored), [_file("f1")])
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    calls.measure.assert_awaited_once()
    assert calls.repo.update_photo_estimate.await_args.args[2].net is True


def test_old_document_without_net_reads_as_gross():
    stored = _estimate("0" * 64).model_dump()
    del stored["net"]
    assert PhotoEstimate.model_validate(stored).net is False


async def test_a_new_photo_measures_the_room_again(env):
    stored = _estimate(_hash(f"projects/{PROJECT}/f1.jpg"))
    calls = env(_room(estimate=stored), [_file("f2"), _file("f1")])
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    calls.measure.assert_awaited_once()


@pytest.mark.parametrize("error", [MeasurementError("no json"), TimeoutError()])
async def test_a_failed_measurement_stores_nothing(env, error):
    calls = env(_room(), [_file("f1")], measure=AsyncMock(side_effect=error))
    assert (await vision.estimate_room(PROJECT, ROOM)).startswith("error")
    calls.repo.update_photo_estimate.assert_not_awaited()


async def test_a_failed_comparison_keeps_the_others(env):
    async def difference(ref, rm, other, om):
        if other.endswith(b"f2.jpg"):  # f3, the newest, is the reference
            raise TimeoutError
        return "parete con finestra"

    calls = env(_room(), [_file("f3"), _file("f2"), _file("f1")], difference=AsyncMock(side_effect=difference))
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    assert calls.repo.update_photo_estimate.await_args.args[2].notes == ["parete con finestra"]


async def test_an_unreadable_photo_is_skipped(env):
    async def read(ref, session_id, **_):
        if ref.endswith("f2.jpg"):
            raise MediaUnavailableError("gone")
        return _bytes(ref), "image/jpeg"

    calls = env(_room(), [_file("f2"), _file("f1")])
    calls.read.side_effect = read
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    calls.measure.assert_awaited_once_with(_bytes(f"projects/{PROJECT}/f1.jpg"), "image/jpeg")


async def test_errors_never_reach_the_chat(env):
    calls = env(_room(), [_file("f1")])
    calls.repo.update_photo_estimate.side_effect = vision.GoogleAPIError("down")
    assert await vision.estimate_room(PROJECT, ROOM) == "error:GoogleAPIError"


# ── Scheduling ──────────────────────────────────────────────────────────────

async def test_one_estimate_per_room_at_a_time(monkeypatch):
    gate = asyncio.Event()

    async def slow(*_args):
        await gate.wait()
        return "ok"

    monkeypatch.setattr(vision, "estimate_room", slow)
    first = vision.schedule_room_vision(PROJECT, ROOM)
    assert first is not None
    assert vision.schedule_room_vision(PROJECT, ROOM) is None
    gate.set()
    await first
    await asyncio.sleep(0)
    again = vision.schedule_room_vision(PROJECT, ROOM)
    assert again is not None
    await again


def test_the_general_room_is_not_measured():
    # "Generale" holds the photos of the whole home, not of one room.
    assert vision.schedule_room_vision(PROJECT, DEFAULT_ROOM_ID) is None


def test_nothing_is_scheduled_when_disabled(monkeypatch):
    monkeypatch.setattr(vision.settings, "ROOM_VISION_ENABLED", False)
    assert vision.schedule_room_vision(PROJECT, ROOM) is None


def _ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.session.id = PROJECT
    ctx.user_id = "uid"
    ctx.state = {}
    return ctx


async def test_picking_a_room_starts_its_estimate():
    ok = {"status": "success", "room_id": ROOM, "label": "Soggiorno", "room_type": "soggiorno"}
    context = _ctx()
    with patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)), \
         patch.object(tools.room_tools, "select_room", new=AsyncMock(return_value=(ok, [_room()]))), \
         patch.object(tools, "measure_or_wait") as measure:
        await tools.select_room(name="Soggiorno", room_type="soggiorno", session_id=PROJECT, tool_context=context)
    measure.assert_called_once_with(context, PROJECT, ROOM)


async def test_a_failed_pick_starts_nothing():
    with patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)), \
         patch.object(tools.room_tools, "select_room", new=AsyncMock(return_value=({"status": "error"}, []))), \
         patch.object(tools, "measure_or_wait") as measure:
        await tools.select_room(name="x", room_type="altro", session_id=PROJECT, tool_context=_ctx())
    measure.assert_not_called()


@pytest.mark.parametrize(("status", "asked"), [("success", [(PROJECT, ROOM)]), ("error", [])])
async def test_filing_a_photo_asks_the_estimate_of_its_room(status, asked):
    """24 Dec 2026: select_room and assign_media_to_room called together. The pick found
    no photo yet, and the room was measured only by the quote, 44 s later."""
    with patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)), \
         patch.object(tools.room_tools, "assign_media", new=AsyncMock(return_value={"status": status})), \
         patch.object(tools, "measure_or_wait") as measure:
        await tools.assign_media_to_room(file_id="f1", room_id=ROOM, session_id="another", tool_context=_ctx())
    assert [c.args[1:] for c in measure.call_args_list] == asked


async def test_photos_filed_together_measure_only_the_reference(env):
    """The first photo filed starts the estimate; the second, newer, is filed while the
    first is being read: only the newer one, the reference, is measured."""
    calls = env(_room(), [_file("f1")])
    reading, filed = asyncio.Event(), asyncio.Event()

    async def read(ref, session_id, **_):
        reading.set()
        await filed.wait()
        return _bytes(ref), "image/jpeg"

    calls.read.side_effect = read
    task = vision.schedule_room_vision(PROJECT, ROOM)
    assert task is not None
    await reading.wait()
    calls.repo.files_for_room.return_value = [_file("f2"), _file("f1")]
    assert vision.schedule_room_vision(PROJECT, ROOM) is None
    filed.set()
    await task
    calls.measure.assert_awaited_once_with(_bytes(f"projects/{PROJECT}/f2.jpg"), "image/jpeg")
    assert calls.repo.update_photo_estimate.await_args.args[2].notes == ["nota f1"]


async def test_a_photo_moved_away_while_measured_leaves_no_estimate(env):
    """"Non è il bagno, è la cucina": the old room must not get the kitchen's measures."""
    calls = env(_room(), [_file("f1")])

    async def measure(*_args):
        calls.repo.files_for_room.return_value = []
        return MEASURES

    calls.measure.side_effect = measure
    assert await vision.estimate_room(PROJECT, ROOM) == "no_photos"
    calls.repo.update_photo_estimate.assert_not_awaited()


async def test_a_newer_photo_filed_while_measuring_becomes_the_reference_at_once(env):
    """No comparison with the old reference, and no estimate of it stored."""
    calls = env(_room(), [_file("f2"), _file("f1")])

    async def measure(*_args):
        calls.repo.files_for_room.return_value = [_file("f3"), _file("f2"), _file("f1")]
        return MEASURES

    calls.measure.side_effect = measure
    assert await vision.estimate_room(PROJECT, ROOM) == "ok"
    ref = _bytes(f"projects/{PROJECT}/f3.jpg")
    assert [c.args[0] for c in calls.difference.await_args_list] == [ref, ref]
    calls.repo.update_photo_estimate.assert_awaited_once()


# ── Asking for a measure: only when the photos can still add something ──────

def _room_with_given_measures() -> RoomSchema:
    spec = RoomInterventionSpec(library_version="1", generated_at=utc_now(), measures=[
        StoredMeasure(name="mq", value=18, source="confirmed"),
        StoredMeasure(name="mq_pareti", value=42, source="confirmed"),
    ])
    return _room().model_copy(update={"intervention_spec": spec})


async def _requested(*texts: str) -> None:
    task = vision.request_room_vision(PROJECT, ROOM, texts)
    assert task is not None
    await task


async def test_a_room_never_measured_is_measured_on_request(env):
    calls = env(_room(), [_file("f1")])
    await _requested("vorrei un preventivo")
    calls.measure.assert_awaited_once()
    calls.repo.update_photo_estimate.assert_awaited_once()


async def test_a_valid_estimate_is_not_read_again(env):
    calls = env(_room(estimate=_estimate("0" * 64)), [_file("f1")])
    await _requested("vorrei un preventivo")
    calls.read.assert_not_awaited()
    calls.measure.assert_not_awaited()


async def test_a_photo_uploaded_after_the_estimate_is_read(env):
    """A photo sent with the room's chip is filed at upload: the estimate is not cleared."""
    stored = _estimate(_hash(f"projects/{PROJECT}/f1.jpg"))
    newer = {**_file("f2"), "uploadedAt": stored.at + timedelta(seconds=1)}
    calls = env(_room(estimate=stored), [newer, {**_file("f1"), "uploadedAt": stored.at - timedelta(minutes=1)}])
    await _requested("vorrei un preventivo")
    calls.measure.assert_awaited_once()


@pytest.mark.parametrize("flaw", [{"net": False}, {"measurements": MEASURES.model_copy(update={"windows": None})}])
async def test_an_incomplete_estimate_is_made_again(env, flaw):
    stored = _estimate(_hash(f"projects/{PROJECT}/f1.jpg")).model_copy(update=flaw)
    calls = env(_room(estimate=stored), [_file("f1")])
    await _requested("vorrei un preventivo")
    calls.measure.assert_awaited_once()


async def test_given_measures_need_no_photo(env):
    calls = env(_room_with_given_measures(), [_file("f1")])
    await _requested("rifare il pavimento, sono 18 mq")
    calls.read.assert_not_awaited()
    calls.measure.assert_not_awaited()


async def test_window_work_reads_the_photo_with_the_measures_given(env):
    calls = env(_room_with_given_measures(), [_file("f1")])
    await _requested("sono 18 mq", "cambio le finestre")
    calls.measure.assert_awaited_once()


@pytest.mark.parametrize("error", [vision.GoogleAPIError("down"), vision.RoomNotFoundError(PROJECT, ROOM)])
async def test_an_unreadable_room_never_raises(env, caplog, error):
    calls = env(_room(), [_file("f1")])
    calls.repo.require_room.side_effect = error
    await _requested("vorrei un preventivo")
    calls.measure.assert_not_awaited()
    assert [r.levelname for r in caplog.records if "[RoomVision]" in r.message] == ["WARNING"]


def test_the_general_room_is_never_requested():
    assert vision.request_room_vision(PROJECT, DEFAULT_ROOM_ID, ["preventivo"]) is None


# ── Every room at a quote turn: few reads ───────────────────────────────────

async def _rooms_requested(rooms: dict, *texts: str) -> None:
    task = vision.request_rooms_vision(PROJECT, rooms, texts)
    assert task is not None
    await task


def _uploaded(file_id: str, seconds: float, room_id: str = ROOM) -> dict:
    return {**_file(file_id), "roomId": room_id, "uploadedAt": utc_now() + timedelta(seconds=seconds)}


def _time_passes(monkeypatch, seconds: float) -> None:
    now = vision.monotonic()
    monkeypatch.setattr(vision, "monotonic", lambda: now + seconds + 1)


async def test_measured_rooms_cost_one_query_for_the_whole_home(env):
    calls, now = env(_room(), []), utc_now()
    older = now - timedelta(days=2)
    await _rooms_requested({ROOM: now, "r_bagno": older}, "vorrei un preventivo")
    calls.repo.require_room.assert_not_awaited()
    calls.repo.files_for_room.assert_not_awaited()
    calls.repo.photos_uploaded_after.assert_awaited_once_with(PROJECT, older)


async def test_photos_already_considered_are_not_read_again(env):
    """The next turn asks only for the photos uploaded after the last look, less a margin:
    an upload is dated before it can be read, and by another clock."""
    calls, before = env(_room(), []), utc_now()
    rooms = {ROOM: before - timedelta(days=2)}
    await _rooms_requested(rooms, "vorrei un preventivo")
    await _rooms_requested(rooms, "sono 18 mq")
    asked_from = calls.repo.photos_uploaded_after.await_args.args[1]
    assert before - vision._UPLOAD_MARGIN <= asked_from < before


async def test_only_the_room_with_a_new_photo_is_asked(env):
    """Room B was measured after its photo: the photo is not new for it."""
    calls = env(_room(), [_file("f1")])
    calls.repo.photos_uploaded_after.return_value = [_uploaded("f1", -60), _uploaded("b1", -60, "r_bagno")]
    rooms = {ROOM: utc_now() - timedelta(hours=1), "r_bagno": utc_now()}
    await _rooms_requested(rooms, "vorrei un preventivo")
    assert {c.args[1] for c in calls.repo.require_room.await_args_list} == {ROOM}
    calls.measure.assert_awaited_once()


async def test_a_photo_without_a_room_asks_nothing(env):
    calls = env(_room(), [])
    calls.repo.photos_uploaded_after.return_value = [{**_file("f1"), "uploadedAt": utc_now()}]
    await _rooms_requested({ROOM: utc_now() - timedelta(hours=1)}, "vorrei un preventivo")
    calls.repo.require_room.assert_not_awaited()


async def test_a_room_without_photos_is_asked_once(env):
    calls = env(_room(), [])
    await _rooms_requested({ROOM: None}, "vorrei un preventivo")
    calls.repo.require_room.reset_mock()
    await _rooms_requested({ROOM: None}, "sono 18 mq")
    calls.repo.require_room.assert_not_awaited()


async def test_a_new_photo_is_asked_at_once_after_the_mark(env):
    calls = env(_room(), [])
    await _rooms_requested({ROOM: None}, "vorrei un preventivo")
    calls.repo.files_for_room.return_value = [_file("f1")]
    calls.repo.photos_uploaded_after.return_value = [_uploaded("f1", 1)]
    await _rooms_requested({ROOM: None}, "ecco la foto")
    calls.measure.assert_awaited_once()


async def test_a_failed_measurement_is_asked_again_after_a_minute(env, monkeypatch):
    calls = env(_room(), [_file("f1")], measure=AsyncMock(side_effect=MeasurementError("bad reply")))
    await _rooms_requested({ROOM: None}, "vorrei un preventivo")
    calls.repo.require_room.reset_mock()
    await _rooms_requested({ROOM: None}, "sono 18 mq")
    calls.repo.require_room.assert_not_awaited()
    _time_passes(monkeypatch, vision._RETRY_SECONDS)
    await _rooms_requested({ROOM: None}, "allora?")
    calls.repo.require_room.assert_awaited()


@pytest.mark.parametrize("failing", ["require_room", "measure"])
async def test_a_new_photo_of_a_measured_room_that_failed_is_asked_again(env, monkeypatch, failing):
    """The room keeps its old estimate, and the photo was already seen: only the mark knows."""
    old = utc_now() - timedelta(hours=1)
    calls = env(_room(), [_file("f1")])
    calls.repo.photos_uploaded_after.return_value = [_uploaded("f1", -60)]
    failure = vision.GoogleAPIError("down") if failing == "require_room" else MeasurementError("bad reply")
    broken = calls.repo.require_room if failing == "require_room" else calls.measure
    broken.side_effect = failure
    await _rooms_requested({ROOM: old}, "vorrei un preventivo")
    broken.side_effect = None
    calls.repo.photos_uploaded_after.return_value = []
    photo_measurement._paused.clear()
    calls.measure.reset_mock()
    _time_passes(monkeypatch, vision._RETRY_SECONDS)
    await _rooms_requested({ROOM: old}, "allora?")
    calls.measure.assert_awaited_once()


async def test_a_room_without_photos_is_asked_again_after_ten_minutes(env, monkeypatch):
    """An old photo moved there keeps its upload time: no query finds it."""
    calls = env(_room(), [])
    await _rooms_requested({ROOM: None}, "vorrei un preventivo")
    calls.repo.files_for_room.return_value = [_file("f1")]
    _time_passes(monkeypatch, vision._ASKED_SECONDS)
    await _rooms_requested({ROOM: None}, "allora?")
    calls.measure.assert_awaited_once()


async def test_a_measured_room_that_lost_its_estimate_is_asked_at_once(env):
    """Moving a photo clears the estimate of both rooms."""
    calls = env(_room(), [_file("f1")])
    await _rooms_requested({ROOM: None}, "vorrei un preventivo")
    calls.repo.files_for_room.return_value = [_file("f2")]
    await _rooms_requested({ROOM: None}, "quella foto era del bagno")
    assert calls.measure.await_count == 2


def test_projects_left_alone_are_forgotten(monkeypatch):
    vision._asked_for("old")
    _time_passes(monkeypatch, vision._FORGET_SECONDS)
    vision._asked_for(PROJECT)
    assert list(vision._asked) == [PROJECT]


async def test_windows_named_after_the_mark_ask_the_room_once_more(env):
    calls = env(_room_with_given_measures(), [_file("f1")])
    await _rooms_requested({ROOM: None}, "sono 18 mq")
    calls.measure.assert_not_awaited()
    await _rooms_requested({ROOM: None}, "sono 18 mq", "cambio le finestre")
    calls.measure.assert_awaited_once()
    calls.repo.require_room.reset_mock()
    await _rooms_requested({ROOM: utc_now()}, "sono 18 mq", "cambio le finestre", "sono due")
    calls.repo.require_room.assert_not_awaited()


async def test_new_photos_not_read_never_raise_and_are_looked_for_again(env, caplog):
    calls, old = env(_room(), [_file("f1")]), utc_now() - timedelta(hours=1)
    calls.repo.photos_uploaded_after.side_effect = vision.GoogleAPIError("down")
    await _rooms_requested({ROOM: old}, "vorrei un preventivo")
    assert [r.levelname for r in caplog.records if "[RoomVision]" in r.message] == ["WARNING"]
    calls.repo.photos_uploaded_after.side_effect = None
    await _rooms_requested({ROOM: old}, "sono 18 mq")
    assert calls.repo.photos_uploaded_after.await_args.args[1] == old


def test_no_room_or_vision_off_asks_nothing(monkeypatch):
    assert vision.request_rooms_vision(PROJECT, {}, ["preventivo"]) is None
    monkeypatch.setattr(vision.settings, "ROOM_VISION_ENABLED", False)
    assert vision.request_rooms_vision(PROJECT, {ROOM: None}, ["preventivo"]) is None


def test_only_a_complete_estimate_dates_the_room():
    stored = _estimate("0" * 64)
    assert vision.measured_at(_room(estimate=stored)) == stored.at
    assert vision.measured_at(_room(estimate=_estimate("0" * 64, net=False))) is None
    assert vision.measured_at(_room()) is None


async def test_the_photos_uploaded_after_a_moment(monkeypatch):
    db, moment = FakeDb(), utc_now()
    files = ("projects", PROJECT, "files")
    db.docs[(*files, "old")] = {"type": "image", "uploadedAt": moment}
    db.docs[(*files, "new")] = {"type": "image", "roomId": ROOM, "uploadedAt": moment + timedelta(seconds=1)}
    db.docs[(*files, "render")] = {"type": "render", "roomId": ROOM, "uploadedAt": moment + timedelta(seconds=1)}
    monkeypatch.setattr(room_repository, "get_async_firestore_client", lambda: db)
    assert [f["id"] for f in await RoomRepository().photos_uploaded_after(PROJECT, moment)] == ["new"]


# ── Reuse: quote and brief ──────────────────────────────────────────────────

async def test_the_quote_reuses_the_stored_estimate(monkeypatch):
    """After a restart the in-memory cache is empty: the stored estimate is used."""
    monkeypatch.setattr(quote_tools.settings, "FIREBASE_STORAGE_BUCKET", "b")
    monkeypatch.setattr(quote_tools, "session_media_path", lambda ref, sid: ref)
    monkeypatch.setattr(quote_tools, "download_session_media", _read)
    measure = AsyncMock(return_value=MEASURES)
    monkeypatch.setattr(photo_measurement, "measure_room_from_photo", measure)
    stored = _estimate("0" * 64, notes=["parete con finestra"])
    measured = await quote_tools._run_measurement_vision([f"projects/{PROJECT}/f1.jpg"], PROJECT, stored=stored)
    measure.assert_not_awaited()
    assert "18.0 mq" in measured.block and "parete con finestra" in measured.block
    assert measured.measurements == MEASURES


async def test_gross_stored_estimate_is_not_reused(monkeypatch):
    """P0.3: an estimate stored before the fix (+5%) is measured again, never reused."""
    monkeypatch.setattr(quote_tools, "session_media_path", lambda ref, sid: ref)
    monkeypatch.setattr(quote_tools, "download_session_media", _read)
    measure = AsyncMock(return_value=MEASURES)
    monkeypatch.setattr(photo_measurement, "measure_room_from_photo", measure)
    stored = _estimate("0" * 64, net=False)
    measured = await quote_tools._run_measurement_vision([f"projects/{PROJECT}/f1.jpg"], PROJECT, stored=stored)
    measure.assert_awaited_once()
    assert measured.measurements == MEASURES


async def test_the_quote_measures_when_the_stored_estimate_is_of_another_photo(monkeypatch):
    monkeypatch.setattr(quote_tools, "session_media_path", lambda ref, sid: ref)
    monkeypatch.setattr(quote_tools, "download_session_media", _read)
    measure = AsyncMock(return_value=MEASURES)
    monkeypatch.setattr(photo_measurement, "measure_room_from_photo", measure)
    stored = _estimate("0" * 64, reference="f9")
    await quote_tools._run_measurement_vision([f"projects/{PROJECT}/f1.jpg"], PROJECT, stored=stored)
    measure.assert_awaited_once()


async def test_the_quote_and_the_room_estimate_share_one_measurement(env, monkeypatch):
    """9 Dec 2026: a draft and the room's estimate measured the same photo at the same time."""
    release = asyncio.Event()

    async def slow(*_args):
        await release.wait()
        return MEASURES

    calls = env(_room(), [_file("f1")], measure=AsyncMock(side_effect=slow))
    monkeypatch.setattr(quote_tools, "session_media_path", lambda ref, sid: ref)
    monkeypatch.setattr(quote_tools, "download_session_media", _read)
    both = asyncio.gather(
        vision.estimate_room(PROJECT, ROOM),
        quote_tools._run_measurement_vision([f"projects/{PROJECT}/f1.jpg"], PROJECT),
    )
    await asyncio.sleep(0.01)
    release.set()
    outcome, measured = await both
    assert outcome == "ok" and measured.measurements == MEASURES
    calls.measure.assert_awaited_once()


async def test_the_other_photos_notes_reach_the_quote_after_a_measurement(env, monkeypatch):
    """The stored estimate of this photo says more than the bare measurement in memory."""
    env(_room(), [_file("f1")])
    monkeypatch.setattr(quote_tools, "session_media_path", lambda ref, sid: ref)
    monkeypatch.setattr(quote_tools, "download_session_media", _read)
    photo = [f"projects/{PROJECT}/f1.jpg"]
    await quote_tools._run_measurement_vision(photo, PROJECT)
    stored = _estimate("0" * 64, notes=["parete con finestra"])
    assert "parete con finestra" in (await quote_tools._run_measurement_vision(photo, PROJECT, stored=stored)).block


def test_the_brief_shows_the_estimate_as_an_estimate():
    lines = brief_lines(_room(estimate=_estimate("0" * 64)))
    line = next(x for x in lines if "foto" in x)
    assert "stima" in line.casefold() and "18" in line and "42" in line
    assert not any(x.startswith("- Pavimento (mq)") for x in lines)  # not the client's value


def test_the_estimate_stays_out_of_the_api():
    room = _room(estimate=_estimate("0" * 64))
    assert "photo_estimate" not in room.model_dump() and "photo_estimate" not in room.model_dump_json()


def test_an_unreadable_estimate_reads_as_none():
    now = utc_now()
    room = RoomSchema.model_validate({
        "room_id": ROOM, "label": "Soggiorno", "room_type": "soggiorno", "created_at": now, "updated_at": now,
        "photo_estimate": {"source_hash": "x", "future_field": 1},
    })
    assert room.photo_estimate is None


def test_the_estimate_rejects_a_bad_hash():
    with pytest.raises(ValidationError):
        PhotoEstimate(source_hash="x", reference_hash="0" * 64, measurements=MEASURES, at=utc_now())


async def test_the_estimate_is_stored_for_the_room_and_read_back(monkeypatch):
    monkeypatch.setattr(transactions, "run_transaction", run_fake_transaction)
    with patch.object(room_repository, "get_async_firestore_client", return_value=FakeDb()):
        repo = RoomRepository()
        room = await repo.create_room(PROJECT, RoomCreate(label="Soggiorno", room_type="soggiorno"))
        estimate = _estimate("0" * 64, notes=["parete con finestra"])
        await repo.update_photo_estimate(PROJECT, room.room_id, estimate)
        stored = await repo.get_room(PROJECT, room.room_id)
    assert stored is not None and stored.photo_estimate == estimate and stored.label == "Soggiorno"


# ── Review fixes: a stale estimate, a pick while measuring ─────────────────

async def test_a_room_left_without_photos_loses_its_estimate(env):
    calls = env(_room(estimate=_estimate("0" * 64)), [])
    assert await vision.estimate_room(PROJECT, ROOM) == "no_photos"
    calls.repo.update_photo_estimate.assert_awaited_once_with(PROJECT, ROOM, None)


async def test_moving_a_photo_clears_the_estimate_of_both_rooms(monkeypatch):
    monkeypatch.setattr(transactions, "run_transaction", run_fake_transaction)
    db = FakeDb()
    with patch.object(room_repository, "get_async_firestore_client", return_value=db):
        repo = RoomRepository()
        living = await repo.create_room(PROJECT, RoomCreate(label="Soggiorno", room_type="soggiorno"))
        bath = await repo.create_room(PROJECT, RoomCreate(label="Bagno", room_type="bagno"))
        for room in (living, bath):
            await repo.update_photo_estimate(PROJECT, room.room_id, _estimate("0" * 64))
        db.put("projects", PROJECT, "files", "f1", {"type": "image", "roomId": bath.room_id})
        await repo.assign_file_to_room(PROJECT, "f1", living.room_id)
        rooms = [await repo.get_room(PROJECT, r.room_id) for r in (living, bath)]
    assert [r.photo_estimate for r in rooms if r is not None] == [None, None]


@pytest.mark.parametrize("file_type", ["render", "video"])
async def test_filing_a_render_or_a_video_keeps_the_estimate(monkeypatch, file_type):
    monkeypatch.setattr(transactions, "run_transaction", run_fake_transaction)
    db = FakeDb()
    with patch.object(room_repository, "get_async_firestore_client", return_value=db):
        repo = RoomRepository()
        room = await repo.create_room(PROJECT, RoomCreate(label="Bagno", room_type="bagno"))
        await repo.update_photo_estimate(PROJECT, room.room_id, _estimate("0" * 64))
        db.put("projects", PROJECT, "files", "m1", {"type": file_type})
        await repo.assign_file_to_room(PROJECT, "m1", room.room_id)
        stored = await repo.get_room(PROJECT, room.room_id)
    assert stored is not None and stored.photo_estimate is not None


async def test_the_quote_brief_leaves_the_estimate_to_the_measures_block():
    """The quote reads the estimate only through _run_measurement_vision (same photo):
    in its brief an outdated one would contradict the new measurement."""
    block = quote_tools._brief_block(_room(estimate=_estimate("0" * 64)))
    assert "Stima da foto" not in block


async def test_a_new_room_is_not_measured_when_created():
    """Rule 2bis creates the rooms in the listing turn, before their photos are filed."""
    ok = {"status": "success", "room_id": ROOM, "label": "Soggiorno", "room_type": "soggiorno", "created": True}
    with patch.object(tools, "is_anonymous_user", new=AsyncMock(return_value=False)), \
         patch.object(tools.room_tools, "select_room", new=AsyncMock(return_value=(ok, [_room()]))), \
         patch.object(tools, "measure_or_wait") as measure:
        await tools.select_room(name="Soggiorno", room_type="soggiorno", session_id=PROJECT, tool_context=_ctx())
    measure.assert_not_called()


async def test_a_pick_while_measuring_measures_again_afterwards(monkeypatch):
    gate = asyncio.Event()
    runs: list[int] = []

    async def slow(*_args):
        runs.append(1)
        if len(runs) == 1:
            await gate.wait()
        return "ok"

    monkeypatch.setattr(vision, "estimate_room", slow)
    task = vision.schedule_room_vision(PROJECT, ROOM)
    assert task is not None
    await asyncio.sleep(0)
    assert vision.schedule_room_vision(PROJECT, ROOM) is None  # photos filed meanwhile
    gate.set()
    await task
    assert len(runs) == 2


def test_the_brief_hides_an_estimate_made_before_p03():
    """A gross estimate (+5%) is not shown to the chat agent: the room is measured again."""
    lines = brief_lines(_room(estimate=_estimate("0" * 64, net=False)))
    assert not any("foto" in x for x in lines)
