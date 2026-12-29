"""Phase 140: MeasureRoom (a model call that reads the room's photo) runs only when the
room's measures are not already given by the client: the quote is not made to wait for
a photo estimate nobody needs, and the client is not asked twice for a value."""
import hashlib
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from src.schemas.intervention_spec import RoomInterventionSpec, StoredMeasure, StoredMeasureSource
from src.schemas.room import PhotoEstimate, RoomBrief, RoomSchema
from src.schemas.windows import StoredWindow
from src.services.insight_engine import InsightAnalysis, PackageChoice
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from src.vision.measure_room import PhotoWindow, RoomMeasurements
from tests.unit.test_room_quote import ANALYSES, FILES, HISTORY, _project, _quote

NOW = datetime(2026, 11, 20, tzinfo=UTC)


def _bagno(brief: RoomBrief | None = None, spec: RoomInterventionSpec | None = None) -> RoomSchema:
    now = utc_now()
    return RoomSchema(
        room_id="bagno1", label="Bagno", room_type="bagno", created_at=now, updated_at=now,
        reference_photo_id="f_bagno_old", brief=brief or RoomBrief(), intervention_spec=spec,
    )


def _spec(*measures: tuple[str, StoredMeasureSource], missing: tuple[str, ...] = ()) -> RoomInterventionSpec:
    return RoomInterventionSpec(
        measures=[StoredMeasure(name=name, value=6, source=source) for name, source in measures],
        missing_measures=list(missing), library_version="2.1.0", generated_at=NOW,
    )


async def _measured_rooms(room: RoomSchema) -> int:
    """How many times the photo was measured for the bathroom of a chat with only that room."""
    rooms = [room]
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=rooms, files=files, history=history, analyses={"Bagno": ANALYSES["Bagno"]}) as mocks:
        await _quote()
    return mocks["measure"].await_count


async def test_a_room_whose_measures_the_client_gave_is_not_measured() -> None:
    spec = _spec(("mq", "declared"), ("mq_pareti", "declared"))
    assert await _measured_rooms(_bagno(spec=spec)) == 0


async def test_a_confirmed_measure_counts_as_given() -> None:
    assert await _measured_rooms(_bagno(spec=_spec(("mq", "confirmed")))) == 0


async def test_a_room_still_missing_a_measure_is_measured() -> None:
    spec = _spec(("mq", "declared"), missing=("mq_pareti",))
    assert await _measured_rooms(_bagno(spec=spec)) == 1


@pytest.mark.parametrize("source", ["photo", "estimated"])
async def test_measures_read_from_a_photo_are_not_the_clients(source: StoredMeasureSource) -> None:
    assert await _measured_rooms(_bagno(spec=_spec(("mq", source), ("mq_pareti", source)))) == 1


async def test_dimensions_on_the_brief_cover_the_main_measures_without_a_spec() -> None:
    assert await _measured_rooms(_bagno(brief=RoomBrief(length_m=4, width_m=5))) == 0


async def test_a_floor_alone_on_the_brief_does_not_cover_the_walls() -> None:
    assert await _measured_rooms(_bagno(brief=RoomBrief(floor_mq=6))) == 1


async def test_a_room_without_measures_is_measured() -> None:
    assert await _measured_rooms(_bagno()) == 1


async def test_the_spec_stored_by_the_quote_tells_the_calculated_measures() -> None:
    room = _bagno(brief=RoomBrief(length_m=4, width_m=5))
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=[room], files=files, history=history, analyses={"Bagno": ANALYSES["Bagno"]}) as mocks:
        await _quote()
    stored = mocks["store"].written["bagno1"]
    assert {m.name: m.source for m in stored.measures}["mq"] == "calculated"


async def _warnings_for(brief: RoomBrief) -> list[str]:
    room = _bagno(brief=brief)
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=[room], files=files, history=history, analyses={"Bagno": ANALYSES["Bagno"]}) as mocks:
        await _quote()
    request = mocks["saved"].await_args.args[3]
    return [w.message for w in request.ai_warnings if w.kind == "admin_check" and w.room_id == "bagno1"]


