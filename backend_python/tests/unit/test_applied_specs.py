"""The rooms' stored specs follow the quote when the team applies a proposal, or goes back on it
(src/services/applied_specs.py).

A proposal is analysed while the team has the quote: its specs stay with it. Once applied, a
room computed again from its old spec lost the works the proposal had added (26 Dec 2026: two
light points in the bathroom), and brought back the ones it had taken out."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from src.core.exceptions import ProposalOutdatedError
from src.repositories import spec_store
from src.repositories.spec_store import SpecStore
from src.schemas.admin_quote import QuoteProposal
from src.schemas.intervention_spec import (
    ClientRequest,
    RoomInterventionSpec,
    StoredAdminCheck,
    StoredExtraItem,
    StoredMeasure,
    StoredPackage,
    StoredPackageChoice,
)
from src.schemas.quote import QuoteItem, RevisionRoomSpec
from src.schemas.windows import StoredWindow
from src.services import admin_quotes as svc
from src.services.quote_build import BuiltDraft, build_draft, build_draft_keeping
from src.services.quote_drafts import build_revision, read_current_quote
from src.services.quote_proposal import proposal_payload
from src.utils.datetime_utils import utc_now
from tests.unit.firestore_fakes import FakeDb, FakeTransaction
from tests.unit.test_confirmation_service import _confirmed_home, _measure
from tests.unit.test_quote_carry_over_specs import BATH, ROOMS, UID, _expanded, _line, _unit

PID, ADMIN = "p1", "admin-a"
QUOTE = ("projects", PID, "private_data", "quote")
ROOM = ("projects", PID, "rooms", "bagno1")
ROOM_DATA = ("projects", PID, "private_data", "room_bagno1")
T0 = utc_now() - timedelta(days=1)
POINTS = "IMP-EL-003"


def _hours(n: int) -> Any:
    return T0 + timedelta(hours=n)


def _bath(at: int, **fields: Any) -> RoomInterventionSpec:
    return BATH.model_copy(update={"generated_at": _hours(at), **fields})


# The bathroom as first quoted, and as the client's change (analysed at 4) makes it.
FIRST = _bath(0)
WITH_POINTS = _bath(4, extra_items=[StoredExtraItem(sku=POINTS, qty=2)])
AT_8_MQ = _bath(4, measures=[StoredMeasure(name="mq", value=8, source="declared")])
DRAINS = ClientRequest(intent="do_not_touch", element="scarichi", words="non spostate gli scarichi")
FLOOR_ONLY = _bath(4, packages=[StoredPackage(assembly_id="ASM-PAVIMENTO")])


def _draft(spec: RoomInterventionSpec) -> BuiltDraft:
    return build_draft(PID, UID, [_expanded("bagno1", "Bagno", "bagno", spec)], ROOMS, to_quote=True)


def _put_draft(db: FakeDb, version: int, spec: RoomInterventionSpec) -> None:
    built = _draft(spec)
    db.put(*QUOTE, "revisions", str(version), build_revision(
        version, built.quote.items, built.quote.financials, None, "ai", None, _hours(version),
        rooms=built.quote.rooms, specs=built.specs,
    ))
    db.put(*QUOTE, {
        "status": "in_review", "version": version, "user_id": UID,
        "items": [i.model_dump(mode="json") for i in built.quote.items],
        "rooms": [r.model_dump(mode="json") for r in built.quote.rooms],
        "financials": built.quote.financials.model_dump(mode="json"),
    })


def _home(stored: RoomInterventionSpec | None = FIRST, **room: Any) -> FakeDb:
    """The team has the quote of the first bathroom (version 1)."""
    db = FakeDb()
    _put_draft(db, 1, FIRST)
    db.put(*ROOM, {"label": "Bagno", "room_type": "bagno", **room})
    if stored is not None:
        db.put(*ROOM_DATA, {"doc_type": "room", "intervention_spec": stored.model_dump(), "photo_estimate": {"mq": 6}})
    return db


async def _apply(
    db: FakeDb, spec: RoomInterventionSpec, *, based_on: int = 1, kitchen: RoomInterventionSpec | None = None
) -> None:
    """The team applies the proposal analysed as `spec`, made on version `based_on`; the `kitchen`
    is in it as it was, computed again from its stored spec."""
    built = _draft(spec)
    proposal = QuoteProposal(
        based_on_version=based_on, created_at=_hours(5), summary="Modifica", items=built.quote.items,
        rooms=built.quote.rooms, financials=built.quote.financials,
        specs=[
            RevisionRoomSpec(room_id="bagno1", spec=spec),
            *([RevisionRoomSpec(room_id="cucina1", spec=kitchen)] if kitchen is not None else []),
        ],
    )
    db.put("projects", PID, "private_data", "quote_proposal", proposal_payload(proposal))
    await svc.apply_proposal_tx(
        FakeTransaction(db), db, PID, ADMIN, db.get_data(*QUOTE)["version"], _hours(6),
        proposal_created_at=proposal.created_at,
    )


async def _restore(db: FakeDb, version: int, *, expected: int) -> None:
    await svc.restore_revision_tx(
        FakeTransaction(db), db, PID, ADMIN, expected, _hours(6 + expected), version=version
    )


async def _specs(db: FakeDb) -> dict[str, RoomInterventionSpec]:
    with patch.object(spec_store, "get_async_firestore_client", return_value=db):
        return await SpecStore().load_all(PID)


async def _with_the_kitchen(db: FakeDb) -> BuiltDraft:
    """The client then asks for a kitchen top: the bathroom is computed again from its spec."""
    built, _ = build_draft_keeping(
        PID, UID, [_unit("cucina1", "Cucina", _line("CUC-TOP-002", "3", origin="extra"))], ROOMS,
        to_quote=True, current=await read_current_quote(db, PID), archived_room_ids=set(), keep_archived=True,
        rest_of_home_quoted=False, stored_specs=await _specs(db),
    )
    return built


def _bathroom(items: list[QuoteItem]) -> dict[str, float]:
    return {i.sku: i.qty for i in items if i.room_id == "bagno1"}


# ── The proposal applied ──────────────────────────────────────────────────────

@pytest.mark.parametrize("spec", [WITH_POINTS, FLOOR_ONLY, AT_8_MQ], ids=["added", "taken-out", "new-measure"])
async def test_an_applied_proposal_stays_when_another_room_is_asked(spec: RoomInterventionSpec) -> None:
    db = _home()
    await _apply(db, spec)
    built = await _with_the_kitchen(db)

    assert _bathroom(built.quote.items) == _bathroom(_draft(spec).quote.items)


async def test_the_added_points_keep_their_amount() -> None:
    db = _home()
    await _apply(db, WITH_POINTS)

    assert (await _with_the_kitchen(db)).quote.financials.subtotal == Decimal("6250.10")


async def test_an_applied_proposal_stays_when_the_client_confirms_the_card() -> None:
    db = _home()
    await _apply(db, WITH_POINTS)
    current, specs = await read_current_quote(db, PID), await _specs(db)
    assert current is not None
    current = replace(current, version=1)  # the one the card's fakes hold
    same = await _confirmed_home("bagno1", _measure("mq", 6), current, specs)
    larger = await _confirmed_home("bagno1", _measure("mq", 8), current, specs)

    assert same.financials.subtotal == Decimal("5410.10")
    # The client's new measure wins: the lines follow it, the points stay.
    assert _bathroom(larger.items)["DEM-002"] == 8 and _bathroom(larger.items)[POINTS] == 2


async def test_the_applied_spec_leaves_the_rest_of_the_room_alone() -> None:
    db = _home()
    await _apply(db, WITH_POINTS)

    assert (await _specs(db))["bagno1"] == WITH_POINTS
    assert db.get_data(*ROOM_DATA)["photo_estimate"] == {"mq": 6}
    assert db.get_data(*ROOM)["label"] == "Bagno"


async def test_a_limit_stored_meanwhile_is_kept() -> None:
    """While the team has the quote, only the client's limits reach the stored spec."""
    db = _home(FIRST.model_copy(update={"client_requests": [DRAINS]}))
    await _apply(db, WITH_POINTS)

    stored = (await _specs(db))["bagno1"]
    assert stored.client_requests == [DRAINS] and stored.extra_items == WITH_POINTS.extra_items


