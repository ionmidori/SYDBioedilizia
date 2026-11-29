"""The team restores an earlier revision of the quote (29 Nov 2026: a proposal
applied over a quote without sections wiped the bathroom).

`restore_revision_tx` writes the lines and sections of an older revision as a new
revision, like an edit (If-Match, review lock, state machine); the quote's VAT
rate and admin notes stay as they are."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from src.core.exceptions import (
    QuoteLockedError,
    QuoteVersionConflictError,
    ResourceNotFound,
    RevisionNotRestorableError,
)
from src.schemas.admin_quote import QuoteProposal
from src.schemas.quote import QuoteFinancials, QuoteItem, QuoteRoom
from src.services import admin_quotes as svc
from src.services.admin_quotes import RESTORED_REASON
from src.services.quote_drafts import build_revision
from src.services.quote_proposal import proposal_payload
from tests.unit.firestore_fakes import FakeDb, FakeTransaction

PID = "p1"
QUOTE = ("projects", PID, "private_data", "quote")
REVISIONS = (*QUOTE, "revisions")
PROPOSAL = ("projects", PID, "private_data", "quote_proposal")
NOW = datetime(2026, 11, 29, 20, 0, tzinfo=UTC)
ADMIN = "admin-a"


def _line(sku: str, room_id: str | None = None, price: float = 10.0, override: bool = False) -> QuoteItem:
    return QuoteItem(sku=sku, description=f"Voce {sku}", unit="cad", qty=2, unit_price=price,
                     total=Decimal(str(price * 2)), room_id=room_id, manual_override=override)


BATHROOM = [_line(f"BAG-{n:03}") for n in range(12)]
KITCHEN = [_line("CUC-001", "cucina1", 100.0), _line("GEN-001", "generale", 5.0)]
KITCHEN_ROOMS = [QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina"),
                 QuoteRoom(room_id="generale", room_label="Generale", room_type="altro")]


def _seed(db: FakeDb, **overrides) -> None:
    """Version 3: the kitchen proposal applied over the bathroom (revisions 1-2)."""
    doc = {
        "doc_type": "quote", "project_id": PID, "user_id": "uid-1", "status": "in_review",
        "quote_number": "PRV-2026-0003", "version": 3, "admin_notes": "Sopralluogo fatto",
        "items": [i.model_dump(mode="json") for i in KITCHEN],
        "rooms": [r.model_dump(mode="json") for r in KITCHEN_ROOMS],
        "financials": {"subtotal": 210.0, "vat_rate": 0.10, "vat_amount": 21.0, "grand_total": 231.0},
        "review": {"locked_by": ADMIN, "locked_at": NOW},
    }
    doc.update(overrides)
    db.put(*QUOTE, doc)
    for version, items, rooms in ((1, BATHROOM[:6], []), (2, BATHROOM, []), (3, KITCHEN, KITCHEN_ROOMS)):
        db.put(*REVISIONS, str(version), build_revision(
            version, items, QuoteFinancials(vat_rate=0.22), "Nota vecchia", "ai", None,
            NOW - timedelta(days=3 - version), rooms=rooms,
        ))


async def _restore(db: FakeDb, version: int, expected: int = 3, admin: str = ADMIN):
    return await svc.restore_revision_tx(FakeTransaction(db), db, PID, admin, expected, NOW, version=version)


async def test_restore_writes_the_old_lines_as_a_new_revision():
    db = FakeDb()
    _seed(db)

    result = await _restore(db, 2)

    assert result.version == 4
    doc = db.get_data(*QUOTE)
    assert [i["sku"] for i in doc["items"]] == [i.sku for i in BATHROOM]
    assert doc["version"] == 4 and doc["review"]["locked_by"] == ADMIN
    revision = db.get_data(*REVISIONS, "4")
    assert revision["reason"] == RESTORED_REASON.format(version=2) == "Ripristinata la revisione 2"
    assert revision["actor_kind"] == "admin" and revision["actor_uid"] == ADMIN
    assert sum(1 for c in revision["diff"] if c["change"] == "added") == 12
    assert [i["sku"] for i in revision["items"]] == [i.sku for i in BATHROOM]


async def test_restore_unsectioned_revision_clears_rooms():
    db = FakeDb()
    _seed(db)

    await _restore(db, 2)

    doc = db.get_data(*QUOTE)
    assert doc["rooms"] == []
    assert all(i.get("room_id") is None for i in doc["items"])
    assert doc["financials"]["subtotal"] == pytest.approx(240.0)  # 12 lines x 2 x 10


async def test_restore_a_sectioned_revision_brings_its_sections_back():
    db = FakeDb()
    _seed(db, version=4)
    db.put(*REVISIONS, "4", build_revision(4, BATHROOM, QuoteFinancials(), None, "admin", ADMIN, NOW))

    await _restore(db, 3, expected=4)

    doc = db.get_data(*QUOTE)
    assert {r["room_id"]: r["room_subtotal"] for r in doc["rooms"]} == {"cucina1": 200.0, "generale": 10.0}


async def test_restore_keeps_current_vat_rate_and_notes():
    db = FakeDb()
    _seed(db)

    await _restore(db, 2)

    doc = db.get_data(*QUOTE)
    assert doc["financials"]["vat_rate"] == 0.10
    assert doc["financials"]["grand_total"] == pytest.approx(264.0)
    assert doc["admin_notes"] == "Sopralluogo fatto"
    assert db.get_data(*REVISIONS, "4")["admin_notes"] == "Sopralluogo fatto"


async def test_restore_keeps_the_admin_edits_of_the_revision():
    db = FakeDb()
    _seed(db)
    db.put(*REVISIONS, "2", build_revision(2, [_line("X", price=99.0, override=True)], QuoteFinancials(),
                                           None, "admin", ADMIN, NOW))

    await _restore(db, 2)

    [item] = db.get_data(*QUOTE)["items"]
    assert (item["unit_price"], item["manual_override"], item["total"]) == (99.0, True, 198.0)


@pytest.mark.parametrize("version", [3, 4])
async def test_restore_current_or_future_version_is_409(version):
    db = FakeDb()
    _seed(db)
    before = dict(db.get_data(*QUOTE))

    with pytest.raises(RevisionNotRestorableError) as exc:
        await _restore(db, version)

    assert exc.value.status_code == 409 and exc.value.error_code == "REVISION_NOT_RESTORABLE"
    assert db.get_data(*QUOTE) == before


async def test_restore_missing_revision_is_404():
    db = FakeDb()
    _seed(db)
    del db.docs[(*REVISIONS, "1")]

    with pytest.raises(ResourceNotFound) as exc:
        await _restore(db, 1)

    assert exc.value.status_code == 404 and exc.value.error_code == "REVISION_NOT_FOUND"
    assert db.get_data(*QUOTE)["version"] == 3


async def test_restore_checks_version_and_lock():
    db = FakeDb()
    _seed(db)
    with pytest.raises(QuoteVersionConflictError):
        await _restore(db, 2, expected=2)
    with pytest.raises(QuoteLockedError):
        await _restore(db, 2, admin="admin-b")
    assert db.get_data(*QUOTE)["version"] == 3


async def test_apply_proposal_keeps_the_team_edits_of_carried_lines():
    """A line carried from the current quote keeps the team's edit flag (quote_carry_over)."""
    db = FakeDb()
    _seed(db)
    proposal = QuoteProposal(
        based_on_version=3, created_at=NOW - timedelta(hours=1), summary="Cucina",
        items=[_line("OLD", "richiesta_precedente", 99.0, override=True), _line("NEW", "cucina1")],
        rooms=[QuoteRoom(room_id="richiesta_precedente", room_label="Richiesta precedente", room_type="altro"),
               QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina")],
        financials=QuoteFinancials(),
    )
    db.put(*PROPOSAL, proposal_payload(proposal))

    await svc.apply_proposal_tx(FakeTransaction(db), db, PID, ADMIN, 3, NOW, proposal_created_at=proposal.created_at)

    flags = {i["sku"]: i["manual_override"] for i in db.get_data(*QUOTE)["items"]}
    assert flags == {"OLD": True, "NEW": False}


async def test_restore_keeps_only_the_notes_of_the_restored_sections():
    """A check on "Richiesta precedente" or work quoted by hand in the kitchen means nothing
    once the bathroom without sections is back; the project-wide ones stay."""
    db = FakeDb()
    _seed(db, request={
        "summary": "Cucina",
        "ai_warnings": [
            {"kind": "admin_check", "message": "doppioni?", "room_id": "richiesta_precedente"},
            {"kind": "admin_check", "message": "misure non assegnate"},
        ],
        "manual_work": [
            {"work": "Cappa", "room_id": "cucina1", "origin": "client_request"},
            {"work": "Sgombero", "origin": "client_request"},
        ],
    })

    await _restore(db, 2)

    request = db.get_data(*QUOTE)["request"]
    assert [w["message"] for w in request["ai_warnings"]] == ["misure non assegnate"]
    assert [m["work"] for m in request["manual_work"]] == ["Sgombero"]
    assert request["summary"] == "Cucina"
