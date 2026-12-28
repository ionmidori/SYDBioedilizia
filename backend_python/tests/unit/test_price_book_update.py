"""The new codes and confirmed prices of the technician's answers (card L3, plan 000.2), and
what the team corrected on an old code holding for the code that takes its place."""
from collections.abc import Iterator
from dataclasses import replace

import pytest
from src.schemas.intervention_spec import RoomInterventionSpec, StoredExtraItem, StoredMeasure, StoredPackage
from src.schemas.price_book import PriceBookItem, PutPriceBookBody
from src.schemas.quote import QuoteItem
from src.schemas.room import DEFAULT_ROOM_ID
from src.services import price_book
from src.services.assembly_library import load_library
from src.services.insight_engine import SKUItemSuggestion
from src.services.intervention_expansion import TAKEN_OUT_AGAIN_KIND, Expansion
from src.services.price_book_update import load_update, successors
from src.services.pricing_service import PricingService
from src.services.quote_build import BuiltDraft, build_draft, build_draft_keeping, without_removed
from src.services.quote_carry_over import CurrentQuote
from src.services.quoted_works import QuotedWorks, add_quoted_works, quoted_works
from src.utils.datetime_utils import utc_now
from tests.unit.new_price_book import new_book as _new_book
from tests.unit.new_price_book import old_book
from tests.unit.test_quote_carry_over_specs import PID, ROOMS, UID, _line, _spec, _unit
from tests.unit.test_quoted_works import _analysis

# The plan's table (000.2), not the data file's copy of it.
CONFIRMED = {
    "DEM-001": 27.5, "DEM-002": 25, "DEM-003": 25, "PAV-004": 35, "IMP-ID-001": 280, "PAV-001": 50,
    "BAG-RIV-001": 50, "PAV-005": 90, "PIT-001": 15, "MUR-005": 12.5, "CS-001": 70, "TERM-PAV-001": 80,
    "BAG-POSA-001": 650, "BAG-PIATTO-001": 250, "BAG-IMP-002": 90, "DEM-009": 100, "TERM-RAD-002": 100,
    "TERM-CAL-002": 350, "TERM-CAL-003": 1100, "INF-FIN-003": 400, "INF-PFI-001": 400, "INF-POR-004": 80, "MUR-006": 100,
    "MUR-007": 67.5, "MUR-008": 25, "CUC-ID-001": 300, "CUC-RIV-001": 42.5, "DEM-010": 375, "PAV-006": 6,
    "INF-CTR-001": 37.5, "INF-SOG-001": 150, "SMAL-003": 160,
}
REPLACED = {
    "BAG-SAN-001": {"BAG-POSA-001"}, "BAG-BOX-001": {"BAG-POSA-001"}, "IMP-ID-002": {"BAG-PIATTO-001"},
    "BAG-IMP-001": {"BAG-IMP-002"}, "DEM-006": {"DEM-009"}, "TERM-RAD-001": {"TERM-RAD-002"},
    "TERM-CAL-001": {"TERM-CAL-002", "TERM-CAL-003"}, "INF-FIN-001": {"INF-FIN-003"},
    "INF-FIN-002": {"INF-FIN-003"}, "INF-POR-001": {"INF-POR-004"}, "MUR-001": {"MUR-006"},
    "IMP-ID-001": {"CUC-ID-001"},
}


@pytest.fixture(autouse=True)
def _with_the_new_codes() -> Iterator[None]:
    PricingService.reset_price_book_cache()
    PricingService.apply_price_book(_new_book(), version=2)
    yield
    PricingService.reset_price_book_cache()


# ── The data ──────────────────────────────────────────────────────────────────


def test_every_replaced_code_has_a_new_one() -> None:
    update = load_update()
    new = {n.item.sku for n in update.new_items}
    every_code = {i["sku"] for i in _new_book()}

    assert {old: set(successors(old)) for old in every_code if successors(old)} == REPLACED
    assert new <= {i["sku"] for i in price_book.seed_items()}
    # IMP-ID-001 stays: the bathroom still uses it, only the kitchen has its own.
    assert set(update.retired) == set(REPLACED) - {"IMP-ID-001"}