async def test_a_newer_stored_spec_is_kept() -> None:
    newer = _bath(5, measures=[StoredMeasure(name="mq", value=7, source="confirmed")])
    db = _home(newer)
    await _apply(db, WITH_POINTS)

    assert (await _specs(db))["bagno1"] == newer


async def test_a_stored_spec_that_does_not_read_is_never_overwritten() -> None:
    db = _home()
    unreadable = {"doc_type": "room", "intervention_spec": {"from_a_newer_backend": True}}
    db.put(*ROOM_DATA, unreadable)
    await _apply(db, WITH_POINTS)

    assert db.get_data(*ROOM_DATA) == unreadable


async def test_a_room_cleared_after_the_analysis_stays_cleared() -> None:
    db = _home(cleared_at=_hours(5))
    await _apply(db, WITH_POINTS)

    assert db.get_data(*ROOM)["cleared_at"] == _hours(5) and await _specs(db) == {}


async def test_a_room_asked_again_after_a_clear_is_active_again() -> None:
    db = _home(cleared_at=_hours(3))
    await _apply(db, WITH_POINTS)

    assert await _specs(db) == {"bagno1": WITH_POINTS}


async def test_a_deleted_room_is_not_written_back() -> None:
    db = _home()
    del db.docs[ROOM], db.docs[ROOM_DATA]
    await _apply(db, WITH_POINTS)

    assert db.get_data(*ROOM) is None and db.get_data(*ROOM_DATA) is None


