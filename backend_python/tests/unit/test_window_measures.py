"""The windows of a quote unit: square metres, reserves and the team's notes, by code (L5)."""
from decimal import Decimal

from src.schemas.windows import StoredWindow, WindowKind, WindowOpening, WindowSource
from src.services.insight_engine import InsightAnalysis, WindowSaid
from src.services.window_measures import (
    reference_note,
    resolve_windows,
    unit_windows,
    window_measures,
    window_notes,
)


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


def test_a_photo_kind_the_client_did_not_count_is_not_added_to_a_counted_list() -> None:
    door = _row(1, 1.00, 2.30, kind="porta_finestra")

    assert [r.kind for r in resolve_windows([_said(2)], [door], [])] == ["finestra"]
    assert [r.kind for r in resolve_windows([_said()], [door], [])] == ["finestra", "porta_finestra"]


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
