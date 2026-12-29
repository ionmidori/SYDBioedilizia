"""The photo gives net measures (P0.3, F-03).

The scrap factor belongs to the library formulas alone (`mq * 1.05` on laying
and tiling): a measure that already carries +5% gets it twice.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.genai import types
from src.vision import measure_room
from src.vision.measure_room import (
    _MEASURE_PROMPT,
    MeasurementError,
    RoomMeasurements,
    SurfaceWork,
    format_measurements_for_insight,
    measure_room_from_photo,
)

_REPLY = """```json
{"room_type": "bagno", "estimated_floor_mq": 6.0, "estimated_walls_mq": 20.0,
 "estimated_ceiling_mq": 6.0, "estimated_perimeter_ml": 10.0}
```"""


def _model_replies(monkeypatch: pytest.MonkeyPatch, text: str) -> AsyncMock:
    generate = AsyncMock(return_value=types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text=text)]))]
    ))
    client = MagicMock()
    client.aio.models.generate_content = generate
    monkeypatch.setattr(measure_room, "get_genai_client", lambda: client)
    return generate


async def test_measures_without_code_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Writing and running code doubled the time of the call (24 Dec 2026), and most
    measurements in production ran out of time."""
    generate = _model_replies(monkeypatch, _REPLY)
    result = await measure_room_from_photo(b"jpeg", "image/jpeg")
    assert (result.estimated_floor_mq, result.estimated_walls_mq) == (6.0, 20.0)
    assert not generate.await_args.kwargs["config"].tools


@pytest.mark.parametrize(("walls", "perimeter", "expected"), [
    (35.0, 10.0, 27.0),  # more than 10 m × 2.7 m: the model got the product wrong
    (20.0, 10.0, 20.0),  # net of the openings: kept
    (20.0, 0.0, 20.0),  # no perimeter read: nothing to compare with
])
async def test_walls_never_exceed_perimeter_by_height(
    monkeypatch: pytest.MonkeyPatch, walls: float, perimeter: float, expected: float
) -> None:
    reply = _REPLY.replace('_walls_mq": 20.0', f'_walls_mq": {walls}').replace('_ml": 10.0', f'_ml": {perimeter}')
    _model_replies(monkeypatch, reply)
    result = await measure_room_from_photo(b"jpeg", "image/jpeg")
    assert (result.estimated_walls_mq, result.estimated_perimeter_ml) == (expected, perimeter)


def test_prompt_never_asks_to_write_code() -> None:
    assert "python" not in _MEASURE_PROMPT.lower()
    assert "senza scrivere codice" in _MEASURE_PROMPT


async def test_an_empty_reply_is_a_measurement_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _model_replies(monkeypatch, "")
    with pytest.raises(MeasurementError):
        await measure_room_from_photo(b"jpeg", "image/jpeg")


def test_prompt_never_asks_for_scrap() -> None:
    assert "+5%" not in _MEASURE_PROMPT
    assert "NON aggiungere scarti" in _MEASURE_PROMPT


def test_few_shot_is_net() -> None:
    # Net floor: the same as the ceiling.
    assert '"estimated_floor_mq": 6.4' in _MEASURE_PROMPT
    assert '"estimated_ceiling_mq": 6.4' in _MEASURE_PROMPT
    # 10.2 m × 2.4 m − 4.0 m² of openings.
    assert '"estimated_walls_mq": 20.5' in _MEASURE_PROMPT
    assert "floor_mq: 6.4" in _MEASURE_PROMPT
    assert "floor_mq: 22.5" in _MEASURE_PROMPT


def test_docstring_says_net() -> None:
    doc = RoomMeasurements.__doc__ or ""
    assert "GROSS" not in doc
    assert "nett" in doc.lower()