def test_the_update_has_the_confirmed_prices() -> None:
    update = load_update()
    prices = {n.item.sku: n.item.unit_price for n in update.new_items}
    prices |= {c.sku: c.now.unit_price for c in update.price_changes if c.now.unit_price is not None}
    assert prices == CONFIRMED


def test_what_the_update_says_it_replaces_is_the_bundled_price_book() -> None:
    """A wrong `was` would read as a hand edit of the admin. The seed takes the new values with L4."""
    seed = {i["sku"]: i for i in price_book.seed_items()}
    old = {i["sku"]: i for i in old_book()}
    update = load_update()
    for change in update.price_changes:
        for field, was in change.was.model_dump(exclude_unset=True).items():
            assert seed[change.sku].get(field) in (was, getattr(change.now, field)), (change.sku, field)
    for sku, was in update.retired.items():
        assert sku not in seed, sku
        for field, value in was.model_dump(exclude_unset=True).items():
            assert old[sku].get(field) == value, (sku, field)


def test_the_bundled_price_book_has_the_new_codes_and_prices() -> None:
    seed = {i["sku"]: i for i in price_book.seed_items()}
    update = load_update()
    for new in update.new_items:
        assert seed.get(new.item.sku) == new.item.model_dump(exclude_none=True), new.item.sku
    for change in update.price_changes:
        for field, now in change.now.model_dump(exclude_unset=True).items():
            assert seed[change.sku].get(field) == now, (change.sku, field)


def test_the_new_price_book_can_be_saved() -> None:
    PutPriceBookBody(items=[PriceBookItem(**item) for item in _new_book()])


# ── The team's corrections ────────────────────────────────────────────────────


def _team(sku: str, price: float = 700, room_id: str | None = "bagno1") -> QuoteItem:
    return QuoteItem(sku=sku, description=sku, unit="ps", qty=1, unit_price=price, total=price,
                     room_id=room_id, manual_override=True)


def _quoted(sku: str, price: float) -> QuoteItem:
    """A computed line of the quote: no one of the team touched it."""
    return _team(sku, price).model_copy(update={"manual_override": False})


def _bath(*skus: str) -> RoomInterventionSpec:
    return _spec(measures=[StoredMeasure(name="mq", value=6, source="declared")],
                 extra_items=[StoredExtraItem(sku=sku, qty=1) for sku in skus])


def _kitchen_asked(
    items: list[QuoteItem], spec: RoomInterventionSpec, removed: tuple[str, ...] = ()
) -> BuiltDraft:
    """The client asks for a kitchen top: the bathroom, quoted as `items` (the team took `removed`
    out), is computed again from its stored `spec`."""
    current = CurrentQuote(items=items, rooms=[], manual_work=[],
                           taken_out={("bagno1", sku): utc_now() for sku in removed})
    built, _ = build_draft_keeping(
        PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))], ROOMS,
        to_quote=True, current=current, archived_room_ids=set(), keep_archived=True, rest_of_home_quoted=False,
        stored_specs={"bagno1": spec},
    )
    return built


def _skus(built: BuiltDraft, room_id: str = "bagno1") -> list[str]:
    return sorted(i.sku for i in built.quote.items if i.room_id == room_id)


def _said(built: BuiltDraft, *skus: str) -> list[str]:
    return [w.message for w in built.ai_warnings if all(sku in w.message for sku in skus)]


def test_an_edited_line_is_not_doubled_by_its_new_code() -> None:
    spec = _bath("BAG-POSA-001", "DEM-009")
    first = _kitchen_asked([_team("BAG-SAN-001")], spec)
    second = _kitchen_asked(first.quote.items, spec)

    assert _skus(first) == ["BAG-SAN-001", "DEM-009"]
    assert _said(first, "BAG-SAN-001", "BAG-POSA-001")
    assert (second.quote.items, second.ai_warnings) == (first.quote.items, first.ai_warnings)


