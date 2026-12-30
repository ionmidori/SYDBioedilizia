"""The windows of a quote unit: square metres, reserves and the team's notes, by code (L5)."""
from decimal import Decimal

import pytest
from src.schemas.intervention_spec import RoomInterventionSpec
from src.schemas.windows import StoredWindow, WindowKind, WindowOpening, WindowSource
from src.services import window_measures as module
from src.services.insight_engine import InsightAnalysis, WindowSaid
from src.services.window_measures import (
    asks_window_data,
    confirmed_group,
    photo_rows,
    reference_note,
    reserve_notice,
    reserve_sentences,
    resolve_windows,
    same_rows,
    unit_windows,
    window_measures,
    window_notes,
)
from src.vision.measure_room import PhotoWindow, RoomMeasurements


def _said(
    count: int | None = None, width: float | None = None, height: float | None = None,
    kind: WindowKind = "finestra", opening: WindowOpening | None = "battente",
) -> WindowSaid:
    return WindowSaid(kind=kind, count=count, width_m=width, height_m=height, opening=opening)


def _row(
    count: int = 1, width: float | None = None, height: float | None = None, kind: WindowKind = "finestra",
    size: WindowSource = "photo", number: WindowSource = "photo",
) -> StoredWindow:
    return StoredWindow(
        kind=kind, count=count, width_m=width, height_m=height, size_source=size, count_source=number,
    )


def _values(rows: list[StoredWindow]) -> dict[str, Decimal]:
    return {name: value for name, (value, _) in window_measures(rows).items()}


def test_the_window_area_is_computed_by_the_code() -> None:
    rows = resolve_windows([_said(2, 1.20, 1.40)], [], [])

    assert _values(rows) == {
        "n_finestre": Decimal(2), "mq_finestre_battente": Decimal("3.36"),
        "mq_porte_finestre_battente": Decimal(0), "mq_infissi_scorrevole": Decimal(0),
    }
    assert window_measures(rows)["mq_finestre_battente"][1] == "declared"
    assert window_notes(rows) == []


def test_windows_without_sizes_use_the_reserve_and_warn() -> None:
    rows = resolve_windows([_said(1), _said(1, kind="porta_finestra")], [], [])

    values = _values(rows)
    assert (values["mq_finestre_battente"], values["mq_porte_finestre_battente"]) == (Decimal("1.40"), Decimal("2.40"))
    assert window_measures(rows)["mq_finestre_battente"][1] == "estimated"
    assert window_notes(rows) == [
        "Finestre: misura non indicata, usata la riserva di 1,40 mq l'una",
        "Porte-finestre: misura non indicata, usata la riserva di 2,40 mq l'una",
    ]


def test_an_unknown_number_is_one_and_warns() -> None:
    [row] = resolve_windows([_said(width=1.20, height=1.40)], [], [])

    assert (row.count, row.count_source) == (1, "reserve")
    assert window_notes([row]) == ["Numero di finestre non indicato: previsto 1"]


def test_nothing_said_and_no_photo_is_one_reserve_window() -> None:
    [row] = resolve_windows([], [], [])

    assert (row.kind, row.count, row.width_m, row.opening) == ("finestra", 1, None, None)
    assert (row.size_source, row.count_source) == ("reserve", "reserve")


def test_the_client_number_goes_with_the_photo_size() -> None:
    [row] = resolve_windows([_said(3)], [_row(1, 1.10, 1.30)], [])

    assert (row.count, row.width_m, row.height_m) == (3, 1.10, 1.30)
    assert (row.count_source, row.size_source) == ("declared", "photo")
    assert window_notes([row]) == ["Finestre: misura stimata dalla foto (4,29 mq), da verificare"]


def test_the_client_size_wins_over_the_photo() -> None:
    [row] = resolve_windows([_said(2, 1.20, 1.40)], [_row(3, 0.90, 1.00)], [])

    assert (row.count, row.width_m, row.height_m) == (2, 1.20, 1.40)


@pytest.mark.parametrize(("said", "kinds"), [
    ([_said(2)], ["finestra"]),
    ([_said()], ["finestra"]),
    ([_said(kind="porta_finestra")], ["porta_finestra"]),
    ([], ["finestra"]),
])
def test_the_photo_never_adds_a_kind_nobody_asked(said: list[WindowSaid], kinds: list[str]) -> None:
    seen = [_row(1, 1.20, 1.40), _row(1, 1.00, 2.30, kind="porta_finestra")]

    assert [r.kind for r in resolve_windows(said, seen, [])] == kinds