async def test_calculated_walls_and_an_assumed_height_are_told_to_the_team() -> None:
    messages = await _warnings_for(RoomBrief(length_m=4, width_m=5))
    assert any("lorde" in m and "porte e finestre" in m for m in messages)
    assert any("altezza" in m.lower() and "2,70" in m for m in messages)


async def test_a_given_height_is_not_an_assumption() -> None:
    messages = await _warnings_for(RoomBrief(length_m=4, width_m=5, height_m=3))
    assert any("lorde" in m for m in messages)
    assert not any("altezza" in m.lower() and "2,70" in m for m in messages)


async def test_no_calculation_no_note() -> None:
    # Only the check on a price of the bathroom's analysis: nothing about calculated or assumed measures.
    assert await _warnings_for(RoomBrief(floor_mq=6, walls_mq=20)) == ["Protezioni: prezzo mai discusso con il tecnico"]


def _stored_estimate(*, net: bool = True) -> PhotoEstimate:
    return PhotoEstimate(
        source_hash="a" * 64, reference_hash=hashlib.sha256(b"photo").hexdigest(), at=utc_now(), net=net,
        measurements=RoomMeasurements(
            room_type="bagno", estimated_floor_mq=5.5, estimated_walls_mq=21.0,
            estimated_ceiling_mq=5.5, estimated_perimeter_ml=9.0,
        ),
    )


async def _context_of(room: RoomSchema) -> str:
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=[room], files=files, history=history, analyses={"Bagno": ANALYSES["Bagno"]}) as mocks:
        await _quote()
    return mocks["analyze"].await_args.args[0][0]["content"]


async def test_skipping_the_measurement_still_gives_the_model_the_stored_photo_estimate() -> None:
    """A skipped model call must not hide what the photos already gave (walls, windows)."""
    room = _bagno(spec=_spec(("mq", "declared")))
    room = room.model_copy(update={"photo_estimate": _stored_estimate()})
    context = await _context_of(room)
    assert "21.0" in context  # the stored estimate's walls


async def test_a_gross_stored_estimate_is_not_given_to_the_model() -> None:
    """P0.3: an estimate stored before the fix carries +5%: never used, not even as text."""
    room = _bagno(spec=_spec(("mq", "declared"), ("mq_pareti", "declared")))
    room = room.model_copy(update={"photo_estimate": _stored_estimate(net=False)})
    assert "21.0" not in await _context_of(room)


async def test_the_photo_measures_reach_the_spec_as_data() -> None:
    """P0.3: the photo's floor reaches the resolver even when the model does not copy it."""
    floor = InsightAnalysis(summary="Pavimento nuovo", packages=[PackageChoice(assembly_id="ASM-PAVIMENTO")])
    photo = RoomMeasurements(
        room_type="bagno", estimated_floor_mq=6.0, estimated_walls_mq=20.0,
        estimated_ceiling_mq=6.0, estimated_perimeter_ml=10.0,
    )
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=[_bagno()], files=files, history=history, analyses={"Bagno": floor}) as mocks:
        mocks["measure"].return_value = quote_tools._Measurement("\n\n## Misure", photo)
        await _quote()
    measures = {m.name: (m.value, m.source) for m in mocks["store"].written["bagno1"].measures}
    assert measures["mq"] == (6.0, "photo")
    assert measures["mq_pareti"] == (27.0, "photo")


async def test_the_quote_model_is_not_given_the_dimensions_to_calculate_with() -> None:
    """The code derives floor, perimeter and walls: the model's own arithmetic would outrank it."""
    context = await _context_of(_bagno(brief=RoomBrief(length_m=4, width_m=5, height_m=3, floor_mq=None)))
    assert "Lunghezza" not in context and "Larghezza" not in context


async def test_the_calculated_notes_are_kept_on_the_spec_for_the_card_recalculation() -> None:
    room = _bagno(brief=RoomBrief(length_m=4, width_m=5))
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=[room], files=files, history=history, analyses={"Bagno": ANALYSES["Bagno"]}) as mocks:
        await _quote()
    checks = mocks["store"].written["bagno1"].admin_checks
    assert any(c.measure == "mq_pareti" and "lorde" in c.message for c in checks)