def test_an_edited_line_replaced_by_two_codes_keeps_both_out() -> None:
    """The boiler is the home's ("Generale"): its new lines are left out wherever they are."""
    built = _kitchen_asked(
        [_team("TERM-CAL-001", 1400, DEFAULT_ROOM_ID)], _bath("TERM-CAL-002", "TERM-CAL-003", "DEM-009")
    )
    assert [i.sku for i in built.quote.items if i.sku.startswith("TERM-CAL")] == ["TERM-CAL-001"]


def test_an_analysed_room_keeps_the_edited_line_alone() -> None:
    """The room the client asks about: the team's line comes with the analysis (`team_lines`)."""
    current = CurrentQuote(items=[_team("BAG-SAN-001")], rooms=[], manual_work=[])
    unit = _unit("bagno1", "Bagno", _line("BAG-POSA-001", "1"), _line("DEM-009", "1"))
    built, _ = build_draft_keeping(
        PID, UID, [unit], ROOMS, to_quote=True, current=current, archived_room_ids=set(), keep_archived=True,
        rest_of_home_quoted=False, team_lines=current.items,
    )
    assert _skus(built) == ["BAG-SAN-001", "DEM-009"]


def test_a_chat_without_rooms_keeps_the_edited_line_alone() -> None:
    unit = _unit(None, None, _line("BAG-POSA-001", "1"), _line("DEM-009", "1"))  # pyright: ignore[reportArgumentType]
    current = CurrentQuote(items=[_team("BAG-SAN-001", room_id=None)], rooms=[], manual_work=[])
    built, _ = build_draft_keeping(
        PID, UID, [unit], ROOMS, to_quote=False, current=current, archived_room_ids=set(), keep_archived=True,
        rest_of_home_quoted=False,
    )
    assert sorted(i.sku for i in built.quote.items) == ["BAG-SAN-001", "DEM-009"]


def test_the_old_code_still_computed_changes_nothing() -> None:
    """The bathroom's water point is not the kitchen's: its correction touches no other code."""
    unit = _unit(None, None, _line("IMP-ID-001", "4"), _line("CUC-ID-001", "1"))  # pyright: ignore[reportArgumentType]
    current = CurrentQuote(items=[_team("IMP-ID-001", 300, None)], rooms=[], manual_work=[])
    built, _ = build_draft_keeping(
        PID, UID, [unit], ROOMS, to_quote=False, current=current, archived_room_ids=set(), keep_archived=True,
        rest_of_home_quoted=False,
    )
    assert sorted(i.sku for i in built.quote.items) == ["CUC-ID-001", "IMP-ID-001"]


def test_a_line_of_the_team_beside_a_computed_one_replaces_nothing() -> None:
    """The team added one more: the computed line's new code is still the client's work."""
    spec = _bath("BAG-POSA-001")
    first = _kitchen_asked([_quoted("BAG-SAN-001", 550), _team("BAG-SAN-001")], spec)
    second = _kitchen_asked(first.quote.items, spec)

    assert _skus(first) == _skus(second) == ["BAG-POSA-001", "BAG-SAN-001"]


def test_a_removed_line_stays_out_under_its_new_code() -> None:
    """The box alone was taken out: the one fitting of sanitary ware and box goes too, and the
    team is told (T2: a part is priced by hand)."""
    spec = _bath("BAG-POSA-001", "DEM-009")
    built = _kitchen_asked([_quoted("DEM-009", 100)], spec, removed=("BAG-BOX-001",))

    assert _skus(built) == ["DEM-009"]
    assert _said(built, "BAG-BOX-001", "BAG-POSA-001")