def test_a_french_window_only_in_the_photo_is_not_priced_for_a_window() -> None:
    [row] = resolve_windows([], [_row(1, 1.00, 2.30, kind="porta_finestra")], [])

    assert (row.kind, row.size_source) == ("finestra", "reserve")


def test_the_card_rows_win_over_everything() -> None:
    card = _row(4, 1.00, 1.00, size="confirmed", number="confirmed")

    assert resolve_windows([_said(2, 1.20, 1.40)], [_row(1, 0.90, 1.00)], [card]) == [card]


def test_an_unusual_side_is_kept_and_flagged() -> None:
    [row] = resolve_windows([_said(1, 4.00, 1.40)], [], [])

    assert row.width_m == 4.00
    assert window_notes([row]) == ["Finestra 4,00 × 1,40 m: misura insolita, da verificare"]


def test_one_side_alone_is_no_size() -> None:
    [row] = resolve_windows([_said(2, 1.20)], [], [])

    assert (row.width_m, row.height_m, row.size_source) == (None, None, "reserve")


def test_the_two_openings_are_kept_apart() -> None:
    rows = resolve_windows([_said(2, 1.20, 1.40), _said(1, kind="porta_finestra", opening="scorrevole")], [], [])

    values = _values(rows)
    assert values["mq_finestre_battente"] == Decimal("3.36")
    assert values["mq_infissi_scorrevole"] == Decimal("2.40")
    assert values["mq_porte_finestre_battente"] == Decimal(0)
    assert values["n_finestre"] == Decimal(3)


def test_an_opening_nobody_gave_is_never_guessed() -> None:
    [row] = resolve_windows([_said(2, 1.20, 1.40, opening=None)], [], [])

    assert row.opening is None
    assert _values([row])["mq_finestre_battente"] == Decimal("3.36")
    assert window_notes([row]) == [
        "Apertura delle finestre non indicata: calcolate a battente, il prezzo cambia se scorrevoli"
    ]


def test_the_stored_rows_stay_when_the_new_analysis_says_nothing() -> None:
    stored = resolve_windows([_said(2, 1.20, 1.40)], [], [])

    assert unit_windows([], stored) == stored
    assert [r.count for r in unit_windows([_said(3)], stored)] == [3]


def test_more_than_ten_groups_keep_the_first_ten() -> None:
    rows = resolve_windows([_said(1, 1.0 + i / 10, 1.40) for i in range(12)], [], [])

    assert len(rows) == 10


def test_a_broken_window_entry_is_dropped_not_the_analysis() -> None:
    analysis = InsightAnalysis.model_validate({
        "summary": "s",
        "windows": [{"kind": "finestra", "count": 2}, {"kind": "oblò", "count": 1}, {"kind": "finestra", "count": 0}],
    })

    assert [(w.kind, w.count) for w in analysis.windows] == [("finestra", 2)]


def test_the_team_reads_the_regional_reference() -> None:
    note = reference_note("PVC", "finestra", "scorrevole")

    assert note is not None
    assert "659-944 €/mq" in note and "Prezzario Lazio 2023" in note and "minimo 1,50 mq" in note


def test_no_reference_when_the_price_list_has_none() -> None:
    assert reference_note("legno", "finestra", "scorrevole") is None
    assert reference_note("PVC", "finestra", "battente") is None