async def test_no_calculated_note_once_the_client_confirmed_the_walls() -> None:
    from_card = _spec(("mq_pareti", "confirmed"))
    room = _bagno(brief=RoomBrief(length_m=4, width_m=5), spec=from_card)
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(
        rooms=[room], files=files, history=history, analyses={"Bagno": ANALYSES["Bagno"]}, specs={"bagno1": from_card}
    ) as mocks:
        await _quote()
    request = mocks["saved"].await_args.args[3]
    assert not [w for w in request.ai_warnings if "lorde" in w.message]
    assert not [c for c in mocks["store"].written["bagno1"].admin_checks if "lorde" in c.message]


async def test_the_old_spec_of_a_cleared_room_does_not_skip_the_measurement() -> None:
    """Review finding (PR 3): what the client confirmed before the clear no longer counts."""
    room = _bagno(spec=_spec(("mq", "confirmed"), ("mq_pareti", "confirmed"))).model_copy(update={"cleared_at": NOW})
    assert await _measured_rooms(room) == 1


@pytest.mark.parametrize(("net", "covered"), [(False, True), (False, False), (True, False)])
async def test_a_gross_stored_estimate_is_measured_again_in_the_background(net: bool, covered: bool) -> None:
    """P0.3: the quote does not write the estimate back: the room's own measurement does,
    so the next quote finds a net one instead of measuring the photo again."""
    spec = _spec(("mq", "declared"), ("mq_pareti", "declared")) if covered else None
    room = _bagno(spec=spec).model_copy(update={"photo_estimate": _stored_estimate(net=net)})
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=[room], files=files, history=history, analyses={"Bagno": ANALYSES["Bagno"]}) as mocks:
        await _quote()
    assert [c.args[1] for c in mocks["schedule"].call_args_list] == ([] if net else ["bagno1"])


# ── Windows: computed by the code, they never stop the draft ──


_FLOOR_SIZE = [{"name": "mq", "value": 6, "source": "declared"}]


def _windows_analysis(*packages: str, **fields: Any) -> InsightAnalysis:
    return InsightAnalysis.model_validate({
        "summary": "Finestre",
        "packages": [{"assembly_id": p, "conditions": []} for p in packages or ("ASM-INFISSI",)], **fields,
    })


def _photo_of(*windows: PhotoWindow) -> RoomMeasurements:
    return _stored_estimate().measurements.model_copy(update={"confidence_score": 0.8, "windows": list(windows)})


async def _window_quote(
    analysis: InsightAnalysis, spec: RoomInterventionSpec | None = None, photo: RoomMeasurements | None = None,
) -> dict[str, Any]:
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=[_bagno(spec=spec)], files=files, history=history, analyses={"Bagno": analysis},
                  specs={"bagno1": spec} if spec else None) as mocks:
        if photo is not None:
            mocks["measure"].return_value = quote_tools._Measurement("", photo)
        await _quote()
    assert mocks["saved"].await_count == 1, "the draft was stopped"
    quote, request = mocks["saved"].await_args.args[2:4]
    return {
        "qty": {i.sku: i.qty for i in quote.items if i.room_id == "bagno1"}, "request": request,
        "spec": mocks["store"].written["bagno1"],
    }


async def test_unknown_windows_do_not_stop_the_draft() -> None:
    built = await _window_quote(_windows_analysis())

    assert built["qty"]["INF-FIN-003"] == 1.4
    spec = built["spec"]
    assert spec.missing_measures == [] and not any(m.name == "n_finestre" for m in spec.measures)
    assert [(w.kind, w.count, w.size_source) for w in spec.windows] == [("finestra", 1, "reserve")]


async def test_the_rows_of_the_chat_are_stored_and_priced() -> None:
    built = await _window_quote(_windows_analysis(windows=[{"kind": "finestra", "count": 2, "width_m": 1.2,
                                                           "height_m": 1.4, "opening": "battente"}]))

    assert built["qty"]["INF-FIN-003"] == 3.36
    assert [(w.count, w.width_m, w.size_source) for w in built["spec"].windows] == [(2, 1.2, "declared")]


