"""The photo gives net measures (P0.3, F-03).

The scrap factor belongs to the library formulas alone (`mq * 1.05` on laying
and tiling): a measure that already carries +5% gets it twice.
"""
from src.vision.measure_room import _MEASURE_PROMPT, RoomMeasurements, SurfaceWork, format_measurements_for_insight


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