def test_a_removed_line_given_again_by_a_newer_analysis_is_flagged_as_taken_out() -> None:
    """The chat then says the work stays out (`quote_tools`, TAKEN_OUT_AGAIN_KIND)."""
    newer = _bath("BAG-POSA-001", "DEM-009").model_copy(update={"generated_at": utc_now().replace(year=2030)})
    built = _kitchen_asked([_quoted("DEM-009", 100)], newer, removed=("BAG-SAN-001",))
    assert [w.skus for w in built.ai_warnings if w.kind == TAKEN_OUT_AGAIN_KIND] == [["BAG-POSA-001"]]


def test_the_new_code_the_team_wrote_itself_stays() -> None:
    """The team moved the line to the new code by hand: nothing to warn about."""
    built = _kitchen_asked([_team("BAG-POSA-001", 650)], _bath("BAG-POSA-001"), removed=("BAG-SAN-001",))
    assert _skus(built) == ["BAG-POSA-001"]
    assert not _said(built, "BAG-SAN-001")


def test_a_draft_without_corrections_has_the_new_lines() -> None:
    built = build_draft(PID, UID, [_unit("bagno1", "Bagno", _line("BAG-POSA-001", "1"))], ROOMS, to_quote=True)
    assert _skus(built) == ["BAG-POSA-001"]
    assert built.ai_warnings == []


def test_quoted_lines_on_old_codes_are_read_as_the_new_ones() -> None:
    """The bathroom is analysed again: the sanitary ware and box it had are the fitting the spec
    gives now, not two more works next to it."""
    quoted_lines = [_quoted("BAG-SAN-001", 550), _quoted("BAG-BOX-001", 650)]
    current = CurrentQuote(items=quoted_lines, rooms=[], manual_work=[])
    spec = _spec(packages=[StoredPackage(assembly_id="ASM-BAGNO-FULL")])

    def expand_spec(stored: RoomInterventionSpec) -> Expansion:
        fitting = replace(_line("BAG-POSA-001", "1"), assembly_id="ASM-BAGNO-FULL")
        return Expansion(lines=[fitting] if stored.packages else [])

    quoted = quoted_works(
        current, "bagno1", spec, expand_spec, {"BAG-SAN-001", "BAG-BOX-001", "BAG-POSA-001"}, use_prezzario=False,
    )

    assert dict(quoted.lines) == {"BAG-POSA-001": 1}
    assert "ASM-BAGNO-FULL" in quoted.exact
    assert quoted.descriptions["BAG-POSA-001"]


@pytest.mark.parametrize("edited", [True, False], ids=["edited", "removed"])
def test_without_rooms_the_bathroom_s_water_point_says_nothing_of_the_kitchen_s(edited: bool) -> None:
    """One list for the whole home: a correction on the water point, still in use, may be the
    bathroom's. The kitchen's is another work."""
    unit = _unit(None, None, _line("CUC-ID-001", "1"))  # pyright: ignore[reportArgumentType]
    current = CurrentQuote(
        items=[_team("IMP-ID-001", 300, None)] if edited else [], rooms=[], manual_work=[],
        taken_out={} if edited else {(None, "IMP-ID-001"): utc_now()},
    )
    spec = _bath("CUC-ID-001")
    built, _ = build_draft_keeping(
        PID, UID, [unit], ROOMS, to_quote=False, current=current, archived_room_ids=set(), keep_archived=True,
        rest_of_home_quoted=False,
    )
    left = without_removed(unit.expansion, spec, current, None)

    assert "CUC-ID-001" in [i.sku for i in built.quote.items]
    assert [line.sku for line in left.lines] == ["CUC-ID-001"]


