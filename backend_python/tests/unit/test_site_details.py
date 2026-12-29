"""The floor and the lift of the building (L5 PR 6): what the chat said, merged with what the
house already holds, and the checks the team reads."""
from decimal import Decimal

import pytest
from src.schemas.intervention_spec import RoomInterventionSpec
from src.schemas.quote import QuoteFinancials, QuoteSchema, RevisionRoomSpec
from src.schemas.site_details import SiteDetails
from src.schemas.windows import StoredWindow
from src.services.quote_build import BuiltDraft
from src.services.site_details import (
    SITE_DETAILS,
    merged_site,
    site_from_session,
    site_notes,
    with_site_checks,
)

EMPTY = SiteDetails()


def _site(floor: int | None = None, second: int | None = None, lift: bool | None = None) -> SiteDetails:
    return SiteDetails(floor_number=floor, second_floor=second, has_elevator=lift)


def _read_back(site: SiteDetails) -> SiteDetails:
    return site_from_session({SITE_DETAILS: site.model_dump()})


def _facts(site: SiteDetails) -> tuple[int | None, int | None, bool | None, bool]:
    return site.floor_number, site.second_floor, site.has_elevator, site.floors_to_check


def test_ground_floor_and_no_lift_are_answers():
    stored = merged_site(EMPTY, [_site(floor=0, lift=False)])

    assert _facts(_read_back(stored)) == (0, None, False, False)


def test_a_missing_floor_does_not_erase_the_known_one():
    stored = _site(floor=4, lift=False)

    assert merged_site(stored, [EMPTY, EMPTY]) == stored
    assert merged_site(stored, []) == stored
    assert _facts(merged_site(stored, [_site(lift=True)])) == (4, None, True, False)


def test_a_home_on_two_floors_keeps_both():
    merged = merged_site(EMPTY, [_site(floor=5, second=4)])

    assert _facts(merged) == (4, 5, None, False)


def test_one_room_saying_two_floors_is_enough():
    merged = merged_site(EMPTY, [_site(floor=5), _site(floor=4, second=5)])

    assert _facts(merged) == (4, 5, None, False)


def test_a_room_on_one_of_the_two_floors_changes_nothing():
    stored = _site(floor=4, second=5, lift=False)

    assert merged_site(stored, [_site(floor=5)]) == stored


def test_a_floor_outside_the_two_stands_alone():
    stored = _site(floor=4, second=5, lift=False)

    assert _facts(merged_site(stored, [_site(floor=2)])) == (2, None, None, False)


def test_two_floors_not_said_to_be_one_home_are_to_check():
    merged = merged_site(EMPTY, [_site(floor=4), _site(floor=3)])

    assert _facts(merged) == (4, 3, None, True)
    assert _facts(_read_back(merged)) == (4, 3, None, True)
    assert _facts(merged_site(merged, [_site(floor=4)])) == (4, None, None, False)
    assert _facts(merged_site(merged, [_site(floor=3, second=4)])) == (3, 4, None, False)


@pytest.mark.parametrize("said", [
    [_site(floor=4), _site(floor=3), _site(floor=2)],
    [_site(floor=4, second=3), _site(floor=2)],
])
def test_more_than_two_floors_keep_two_to_check(said: list[SiteDetails]):
    merged = merged_site(EMPTY, said)

    assert merged.floors_to_check
    assert merged.second_floor is not None


def test_opposite_lifts_keep_the_stored_one():
    opposite = [_site(lift=True), _site(lift=False)]

    assert merged_site(_site(floor=4, lift=False), opposite).has_elevator is False
    assert merged_site(EMPTY, opposite).has_elevator is None


def test_a_new_answer_replaces_the_stored_lift():
    assert merged_site(_site(floor=4, lift=False), [_site(lift=True)]).has_elevator is True


def test_a_new_floor_forgets_the_old_lift():
    assert _facts(merged_site(_site(floor=4, lift=False), [_site(floor=2)])) == (2, None, None, False)


def test_a_first_floor_keeps_a_lift_said_before():
    assert _facts(merged_site(_site(lift=False), [_site(floor=2)])) == (2, None, False, False)


@pytest.mark.parametrize(("site", "note"), [
    (_site(floor=4, lift=False), "Infissi al 4° piano, senza ascensore: verificare trasporto e montaggio"),
    (_site(floor=4), "Infissi al 4° piano, ascensore non indicato: verificare trasporto e montaggio"),
    (_site(lift=False),
     "Infissi in un edificio senza ascensore, piano non indicato: verificare trasporto e montaggio"),
    (_site(floor=5, second=4, lift=False),
     "Infissi in un appartamento su due piani (4° piano e 5° piano), senza ascensore: "
     "verificare trasporto e montaggio"),
])
def test_the_access_warning_reads(site: SiteDetails, note: str):
    assert site_notes(site, windows=True) == [note]


def test_ground_and_first_floor_without_a_lift_warn():
    assert site_notes(_site(floor=0, second=1, lift=False), windows=True) == [
        "Infissi in un appartamento su due piani (piano terra e 1° piano), senza ascensore: "
        "verificare trasporto e montaggio"
    ]


@pytest.mark.parametrize("site", [
    _site(floor=0, lift=False), _site(floor=-1), _site(floor=4, lift=True), _site(), _site(lift=True),
])
def test_no_warning_with_a_lift_or_at_ground_floor(site: SiteDetails):
    assert site_notes(site, windows=True) == []


def test_floors_to_check_are_named_even_without_windows():
    site = merged_site(EMPTY, [_site(floor=4), _site(floor=3)])
    check = "Il cliente ha indicato 4° piano e 3° piano: casa su due piani o correzione, da verificare"

    assert site_notes(site, windows=False) == [check]
    # The first floor said holds for the access warning.
    assert site_notes(site, windows=True) == [
        check, "Infissi al 4° piano, ascensore non indicato: verificare trasporto e montaggio"
    ]


def _built(windows: list[StoredWindow]) -> BuiltDraft:
    spec = RoomInterventionSpec(windows=windows, library_version="2.0.0", generated_at="2026-12-29T10:00:00Z")
    quote = QuoteSchema(project_id="p1", user_id="u1", items=[], financials=QuoteFinancials(subtotal=Decimal("100.00")))
    return BuiltDraft(quote=quote, manual_work=[], ai_warnings=[], specs=[RevisionRoomSpec(room_id=None, spec=spec)])


def test_the_floor_warns_only_with_windows():
    site = _site(floor=4, lift=False)
    window = StoredWindow(
        kind="finestra", count=2, width_m=1.2, height_m=1.4, size_source="declared", count_source="declared"
    )
    without = _built([])

    assert with_site_checks(without, site) == without
    built = _built([window])
    warned = with_site_checks(built, site)
    assert [(w.kind, w.message) for w in warned.ai_warnings] == [
        ("site_check", "Infissi al 4° piano, senza ascensore: verificare trasporto e montaggio")
    ]
    assert warned.quote is built.quote


@pytest.mark.parametrize("raw", ["quarto piano", ["4"], {"floor_number": 99}])
def test_unreadable_site_details_are_empty(raw: object):
    assert site_from_session({SITE_DETAILS: raw}) == EMPTY


def test_fields_of_a_later_release_are_ignored():
    assert site_from_session({SITE_DETAILS: {"floor_number": 2, "ztl": True}}) == _site(floor=2)
    assert site_from_session({}) == EMPTY