async def test_an_outdated_proposal_writes_no_spec() -> None:
    db = _home()
    with pytest.raises(ProposalOutdatedError):
        await _apply(db, WITH_POINTS, based_on=7)

    assert await _specs(db) == {"bagno1": FIRST}


# ── The team goes back on it ──────────────────────────────────────────────────

@pytest.mark.parametrize("spec", [WITH_POINTS, FLOOR_ONLY, AT_8_MQ], ids=["added", "taken-out", "new-measure"])
async def test_a_revision_restored_after_a_proposal_stays_too(spec: RoomInterventionSpec) -> None:
    db = _home()
    await _apply(db, spec)
    await _restore(db, 1, expected=2)
    built = await _with_the_kitchen(db)

    assert _bathroom(built.quote.items) == _bathroom(_draft(FIRST).quote.items)
    assert built.quote.financials.subtotal == Decimal("6110.10")


async def test_the_proposal_restored_after_going_back_stays() -> None:
    db = _home()
    await _apply(db, WITH_POINTS)
    await _restore(db, 1, expected=2)
    await _restore(db, 2, expected=3)

    assert _bathroom((await _with_the_kitchen(db)).quote.items)[POINTS] == 2


async def test_going_back_keeps_what_the_client_said() -> None:
    confirmed = StoredMeasure(name="mq", value=6, source="confirmed")
    db = _home()
    await _apply(db, WITH_POINTS.model_copy(update={"client_requests": [DRAINS], "measures": [confirmed]}))
    await _restore(db, 1, expected=2)

    stored = (await _specs(db))["bagno1"]
    assert stored.extra_items == [] and stored.client_requests == [DRAINS] and stored.measures == [confirmed]


def _window(source: str, count: int = 1) -> StoredWindow:
    return StoredWindow.model_validate({"kind": "finestra", "count": count, "size_source": "reserve", "count_source": source})


async def test_restoring_a_version_keeps_the_confirmed_windows() -> None:
    """The earlier spec had other rows: the ones the client saved on the card stay, all of them."""
    card = [_window("confirmed", 3), _window("reserve")]
    db = _home()
    await _apply(db, WITH_POINTS.model_copy(update={"windows": card}))
    await _restore(db, 1, expected=2)

    assert (await _specs(db))["bagno1"].windows == card


async def test_restoring_a_version_keeps_the_confirmed_choice() -> None:
    """The earlier spec demolished the floor: the client chose on the card to lay over it since."""
    def floor(at: int, condition: str, **fields: Any) -> RoomInterventionSpec:
        package = StoredPackage(assembly_id="ASM-PAVIMENTO", conditions=[condition])
        return _bath(at, packages=[package], **fields)

    before = floor(0, "if_demolizione")
    over = StoredPackageChoice(assembly_id="ASM-PAVIMENTO", choice="posa_pavimento", option="sopra")
    db = _home(before)
    _put_draft(db, 1, before)
    await _apply(db, floor(4, "if_sopra_esistente", package_choices=[over]))
    await _restore(db, 1, expected=2)

    stored = (await _specs(db))["bagno1"]
    assert stored.package_choices == [over] and stored.packages[0].conditions == ["if_sopra_esistente"]
    assert "DEM-002" not in _bathroom((await _with_the_kitchen(db)).quote.items)


async def test_restoring_a_version_drops_the_check_on_its_old_windows() -> None:
    """That revision's chat said otherwise than the rows it had: the card's rows are others now."""
    old = FIRST.model_copy(update={"admin_checks": [
        StoredAdminCheck(message="la chat dice altro", measure="n_finestre"), StoredAdminCheck(message="altra nota"),
    ]})
    db = _home()
    db.put(*QUOTE, "revisions", "1", {
        **db.get_data(*QUOTE, "revisions", "1"), "specs": [{"room_id": "bagno1", "spec": old.model_dump()}],
    })
    await _apply(db, WITH_POINTS.model_copy(update={"windows": [_window("confirmed", 3)]}))
    await _restore(db, 1, expected=2)

    assert [c.message for c in (await _specs(db))["bagno1"].admin_checks] == ["altra nota"]