def test_the_reference_never_enters_the_total(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.unit.test_package_content import _windows

    with_reference = _windows("if_legno")
    monkeypatch.setattr(module, "reference_note", lambda *_: None)
    without = _windows("if_legno")

    assert with_reference.lines == without.lines
    assert with_reference.manual_work == without.manual_work
    assert with_reference.warnings != without.warnings


def _stored_data(**fields: object) -> dict[str, object]:
    return {"library_version": "3.0.0", "generated_at": "2026-12-28T10:00:00Z", "photo_net": True, **fields}


@pytest.mark.parametrize(("source", "count_source"), [
    ("confirmed", "declared"), ("declared", "declared"), ("photo", "photo"), ("estimated", "reserve"),
])
def test_an_old_window_count_becomes_the_rows(source: str, count_source: str) -> None:
    """A spec of before this change stored the number as a measure: the card would send it
    back and be refused. A confirmed number stays the client's, not a confirmed size."""
    spec = RoomInterventionSpec.from_stored(_stored_data(
        measures=[{"name": "n_finestre", "value": 2, "source": source}, {"name": "mq", "value": 12, "source": "declared"}],
        missing_measures=["n_finestre", "mq_pareti"], conflicts={"n_finestre": [1, 2]},
    ))

    assert [m.name for m in spec.measures] == ["mq"]
    assert spec.missing_measures == ["mq_pareti"] and spec.conflicts == {}
    [row] = spec.windows
    assert (row.kind, row.count, row.width_m, row.opening) == ("finestra", 2, None, None)
    assert (row.size_source, row.count_source) == ("reserve", count_source)


def test_the_stored_rows_are_not_replaced_by_an_old_count() -> None:
    row = {"kind": "porta_finestra", "count": 1, "size_source": "declared", "count_source": "declared",
           "width_m": 1.2, "height_m": 2.3}
    spec = RoomInterventionSpec.from_stored(_stored_data(
        measures=[{"name": "n_finestre", "value": 4, "source": "declared"}], windows=[row],
    ))

    assert spec.measures == [] and [(w.kind, w.count) for w in spec.windows] == [("porta_finestra", 1)]


def test_a_count_that_is_no_number_of_windows_is_dropped() -> None:
    spec = RoomInterventionSpec.from_stored(_stored_data(
        measures=[{"name": "n_finestre", "value": 80, "source": "estimated"}],
    ))

    assert spec.measures == [] and spec.windows == []


def test_more_than_ten_groups_are_told_to_the_team() -> None:
    assert module.groups_note([_said(1)] * 10) == []
    assert module.groups_note([_said(1)] * 11) == [
        "Più di 10 gruppi di finestre: calcolati i primi 10, verificare gli altri"
    ]


def test_a_request_about_windows_is_told_from_one_about_their_accessories() -> None:
    windows = ["Finestre in legno", "Infissi scorrevoli", "nuovi serramenti con zanzariere", "Porta-finestra in PVC",
               "Vetri delle finestre"]
    others = ["Zanzariere per le finestre", "Persiane nuove", "Tapparelle delle porte-finestre", "Cancello in ferro",
              "Davanzali delle finestre", "Grate alle finestre", "Scuri in legno per le finestre",
              "Nuovi scuri alle finestre"]
    windows += ["Colore grigio scuro per gli infissi", "Vetri scuri alle finestre"]

    assert [text for text in [*windows, *others] if module.about_windows(text)] == windows


def test_a_number_of_windows_without_sizes_is_not_forgotten() -> None:
    """A later turn names the windows again without saying how many."""
    stored = resolve_windows([_said(3)], [], [])

    [row] = unit_windows([_said()], stored)

    assert (row.count, row.count_source, row.size_source) == (3, "declared", "reserve")


@pytest.mark.parametrize(("entry", "count", "sides"), [
    ({"count": 4, "width_m": 120, "height_m": 140}, 4, (None, None)),
    ({"count": 80, "width_m": 1.2, "height_m": 1.4}, None, (1.2, 1.4)),
    ({"count": 2, "width_m": 0, "height_m": 0, "opening": "vasistas"}, 2, (None, None)),
])
def test_a_wrong_field_does_not_take_the_windows_with_it(
    entry: dict[str, object], count: int | None, sides: tuple[float | None, float | None]
) -> None:
    analysis = InsightAnalysis.model_validate({"summary": "s", "windows": [{"kind": "finestra", **entry}]})

    [window] = analysis.windows
    assert (window.count, (window.width_m, window.height_m), window.opening) == (count, sides, None)


def test_one_confirmed_row_keeps_the_whole_group() -> None:
    """The client confirmed one row of the card: the others are theirs to keep too."""
    stored = [
        _row(2, 1.20, 1.40, size="confirmed", number="declared"),
        _row(1, None, None, kind="porta_finestra", size="reserve", number="reserve"),
    ]

    assert confirmed_group(stored) == stored
    assert unit_windows([], stored) == stored
    assert unit_windows([_said(5, 0.80, 1.00)], stored) == stored
    assert confirmed_group([_row(1), _row(2)]) == []


def test_the_same_rows_whatever_their_order_and_sources() -> None:
    kitchen = _row(2, 1.2, 1.4, size="declared", number="declared")
    door = _row(1, kind="porta_finestra", size="reserve", number="reserve")

    assert same_rows([kitchen, door], [_row(1, kind="porta_finestra"), _row(2, 1.2, 1.4)])


@pytest.mark.parametrize("changed", [
    pytest.param({"kind": "porta_finestra"}, id="kind"),
    pytest.param({"count": 3}, id="count"),
    pytest.param({"width_m": 1.3}, id="width"),
    pytest.param({"height_m": 1.5}, id="height"),
    pytest.param({"opening": "scorrevole"}, id="opening"),
])
def test_a_row_that_differs_in_one_detail_is_another_one(changed: dict[str, object]) -> None:
    row = _row(2, 1.2, 1.4)

    assert not same_rows([row], [StoredWindow.model_validate({**row.model_dump(), **changed})])


def test_two_equal_rows_are_not_one() -> None:
    row = _row(2, 1.2, 1.4)

    assert not same_rows([row, row], [row])
    assert not same_rows([row, row, _row(1)], [row, _row(1), _row(1)])


# ── What the photo saw ────────────────────────────────────────────────────────


def _seen(
    count: int = 1, width: float | None = 1.20, height: float | None = 1.40,
    kind: WindowKind = "finestra", hidden: bool = False,
) -> PhotoWindow:
    return PhotoWindow(kind=kind, count=count, width_m=width, height_m=height, partly_hidden=hidden)


def _reading(*windows: PhotoWindow, confidence: float = 0.8, walls: float = 30.0) -> RoomMeasurements:
    return RoomMeasurements(
        room_type="camera", estimated_floor_mq=14, estimated_walls_mq=walls, estimated_ceiling_mq=14,
        estimated_perimeter_ml=15, confidence_score=confidence, windows=list(windows),
    )


def _sized(rows: list[StoredWindow]) -> list[tuple[int, float | None, float | None, str]]:
    return [(row.count, row.width_m, row.height_m, row.size_source) for row in rows]


def test_a_window_seen_in_the_photo_is_a_row() -> None:
    [row] = photo_rows(_reading(_seen(2)))

    assert (row.kind, row.count, row.width_m, row.height_m, row.opening) == ("finestra", 2, 1.20, 1.40, None)
    assert (row.size_source, row.count_source) == ("photo", "photo")


def test_no_reading_and_a_reading_that_never_looked_give_no_rows() -> None:
    never = _reading().model_copy(update={"windows": None})

    assert photo_rows(None) == photo_rows(never) == photo_rows(_reading()) == []


@pytest.mark.parametrize(("confidence", "rows"), [(0.49, 0), (0.50, 1)])
def test_an_unsure_reading_is_not_used(confidence: float, rows: int) -> None:
    assert len(photo_rows(_reading(_seen(), confidence=confidence))) == rows


@pytest.mark.parametrize("window", [
    _seen(2, hidden=True),
    _seen(2, height=None),
    _seen(2, width=None),
    _seen(2, width=0.39),
    _seen(2, height=3.01),
    _seen(2, width=0.0),
])
def test_an_unreliable_size_is_dropped_and_the_number_kept(window: PhotoWindow) -> None:
    [row] = photo_rows(_reading(window))

    assert _sized([row]) == [(2, None, None, "reserve")]
    assert row.count_source == "photo"


@pytest.mark.parametrize(("width", "height"), [(0.40, 0.40), (3.00, 3.00)])
def test_the_limit_sides_are_kept(width: float, height: float) -> None:
    assert _sized(photo_rows(_reading(_seen(1, width, height)))) == [(1, width, height, "photo")]


def test_windows_over_half_the_walls_keep_only_their_number() -> None:
    fits = _reading(_seen(2, 2.0, 2.0), walls=16.0)  # 8 of 16 m2: still half
    too_much = _reading(_seen(2, 2.0, 2.0), _seen(1, 1.0, 1.0, kind="porta_finestra"), walls=16.0)

    assert _sized(photo_rows(fits)) == [(2, 2.0, 2.0, "photo")]
    assert _sized(photo_rows(too_much)) == [(2, None, None, "reserve"), (1, None, None, "reserve")]


def test_unknown_walls_do_not_drop_the_sizes() -> None:
    assert _sized(photo_rows(_reading(_seen(), walls=0.0))) == [(1, 1.20, 1.40, "photo")]


def test_the_sized_rows_come_first() -> None:
    """A group the client named is completed by the first photo row of its kind."""
    rows = photo_rows(_reading(_seen(1, hidden=True), _seen(2)))

    assert [row.size_source for row in rows] == ["photo", "reserve"]


# ── The chat stays ahead of the photo ─────────────────────────────────────────


def _detail(rows: list[StoredWindow]) -> list[tuple[str, int, str, float | None, str, str | None]]:
    return [(r.kind, r.count, r.count_source, r.width_m, r.size_source, r.opening) for r in rows]


def test_a_window_said_in_chat_is_not_replaced_by_the_photo() -> None:
    stored = [_row(3, 1.20, 1.40, size="declared", number="declared")]

    rows = unit_windows([], stored, [_row(2, 0.90, 1.00)])

    assert _detail(rows) == [("finestra", 3, "declared", 1.20, "declared", None)]


def test_the_number_from_the_chat_takes_the_size_from_the_photo() -> None:
    stored = [_row(3, size="reserve", number="declared")]

    rows = unit_windows([], stored, [_row(2, 0.90, 1.00)])

    assert _detail(rows) == [("finestra", 3, "declared", 0.90, "photo", None)]


def test_the_size_from_the_chat_stays_when_only_the_number_is_said_again() -> None:
    stored = [_row(1, 1.20, 1.40, size="declared", number="reserve")]

    rows = unit_windows([_said(4, opening=None)], stored, [_row(2, 0.90, 1.00)])

    assert _detail(rows) == [("finestra", 4, "declared", 1.20, "declared", None)]


def test_the_photo_windows_do_not_join_a_french_window_named_in_chat() -> None:
    stored = [_row(1, kind="porta_finestra", size="reserve", number="reserve")]

    rows = unit_windows([], stored, [_row(2, 1.10, 1.30)])

    assert _detail(rows) == [("porta_finestra", 1, "reserve", None, "reserve", None)]


@pytest.mark.parametrize("photo", [[], [_row(1, 1.10, 1.30)]], ids=["no_photo", "photo"])
def test_a_stored_kind_stays_when_the_chat_names_only_the_other(photo: list[StoredWindow]) -> None:
    """Asked in an earlier turn: still asked."""
    stored = [_row(1, 1.00, 2.30, kind="porta_finestra", size="declared", number="reserve")]

    rows = unit_windows([_said(opening=None)], stored, photo)

    assert [(r.kind, r.width_m) for r in rows] == [
        ("finestra", photo[0].width_m if photo else None), ("porta_finestra", 1.00),
    ]


def test_confirmed_rows_ignore_the_photo() -> None:
    stored = [_row(2, 1.20, 1.40, size="confirmed", number="confirmed")]

    assert unit_windows([_said(5)], stored, [_row(1, 0.90, 1.00)]) == stored


@pytest.mark.parametrize(("words", "needed"), [
    ("Cambiare le finestre", True), ("Una porta-finestra", True), ("Nuovi INFISSI", True),
    ("Serramenti vecchi", True), ("Voglio la doccia", False),
])
def test_the_photo_is_needed_only_when_windows_are_named(words: str, needed: bool) -> None:
    assert module.windows_need_the_photo(["Ciao", words], []) is needed


@pytest.mark.parametrize(("size", "number", "needed"), [
    ("declared", "declared", False), ("photo", "declared", True), ("declared", "reserve", True),
    ("confirmed", "declared", False),
])
def test_the_photo_is_needed_while_number_or_size_are_not_the_clients(
    size: WindowSource, number: WindowSource, needed: bool
) -> None:
    rows = [_row(1, 1.20, 1.40, size=size, number=number)]

    assert module.windows_need_the_photo(["finestra"], rows) is needed


def test_the_team_hears_of_a_kind_seen_and_not_asked() -> None:
    door = _row(1, 1.00, 2.30, kind="porta_finestra")

    assert module.unasked_notes([_row()], [_row(), door]) == [
        "La foto mostra anche porte-finestre che il cliente non ha chiesto: non calcolate, da chiedere"
    ]
    assert module.unasked_notes([door], [door]) == []
    assert module.unasked_notes([], [door]) == []


# ── The number of windows is never the photo's (user, 29 Dec 2026) ────────────

_SAME = [_row(2, 1.10, 1.30), _row(1, 1.10, 1.30)]
_DIFFERENT = [_row(2, 1.20, 1.40), _row(1, 0.60, 0.80)]


@pytest.mark.parametrize("stored", [
    [_row(1, size="reserve", number="reserve")],  # the default window nobody described
    [_row(2, 0.90, 1.00)],  # what an earlier photo showed
])
def test_what_nobody_said_is_one_window_sized_by_the_photo(stored: list[StoredWindow]) -> None:
    rows = unit_windows([], stored, [_row(3, 1.10, 1.30)])

    assert _detail(rows) == [("finestra", 1, "reserve", 1.10, "photo", None)]


@pytest.mark.parametrize(("photo", "width", "size"), [(_SAME, 1.10, "photo"), (_DIFFERENT, None, "reserve")])
def test_a_window_is_sized_only_when_the_photo_leaves_no_doubt(
    photo: list[StoredWindow], width: float | None, size: str
) -> None:
    for said in ([], [_said(opening=None)]):
        assert _detail(resolve_windows(said, photo, [])) == [("finestra", 1, "reserve", width, size, None)]
    assert _detail(resolve_windows([_said(2, opening=None)], photo, [])) == [
        ("finestra", 2, "declared", width, size, None)
    ]


def test_all_the_windows_seen_keep_each_its_size() -> None:
    rows = resolve_windows([_said(3)], _DIFFERENT, [])

    assert _detail(rows) == [
        ("finestra", 2, "declared", 1.20, "photo", "battente"),
        ("finestra", 1, "declared", 0.60, "photo", "battente"),
    ]


def test_a_size_said_without_a_number_takes_no_number_from_the_photo() -> None:
    [row] = resolve_windows([_said(width=1.00, height=1.10)], _DIFFERENT, [])

    assert (row.count, row.count_source, row.width_m, row.size_source) == (1, "reserve", 1.00, "declared")


def test_a_size_said_without_a_number_keeps_the_numbers_the_client_gave_before() -> None:
    stored = [_row(2, 1.20, 1.40, number="declared"), _row(1, 0.60, 0.80, number="declared")]

    [row] = resolve_windows([_said(width=1.00, height=1.10)], stored, [])

    assert (row.count, row.count_source) == (3, "declared")


def test_the_opening_from_the_chat_stays_with_the_photo_size() -> None:
    stored = [StoredWindow(kind="finestra", count=1, width_m=1.0, height_m=1.0, opening="scorrevole",
                           size_source="photo", count_source="reserve")]

    rows = unit_windows([], stored, _SAME)

    assert _detail(rows) == [("finestra", 1, "reserve", 1.10, "photo", "scorrevole")]


def test_the_team_hears_how_many_windows_the_photo_shows() -> None:
    one = _row(1, 1.10, 1.30, number="reserve")

    assert module.unasked_notes([one], _SAME) == [
        "La foto mostra 3 finestre, il cliente non ha detto quante: calcolate 1, da chiedere"
    ]
    assert module.unasked_notes([one], [_row(1, 1.10, 1.30)]) == []  # nothing more to ask
    assert module.unasked_notes([_row(1, number="declared")], _SAME) == []  # the client said it


@pytest.mark.parametrize("photo", [_DIFFERENT, [_row(1, 1.20, 1.40), _row(1, size="reserve")]])
@pytest.mark.parametrize("repeated", [True, False], ids=["said_again", "not_said"])
def test_the_rows_do_not_change_when_nobody_changes_anything(photo: list[StoredWindow], repeated: bool) -> None:
    """A recalculation reads the rows it stored: sizes split by the photo stay."""
    said = [_said(sum(row.count for row in photo), opening=None)]
    first = unit_windows(said, [], photo)

    assert unit_windows(said if repeated else [], first, photo) == first


def test_a_kind_the_client_took_out_on_the_card_is_not_reported_again() -> None:
    rows = [_row(1, 1.20, 1.40, size="confirmed", number="confirmed")]

    assert module.unasked_notes(rows, [_row(1, 1.20, 1.40), _row(1, 1.00, 2.30, kind="porta_finestra")]) == []


def test_a_window_the_photo_could_not_size_does_not_hide_the_size_of_the_others() -> None:
    photo = [_row(2, 1.20, 1.40), _row(1, size="reserve")]

    assert _detail(resolve_windows([_said(opening=None)], photo, [])) == [
        ("finestra", 1, "reserve", 1.20, "photo", None)
    ]



# ── The doubts the photo leaves, as data (1.1-bis) ────────────────────────────


def test_more_windows_than_counted_is_a_count_doubt() -> None:
    reserve = _row(1, size="reserve", number="reserve")

    assert module.window_doubts([reserve], [_row(3, 1.20, 1.40)]) == [
        module.WindowDoubt("finestra", module.DoubtReason.COUNT, shown=3, counted=1)
    ]


def test_a_kind_not_asked_is_a_kind_doubt() -> None:
    door = _row(1, kind="porta_finestra")

    assert module.window_doubts([_row(number="declared")], [_row(), door]) == [
        module.WindowDoubt("porta_finestra", module.DoubtReason.KIND, shown=1, counted=0)
    ]


def test_confirmed_rows_leave_no_doubt() -> None:
    confirmed = _row(1, size="reserve", number="confirmed")

    assert module.window_doubts([confirmed], [_row(3), _row(1, kind="porta_finestra")]) == []


# ── The client's notice of a standard window (1.1-bis) ────────────────────────

_CARD = "Puoi completare il dato nella scheda qui sotto."


@pytest.mark.parametrize(("row", "sentence"), [
    (_row(size="reserve", number="reserve"),
     "Non mi hai indicato numero e misure delle finestre: per ora calcolo 1 finestra di misura standard."),
    (_row(width=1.2, height=1.4, number="reserve"),
     "Non mi hai detto quante sono le finestre: per ora ne calcolo 1."),
    (_row(count=3, size="reserve", number="declared"),
     "Non mi hai indicato le misure delle finestre: per ora uso una misura standard."),
    (_row(kind="porta_finestra", size="reserve", number="reserve"),
     "Non mi hai indicato numero e misure delle porte-finestre: per ora calcolo 1 porta-finestra di misura standard."),
], ids=["nothing", "no_number", "no_size", "porta_finestra"])
def test_the_client_is_told_what_is_counted_as_standard(row: StoredWindow, sentence: str) -> None:
    assert reserve_notice([row], on_card=True) == f"\n\n{sentence} {_CARD}"


def test_two_rooms_without_a_number_are_two_windows() -> None:
    rows = [_row(width=1.2, height=1.4, number="reserve")] * 2

    assert "per ora ne calcolo 2." in reserve_notice(rows, on_card=True)


def test_with_the_team_the_client_is_asked_to_write_it() -> None:
    notice = reserve_notice([_row(size="reserve", number="reserve")], on_card=False)

    assert notice.endswith("di misura standard. Se me lo scrivi, aggiorno la richiesta.")


def test_the_sentences_do_not_point_to_the_card() -> None:
    assert reserve_sentences([_row(width=1.2, height=1.4, number="reserve")]) == (
        "Non mi hai detto quante sono le finestre: per ora ne calcolo 1."
    )


def test_confirmed_rows_have_no_sentence() -> None:
    assert reserve_sentences([_row(width=1.2, height=1.4, size="confirmed", number="confirmed")]) == ""


@pytest.mark.parametrize("rows", [
    [], [_row(width=1.2, height=1.4, size="declared", number="declared")],
    [_row(width=1.2, height=1.4, size="confirmed", number="confirmed")],
], ids=["no_windows", "declared", "confirmed"])
def test_known_windows_need_no_notice(rows: list[StoredWindow]) -> None:
    assert reserve_notice(rows, on_card=True) == ""


@pytest.mark.parametrize("question", [
    "Quante finestre sono e quanto sono grandi?",
    "Che dimensioni hanno le porte-finestre?",
    "Puoi indicarmi le misure degli infissi?",
    "Quanti serramenti vuoi sostituire?",
])
def test_a_question_on_number_or_size_of_windows(question: str) -> None:
    assert asks_window_data(question)


@pytest.mark.parametrize("question", [
    "A battente o scorrevoli?",
    "Quanti metri quadri misura il pavimento?",
    "Di che materiale vuoi gli infissi?",
    "Quante finestre sono e di che materiale le vuoi?",
    "A che piano sono le finestre e quanto sono grandi?",
    "Quanto è grande la camera?",
    "Quanti metri quadri è la stanza con le finestre?",
    "Quante porte interne e finestre vuoi cambiare?",
    "Quanto misurano le pareti con le finestre?",
])
def test_other_questions_stay(question: str) -> None:
    assert not asks_window_data(question)