def test_insight_block_marks_measures_as_net() -> None:
    block = format_measurements_for_insight(RoomMeasurements(
        room_type="bagno", estimated_floor_mq=6.4, estimated_walls_mq=20.5,
        estimated_ceiling_mq=6.4, estimated_perimeter_ml=10.2, estimated_height_m=2.4,
        surfaces=[SurfaceWork(
            surface="floor", estimated_mq=6.4, material_current="gres", condition="fair", work_description="posa",
        )],
    ))
    assert "**Pavimento (netto)**: 6.4 mq" in block
    assert "senza scarto" in block
    assert "fonte `photo`" in block
    # The photo's walls are all the room's: `mq_pareti` is the part to treat.
    assert "così come sono" not in block
    assert "`mq_pareti` solo se si trattano tutte le pareti" in block


def test_the_waste_is_in_the_prices_not_added_by_the_system() -> None:
    """Since card L4 no formula adds the laying waste: the unit prices include it."""
    block = format_measurements_for_insight(RoomMeasurements(
        room_type="bagno", estimated_floor_mq=6, estimated_walls_mq=20,
        estimated_ceiling_mq=6, estimated_perimeter_ml=10,
    ))
    for text in (measure_room._MEASURE_PROMPT, block, RoomMeasurements.__doc__ or ""):
        flat = " ".join(text.split())
        assert "lo scarto di posa è già compreso nei prezzi" in flat
        assert "lo calcola il sistema" not in flat and "lo aggiunge il sistema" not in flat


_READING = {
    "room_type": "bagno", "estimated_floor_mq": 6.0, "estimated_walls_mq": 20.0,
    "estimated_ceiling_mq": 6.0, "estimated_perimeter_ml": 10.0,
}


def test_a_reading_without_windows_still_reads() -> None:
    reading = RoomMeasurements.model_validate(_READING)
    assert reading.windows is None  # never looked for
    assert "windows" not in reading.model_dump()


def test_a_reading_keeps_the_windows_it_saw() -> None:
    window = {"kind": "finestra", "count": 2, "width_m": 1.2, "height_m": None, "partly_hidden": True}
    assert RoomMeasurements.model_validate(_READING | {"windows": [window]}).model_dump()["windows"] == [window]
    # Looked for and none seen is not the same as never looked for.
    assert RoomMeasurements.model_validate(_READING | {"windows": []}).model_dump()["windows"] == []


def test_prompt_asks_for_the_windows() -> None:
    for word in ('"windows"', '"kind"', '"count"', '"width_m"', '"height_m"', '"partly_hidden"', "porta_finestra"):
        assert word in _MEASURE_PROMPT


def _with_windows(windows: str) -> str:
    return _REPLY.replace('_ml": 10.0}', f'_ml": 10.0, "windows": {windows}}}')


async def test_a_reply_that_names_no_window_saw_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """The call looked for them: left at None the photo would be read again every time."""
    _model_replies(monkeypatch, _REPLY)
    assert (await measure_room_from_photo(b"jpeg", "image/jpeg")).windows == []


@pytest.mark.parametrize("bad", [
    '{"kind": "oblo", "count": 1}',
    '{"kind": "finestra", "count": 0}',
    '{"kind": "finestra", "count": 1, "width_m": "larga"}',
    '"una finestra"',
])
async def test_a_badly_written_window_does_not_lose_the_room(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    good = '{"kind": "finestra", "count": 2, "width_m": 1.2, "height_m": 1.4}'
    _model_replies(monkeypatch, _with_windows(f"[{bad}, {good}]"))
    result = await measure_room_from_photo(b"jpeg", "image/jpeg")
    assert result.estimated_floor_mq == 6.0
    assert [(w.kind, w.count, w.width_m, w.height_m) for w in result.windows or []] == [("finestra", 2, 1.2, 1.4)]


async def test_windows_that_are_no_list_are_none_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    _model_replies(monkeypatch, _with_windows('"nessuna"'))
    assert (await measure_room_from_photo(b"jpeg", "image/jpeg")).windows == []


async def test_an_extra_word_on_a_window_does_not_drop_it(monkeypatch: pytest.MonkeyPatch) -> None:
    _model_replies(monkeypatch, _with_windows('[{"kind": "finestra", "count": 1, "opening": "battente"}]'))
    result = await measure_room_from_photo(b"jpeg", "image/jpeg")
    assert [(w.kind, w.count) for w in result.windows or []] == [("finestra", 1)]