async def test_a_room_without_works_drops_unconfirmed_windows() -> None:
    db = _home(stored=None)
    db.put(*QUOTE, "revisions", "1", {
        **db.get_data(*QUOTE, "revisions", "1"), "specs": [{"room_id": "cucina1", "spec": FIRST.model_dump()}],
    })
    await _apply(db, WITH_POINTS.model_copy(update={"windows": [_window("declared")]}))
    await _restore(db, 1, expected=2)

    assert (await _specs(db))["bagno1"].windows == []


async def test_going_back_takes_the_works_out_of_a_room_the_proposal_added() -> None:
    """Else the client's card would quote again a room the team took out with the proposal. What
    the client confirmed or ruled out there is kept: they may ask for the room again."""
    confirmed = StoredMeasure(name="mq", value=6, source="confirmed")
    asked = ClientRequest(intent="do", element="sanitari", words="cambiamo i sanitari")
    db = _home(stored=None)
    db.put(*QUOTE, "revisions", "1", {
        **db.get_data(*QUOTE, "revisions", "1"), "specs": [{"room_id": "cucina1", "spec": FIRST.model_dump()}],
    })
    proposed = WITH_POINTS.model_copy(update={"measures": [confirmed], "client_requests": [DRAINS, asked]})
    await _apply(db, proposed)
    await _restore(db, 1, expected=2)

    stored = (await _specs(db))["bagno1"]
    assert not (stored.packages or stored.extra_items or stored.unmapped_work_requests)
    assert stored.measures == [confirmed] and stored.client_requests == [DRAINS]

    await _restore(db, 2, expected=3)
    assert (await _specs(db))["bagno1"].packages == WITH_POINTS.packages


async def _dem_002(db: FakeDb) -> float:
    return _bathroom((await _with_the_kitchen(db)).quote.items)["DEM-002"]


async def test_a_restored_revision_restored_again_stays() -> None:
    """1: 6 m2. 2: a proposal at 8. 3: back to 1. 4: an edit. 5: back to 3, that is 6 m2."""
    db = _home()
    await _apply(db, AT_8_MQ)
    await _restore(db, 1, expected=2)
    items = [QuoteItem.model_validate(i) for i in db.get_data(*QUOTE)["items"]]
    await svc.edit_tx(FakeTransaction(db), db, PID, ADMIN, 3, _hours(10), items=items)
    await _restore(db, 3, expected=4)

    assert await _dem_002(db) == 6


async def test_going_back_too_far_then_to_a_later_draft() -> None:
    """1: 6 m2. 2: the client's draft at 8. 3: a proposal. 4: back to 1. 5: back to 2, that is 8 m2."""
    second = _bath(1, measures=[StoredMeasure(name="mq", value=8, source="declared")])
    db = _home(second)
    _put_draft(db, 2, second)
    await _apply(db, WITH_POINTS, based_on=2)
    await _restore(db, 1, expected=3)
    assert await _dem_002(db) == 6
    await _restore(db, 2, expected=4)

    assert await _dem_002(db) == 8


async def test_going_back_keeps_a_limit_that_lifted_an_old_request() -> None:
    old = FIRST.model_copy(update={"client_requests": [
        ClientRequest(intent="do", element="pavimento", words="rifacciamo il pavimento")]})
    keep = ClientRequest(intent="keep", element="pavimento", words="il pavimento resta")
    db = _home(old)
    _put_draft(db, 1, old)
    await _apply(db, WITH_POINTS.model_copy(update={"client_requests": [keep]}))
    await _restore(db, 1, expected=2)

    assert keep in (await _specs(db))["bagno1"].client_requests


async def test_going_back_does_not_bring_back_a_limit_the_client_lifted() -> None:
    """The register only grows, but for what the client takes back: the newest limits are the ones."""
    old = FIRST.model_copy(update={"client_requests": [DRAINS]})
    move = ClientRequest(intent="do", element="scarichi", words="spostate lo scarico della doccia")
    db = _home(old)
    _put_draft(db, 1, old)
    await _apply(db, WITH_POINTS.model_copy(update={"client_requests": [move]}))
    assert (await _specs(db))["bagno1"].client_requests == [move]
    await _restore(db, 1, expected=2)

    assert DRAINS not in (await _specs(db))["bagno1"].client_requests