async def test_the_stored_rows_hold_when_the_analysis_says_nothing() -> None:
    row = StoredWindow(kind="finestra", count=2, width_m=1.2, height_m=1.4, opening="battente",
                       size_source="declared", count_source="declared")
    spec = RoomInterventionSpec(windows=[row], library_version="3.1.0", generated_at=NOW)

    built = await _window_quote(_windows_analysis(), spec)

    assert built["qty"]["INF-FIN-003"] == 3.36 and built["spec"].windows == [row]


async def test_a_chat_that_contradicts_the_card_warns_the_team() -> None:
    row = StoredWindow(kind="finestra", count=2, width_m=1.2, height_m=1.4, opening="battente",
                       size_source="confirmed", count_source="confirmed")
    spec = RoomInterventionSpec(windows=[row], library_version="3.1.0", generated_at=NOW)

    built = await _window_quote(_windows_analysis(windows=[{"kind": "finestra", "count": 3}]), spec)

    assert built["qty"]["INF-FIN-003"] == 3.36 and built["spec"].windows == [row]
    [check] = [c for c in built["spec"].admin_checks if c.measure == "n_finestre"]
    assert "3 finestre" in check.message and "scheda" in check.message


async def test_the_reply_opens_with_the_windows_of_the_card() -> None:
    row = StoredWindow(kind="finestra", count=2, width_m=1.2, height_m=1.4, opening="battente",
                       size_source="confirmed", count_source="confirmed")
    spec = RoomInterventionSpec(windows=[row], library_version="3.1.0", generated_at=NOW)
    analysis = _windows_analysis(windows=[{"kind": "finestra", "count": 3}])

    with _project(analyses={**ANALYSES, "Bagno": analysis}, specs={"bagno1": spec}):
        reply = await _quote()

    assert reply.startswith(
        f"{quote_tools.MEASURES_TO_REPORT}\n**Bagno** — Finestre: valgono quelle che hai confermato "
        "nella scheda qui sotto. Per cambiarle, correggile lì.\n\n"
    )


async def test_a_room_without_the_window_package_stores_no_rows() -> None:
    built = await _window_quote(_windows_analysis("ASM-PAVIMENTO", measures=_FLOOR_SIZE,
                                                  windows=[{"kind": "finestra", "count": 2}]))

    assert built["spec"].windows == []


async def test_more_window_groups_than_the_spec_keeps_stay_a_check_on_the_card() -> None:
    groups = [{"kind": "finestra", "count": 1, "width_m": 1 + i / 10, "height_m": 1.4} for i in range(11)]

    built = await _window_quote(_windows_analysis(windows=groups))

    note = "Più di 10 gruppi di finestre: calcolati i primi 10, verificare gli altri"
    assert note in [check.message for check in built["spec"].admin_checks]
    assert [w.message for w in built["request"].ai_warnings].count(note) == 1


_REQUESTS = ["Finestre in legno", "Zanzariere per le finestre", "Cancello in ferro"]


@pytest.mark.parametrize(("package", "searched"), [
    ("ASM-INFISSI", _REQUESTS[1:]), ("ASM-PAVIMENTO", _REQUESTS),
], ids=["with_the_window_package", "without"])
async def test_window_works_are_not_priced_from_the_prezzario(
    monkeypatch: pytest.MonkeyPatch, package: str, searched: list[str]
) -> None:
    """The package already has them: the regional price would be summed a second time."""
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(quote_tools, "price_unmapped", search)

    built = await _window_quote(_windows_analysis(package, measures=_FLOOR_SIZE, unmapped_work_requests=_REQUESTS))

    assert search.await_args.args[0] == searched
    assert set(_REQUESTS) <= {w.work for w in built["request"].manual_work}, "still works for the technician"


_TWO_SEEN = PhotoWindow(kind="finestra", count=2, width_m=1.2, height_m=1.4)


