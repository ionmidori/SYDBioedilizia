"""The photo gives net measures (P0.3, F-03).

The scrap factor belongs to the library formulas alone (`mq * 1.05` on laying
and tiling): a measure that already carries +5% gets it twice.
"""
import io
import json
from typing import get_args
from unittest.mock import AsyncMock, MagicMock

import pytest
from google import genai
from google.auth.credentials import AnonymousCredentials
from google.genai import _transformers, types
from PIL import Image
from src.core.models import ModelRole, build_thinking_config
from src.vision import measure_room
from src.vision.measure_room import (
    _MEASURE_PROMPT,
    MeasurementError,
    PhotoWindow,
    RoomMeasurements,
    SurfaceWork,
    _RoomReading,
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
    # 10.2 m × 2.4 m − 4.0 m² of openings.
    assert "floor_mq: 6.4, walls_mq: 20.5" in _MEASURE_PROMPT
    assert "floor_mq: 22.5, walls_mq: 46.8" in _MEASURE_PROMPT


def test_the_prompt_holds_no_example_reply() -> None:
    """The shape of the reply is the schema: an example reply was copied by the model."""
    assert "{" not in _MEASURE_PROMPT
    assert "```" not in _MEASURE_PROMPT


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
    for word in ("`windows`", "`kind`", "`count`", "`width_m`", "`height_m`", "`partly_hidden`", "porta_finestra"):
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


def _schema_sent_to_gemini() -> types.Schema:
    client = genai.Client(vertexai=True, project="p", location="global", credentials=AnonymousCredentials())
    schema = _transformers.t_schema(client._api_client, _RoomReading)
    assert schema is not None
    return schema


def _nested(name: str) -> type:
    """The model of the entries of a list field of the reading."""
    return get_args(_RoomReading.model_fields[name].annotation)[0]


def test_the_reading_has_the_fields_of_the_measurements() -> None:
    assert set(_RoomReading.model_fields) == set(RoomMeasurements.model_fields)
    assert set(_nested("surfaces").model_fields) == set(SurfaceWork.model_fields)
    assert set(_nested("windows").model_fields) == set(PhotoWindow.model_fields)


def test_the_schema_sent_to_gemini_has_no_additional_properties() -> None:
    """Gemini answered 400 to the schema of a model with `extra="forbid"`."""
    dumped = json.dumps(_schema_sent_to_gemini().model_dump(exclude_none=True, mode="json"))
    assert "additional_properties" not in dumped


def test_only_the_sides_of_a_window_may_be_null() -> None:
    schema = _schema_sent_to_gemini()
    assert set(schema.required or []) == set(_RoomReading.model_fields)
    window = (schema.properties or {})["windows"].items
    assert window is not None
    assert set(window.required or []) == set(PhotoWindow.model_fields)
    assert {name for name, field in (window.properties or {}).items() if field.nullable} == {"width_m", "height_m"}


def test_the_scale_is_read_before_the_measures() -> None:
    schema = _schema_sent_to_gemini()
    assert (schema.property_ordering or [])[:2] == ["scale_reference", "measurement_notes"]


async def test_the_call_asks_for_json_at_high_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    generate = _model_replies(monkeypatch, _REPLY)
    await measure_room_from_photo(b"jpeg", "image/jpeg")
    config = generate.await_args.kwargs["config"]
    assert config.response_schema is _RoomReading
    assert config.response_mime_type == "application/json"
    assert config.media_resolution == types.MediaResolution.MEDIA_RESOLUTION_HIGH
    assert config.thinking_config == build_thinking_config(ModelRole.VISION)


async def test_the_photo_is_prepared_before_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    generate = _model_replies(monkeypatch, _REPLY)
    out = io.BytesIO()
    Image.new("RGB", (4000, 3000)).save(out, format="JPEG")
    await measure_room_from_photo(out.getvalue(), "image/jpeg")
    sent = generate.await_args.kwargs["contents"][0].parts[1].inline_data
    with Image.open(io.BytesIO(sent.data)) as image:
        assert max(image.size) == 1536