def test_a_new_code_read_from_an_old_line_has_its_own_name() -> None:
    """The model names the works the client drops by these names: fitting and supply differ."""
    current = CurrentQuote(items=[_quoted("TERM-CAL-001", 1200)], rooms=[], manual_work=[])

    def expand_spec(stored: RoomInterventionSpec) -> Expansion:
        return Expansion(lines=[_line("TERM-CAL-002", "1"), _line("TERM-CAL-003", "1")])

    quoted = quoted_works(
        current, "bagno1", _bath(), expand_spec, {"TERM-CAL-001", "TERM-CAL-002", "TERM-CAL-003"},
        use_prezzario=False,
    )

    names = {new.item.sku: new.item.description for new in load_update().new_items}
    assert quoted.descriptions["TERM-CAL-002"] == names["TERM-CAL-002"]
    assert quoted.descriptions["TERM-CAL-003"] == names["TERM-CAL-003"]


def _bathroom_quoted(lines: list[QuoteItem], *given: tuple[str, str]) -> QuotedWorks:
    """The quoted bathroom, whose stored package now gives the lines `given` (code, quantity)."""
    def expand_spec(stored: RoomInterventionSpec) -> Expansion:
        fitted = [replace(_line(sku, qty), assembly_id="ASM-BAGNO-FULL") for sku, qty in given]
        return Expansion(lines=fitted if stored.packages else [])

    current = CurrentQuote(items=lines, rooms=[], manual_work=[])
    spec = _spec(packages=[StoredPackage(assembly_id="ASM-BAGNO-FULL")])
    book = {str(i["sku"]) for i in _new_book()}
    return quoted_works(current, "bagno1", spec, expand_spec, book, use_prezzario=False)


@pytest.mark.parametrize(
    ("dropped", "stays"), [((), True), (("ASM-BAGNO-FULL",), False)], ids=["package kept", "package dropped"],
)
def test_a_line_the_team_edited_on_an_old_code_is_the_same_work_as_its_new_one(
    dropped: tuple[str, ...], stays: bool
) -> None:
    quoted = _bathroom_quoted([_team("BAG-SAN-001"), _quoted("PAV-001", 30)], ("BAG-POSA-001", "1"), ("PAV-001", "1"))
    # The package stays one: the team's line stands for the fitting it would compute.
    assert "ASM-BAGNO-FULL" in quoted.exact

    analysis = _analysis(dropped=dropped, suggestions=())
    merged = add_quoted_works(analysis, quoted, load_library(), {}, lambda part: [])

    team = [i.sku for i in merged.team_lines] if merged is not None else [i.sku for i in quoted.team_lines]
    assert team == (["BAG-SAN-001"] if stays else [])


def test_a_line_the_team_edited_is_checked_when_its_new_code_is_asked() -> None:
    quoted = _bathroom_quoted([_team("BAG-SAN-001")], ("BAG-POSA-001", "1"))
    suggestion = SKUItemSuggestion(sku="BAG-POSA-001", qty=1, ai_reasoning="richiesta", phase="Lavori")
    merged = add_quoted_works(_analysis(suggestions=(suggestion,)), quoted, load_library(), {}, lambda part: [])

    assert merged is not None
    assert [note for note in merged.notes if note.startswith("BAG-SAN-001")]


@pytest.mark.parametrize(
    ("old", "new", "kept"),
    [
        ([("BAG-SAN-001", 2.0), ("BAG-BOX-001", 1.0)], "BAG-POSA-001", 2),
        ([("INF-FIN-001", 3.0)], "INF-FIN-003", 5),  # pieces become square metres: the spec's
    ],
    ids=["same unit", "another unit"],
)
def test_an_old_line_keeps_its_quoted_quantity_on_the_new_code(
    old: list[tuple[str, float]], new: str, kept: int
) -> None:
    book = {str(i["sku"]): i for i in _new_book()}
    lines = [
        _quoted(sku, 100).model_copy(update={"qty": qty, "unit": book[sku]["unit"]}) for sku, qty in old
    ]
    if new == "BAG-POSA-001":
        lines = [line.model_copy(update={"unit": "ps"}) for line in lines]
        quoted = _bathroom_quoted(lines, (new, "1"))
    else:
        quoted = _bathroom_quoted(lines, (new, "5"))

    assert dict(quoted.lines) == {new: kept}