@pytest.mark.parametrize("quoted_before", [False, True], ids=["added-by-the-client", "changed-by-the-client"])
async def test_going_back_leaves_a_room_the_proposal_did_not_change(quoted_before: bool) -> None:
    """1: the bathroom. 2: the client's own draft of the kitchen. 3: a proposal on the bathroom, with
    the kitchen as it was. 4: back to 1: the kitchen is the client's."""
    def kitchen(at: int, qty: float) -> RoomInterventionSpec:
        return _bath(at, packages=[], measures=[], extra_items=[StoredExtraItem(sku="CUC-TOP-002", qty=qty)])

    def with_kitchen(version: int, spec: RoomInterventionSpec) -> None:
        revision = db.get_data(*QUOTE, "revisions", str(version))
        specs = [*revision["specs"], {"room_id": "cucina1", "spec": spec.model_dump()}]
        db.put(*QUOTE, "revisions", str(version), {**revision, "specs": specs})

    db, theirs = _home(), kitchen(2, 3)
    _put_draft(db, 2, FIRST)
    if quoted_before:
        with_kitchen(1, kitchen(0, 1))
    with_kitchen(2, theirs)
    db.put("projects", PID, "rooms", "cucina1", {"label": "Cucina", "room_type": "cucina"})
    db.put("projects", PID, "private_data", "room_cucina1", {"doc_type": "room", "intervention_spec": theirs.model_dump()})
    # A limit said meanwhile reaches the kitchen's stored spec: still the same analysis.
    await _apply(db, WITH_POINTS, based_on=2, kitchen=theirs.model_copy(update={"client_requests": [DRAINS]}))
    await _restore(db, 1, expected=3)

    specs = await _specs(db)
    assert specs["cucina1"] == theirs and specs["bagno1"].extra_items == []


@pytest.mark.parametrize("broken", [
    [{"room_id": "bagno1"}], [{"spec": {}}], ["bagno1"], [{"room_id": "bagno1", "spec": {"measures": 3}}],
], ids=["no-spec", "no-room", "not-an-object", "measures-not-a-list"])
async def test_a_revision_whose_specs_do_not_read_is_restored_all_the_same(broken: list[Any]) -> None:
    db = _home()
    db.put(*QUOTE, "revisions", "1", {**db.get_data(*QUOTE, "revisions", "1"), "specs": broken})
    await _apply(db, WITH_POINTS)
    await _restore(db, 1, expected=2)

    assert db.get_data(*QUOTE)["version"] == 3 and (await _specs(db))["bagno1"] == WITH_POINTS


async def test_going_back_makes_no_new_value_to_confirm() -> None:
    """The client confirmed 8 m2 after the first draft: its 6 are no new word from them."""
    confirmed = StoredMeasure(name="mq", value=8, source="confirmed")
    db = _home()
    await _apply(db, WITH_POINTS.model_copy(update={"measures": [confirmed]}))
    await _restore(db, 1, expected=2)

    stored = (await _specs(db))["bagno1"]
    assert stored.measures == [confirmed] and stored.admin_checks == []


async def test_an_old_photo_measure_loses_its_scrap_when_it_comes_back() -> None:
    """Before P0.3 a photo measure had +5%: read like every stored spec, it is net."""
    db = _home()
    revision = db.get_data(*QUOTE, "revisions", "1")
    spec = FIRST.model_dump() | {"measures": [{"name": "mq", "value": 10.5, "source": "photo"}]}
    del spec["photo_net"]
    db.put(*QUOTE, "revisions", "1", {**revision, "specs": [{"room_id": "bagno1", "spec": spec}]})
    await _apply(db, WITH_POINTS)
    await _restore(db, 1, expected=2)

    assert [m.value for m in (await _specs(db))["bagno1"].measures] == [10]


@pytest.mark.parametrize("known", [True, False], ids=["another-analysis", "no-specs-in-the-revision"])
async def test_a_spec_not_of_the_proposal_is_left_alone(known: bool) -> None:
    """The client analysed the room again since, or nobody knows what was there before."""
    db = _home()
    await _apply(db, WITH_POINTS)
    later = _bath(9) if known else WITH_POINTS
    db.put(*ROOM_DATA, {"doc_type": "room", "intervention_spec": later.model_dump()})
    if not known:
        db.put(*QUOTE, "revisions", "1", {**db.get_data(*QUOTE, "revisions", "1"), "specs": []})
    await _restore(db, 1, expected=2)

    assert (await _specs(db))["bagno1"] == later


async def test_restoring_without_a_proposal_writes_no_spec() -> None:
    db = _home()
    _put_draft(db, 2, _bath(1, measures=[StoredMeasure(name="mq", value=8, source="declared")]))
    before = db.get_data(*ROOM_DATA)
    await _restore(db, 1, expected=2)

    assert db.get_data(*ROOM_DATA) == before