async def test_windows_nobody_sized_are_priced_from_the_photo() -> None:
    built = await _window_quote(_windows_analysis(), photo=_photo_of(_TWO_SEEN))

    assert built["qty"]["INF-FIN-003"] == 1.68  # one window, not the two seen
    assert [(w.count, w.size_source, w.count_source) for w in built["spec"].windows] == [(1, "photo", "reserve")]
    assert any("stimata dalla foto" in warning.message for warning in built["request"].ai_warnings)
    [check] = [c for c in built["spec"].admin_checks if "La foto mostra 2 finestre" in c.message]
    assert [w.message for w in built["request"].ai_warnings].count(check.message) == 1


async def test_the_number_said_in_chat_takes_the_size_of_the_photo() -> None:
    analysis = _windows_analysis(windows=[{"kind": "finestra", "count": 3}])

    built = await _window_quote(analysis, photo=_photo_of(_TWO_SEEN))

    assert built["qty"]["INF-FIN-003"] == 5.04
    assert [(w.count, w.size_source, w.count_source) for w in built["spec"].windows] == [(3, "photo", "declared")]


# ── When the photo is read for the windows ──


_COVERED = (("mq", "declared"), ("mq_pareti", "declared"))


async def _window_talk(
    room: RoomSchema, words: str = "Cambiamo anche le finestre", room_id: str | None = "bagno1"
) -> tuple[int, list[str]]:
    """(photo measurements, rooms scheduled) after the client wrote `words`."""
    message = {"role": "user", "content": words} | ({"room_id": room_id} if room_id else {})
    history = [*(m for m in HISTORY if m.get("room_id") == "bagno1"), message]
    files = [f for f in FILES if f["roomId"] == "bagno1"]
    with _project(rooms=[room], files=files, history=history, analyses={"Bagno": ANALYSES["Bagno"]}) as mocks:
        await _quote()
    return mocks["measure"].await_count, [c.args[1] for c in mocks["schedule"].call_args_list]


@pytest.mark.parametrize("room_id", ["bagno1", None], ids=["in_the_room", "in_general"])
async def test_talk_of_windows_reads_the_photo_of_a_room_already_measured(room_id: str | None) -> None:
    measured, _ = await _window_talk(_bagno(spec=_spec(*_COVERED)), "Vorrei nuovi infissi in bagno", room_id)

    assert measured == 1


@pytest.mark.parametrize("source", ["declared", "confirmed"])
async def test_windows_the_client_already_gave_need_no_photo(source: str) -> None:
    row = StoredWindow(kind="finestra", count=2, width_m=1.2, height_m=1.4, size_source=source, count_source=source)
    spec = _spec(*_COVERED).model_copy(update={"windows": [row]})

    assert (await _window_talk(_bagno(spec=spec)))[0] == 0


@pytest.mark.parametrize(("windows", "scheduled"), [(None, ["bagno1"]), ([], [])], ids=["never_looked", "looked"])
async def test_a_stored_estimate_is_used_and_read_again_only_if_it_never_looked_for_windows(
    windows: list[PhotoWindow] | None, scheduled: list[str]
) -> None:
    estimate = _stored_estimate()
    estimate.measurements = estimate.measurements.model_copy(update={"windows": windows})
    room = _bagno(spec=_spec(*_COVERED)).model_copy(update={"photo_estimate": estimate})

    assert await _window_talk(room) == (0, scheduled)


async def test_a_french_window_seen_and_not_asked_is_told_to_the_team_and_not_priced() -> None:
    door = PhotoWindow(kind="porta_finestra", count=1, width_m=1.0, height_m=2.3)

    built = await _window_quote(_windows_analysis(), photo=_photo_of(_TWO_SEEN, door))

    assert built["qty"]["INF-FIN-003"] == 1.68 and "INF-PFI-001" not in built["qty"]
    assert [w.kind for w in built["spec"].windows] == ["finestra"]
    [check] = [c for c in built["spec"].admin_checks if "non ha chiesto" in c.message]
    assert check.measure == "n_finestre"  # saving the rows on the card answers it
    assert [w.message for w in built["request"].ai_warnings].count(check.message) == 1
