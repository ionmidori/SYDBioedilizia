"""A change asked in the chat while the admin has the quote reaches the admin only
when the client presses the card's button (decision of 2 Dec 2026): the tool stages
the proposal, the button sends it."""
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from google.api_core.exceptions import ServiceUnavailable
from src.core.config import settings
from src.core.exceptions import ProposalNotPendingError, QuoteNoLongerWithAdminError
from src.services import quote_followup
from src.services.email import outbox
from tests.unit.firestore_fakes import FakeDb, FakeTransaction
from tests.unit.test_quote_proposal import PID, PROPOSAL_PATH, QUOTE_PATH, _draft, _outbox, _seed

PENDING_PATH = ("projects", PID, "private_data", "quote_proposal_pending")
NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


async def _no_dispatch(*_args, **_kwargs) -> None:
    return None


@pytest.fixture(autouse=True)
def _fake_transactions(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAIL", "admin@example.it")

    async def transact(db, body):
        return await body(FakeTransaction(db))

    monkeypatch.setattr(quote_followup, "_transact", transact)
    monkeypatch.setattr(outbox, "dispatch_soon", _no_dispatch)


async def test_staging_writes_only_the_pending_doc():
    db = FakeDb()
    _seed(db)

    staged = await quote_followup.stage_proposal(db, PID, proposal=_draft(), now=NOW)

    assert staged is not None and staged.quote_number == "PRV-2026-0007"
    pending = db.get_data(*PENDING_PATH)
    assert pending is not None and pending["summary"] == "Salone: pittura pareti"
    assert db.get_data(*PROPOSAL_PATH) is None  # the admin sees nothing yet
    assert "client_followup" not in (db.get_data(*QUOTE_PATH) or {})
    assert _outbox(db) == []  # no email


async def test_staging_twice_replaces_the_pending_proposal():
    db = FakeDb()
    _seed(db)
    await quote_followup.stage_proposal(db, PID, proposal=_draft("Prima"), now=NOW)
    await quote_followup.stage_proposal(db, PID, proposal=_draft("Seconda"), now=NOW + timedelta(minutes=1))

    assert db.get_data(*PENDING_PATH)["summary"] == "Seconda"


async def test_staging_outside_relay_stages_nothing():
    db = FakeDb()
    _seed(db, status="draft")

    assert await quote_followup.stage_proposal(db, PID, proposal=_draft(), now=NOW) is None
    assert db.get_data(*PENDING_PATH) is None


async def test_sending_moves_it_and_emails_once():
    db = FakeDb()
    _seed(db)
    await quote_followup.stage_proposal(db, PID, proposal=_draft(), now=NOW)
    later = NOW + timedelta(minutes=5)

    result = await quote_followup.send_pending_proposal(db, PID, now=later)

    assert result.notified is True and result.status == "in_review"
    proposal = db.get_data(*PROPOSAL_PATH)
    assert proposal is not None and proposal["summary"] == "Salone: pittura pareti"
    assert proposal["created_at"] == later  # the admin's "Applica" checks this one
    assert db.get_data(*PENDING_PATH) is None
    assert db.get_data(*QUOTE_PATH)["client_followup"]["count"] == 1
    assert len(_outbox(db)) == 1

    # A second change on the same version: staged and sent again, no second email.
    await quote_followup.stage_proposal(db, PID, proposal=_draft("Altro"), now=later)
    again = await quote_followup.send_pending_proposal(db, PID, now=later + timedelta(minutes=1))
    assert again.notified is False and len(_outbox(db)) == 1


async def test_sending_without_a_pending_proposal_is_refused():
    db = FakeDb()
    _seed(db)

    with pytest.raises(ProposalNotPendingError):
        await quote_followup.send_pending_proposal(db, PID, now=NOW)
    assert _outbox(db) == []


async def test_sending_after_the_status_left_relay_drops_it():
    """The admin sent or rejected the quote meanwhile: nothing is relayed, the staged change goes."""
    db = FakeDb()
    _seed(db)
    await quote_followup.stage_proposal(db, PID, proposal=_draft(), now=NOW)
    db.docs[QUOTE_PATH]["status"] = "rejected"

    with pytest.raises(QuoteNoLongerWithAdminError):
        await quote_followup.send_pending_proposal(db, PID, now=NOW)
    assert db.get_data(*PENDING_PATH) is None
    assert db.get_data(*PROPOSAL_PATH) is None and _outbox(db) == []


async def test_a_staged_change_is_pending_until_sent():
    db = FakeDb()
    _seed(db)
    assert await quote_followup.has_pending_proposal(db, PID, version=4) is False

    await quote_followup.stage_proposal(db, PID, proposal=_draft(), now=NOW)
    assert await quote_followup.has_pending_proposal(db, PID, version=4) is True

    await quote_followup.send_pending_proposal(db, PID, now=NOW)
    assert await quote_followup.has_pending_proposal(db, PID, version=4) is False


async def test_a_change_staged_on_an_older_version_is_not_offered_nor_sent():
    # Final review of PR A: staged, never sent; the admin sent the quote, a new revision went back
    # to the admin (version 5, "relay" again). The old change must not come back on the card.
    db = FakeDb()
    _seed(db, version=4)
    await quote_followup.stage_proposal(db, PID, proposal=_draft(), now=NOW)
    assert await quote_followup.has_pending_proposal(db, PID, version=4) is True
    _seed(db, version=5)

    assert await quote_followup.has_pending_proposal(db, PID, version=5) is False
    with pytest.raises(QuoteNoLongerWithAdminError):
        await quote_followup.send_pending_proposal(db, PID, now=NOW)
    assert db.get_data(*PENDING_PATH) is None
    assert db.get_data(*PROPOSAL_PATH) is None
    assert _outbox(db) == []


async def test_a_pending_change_that_no_longer_reads_is_dropped_not_a_500():
    # A deploy changed the proposal's shape between staging and the click.
    db = FakeDb()
    _seed(db)
    await quote_followup.stage_proposal(db, PID, proposal=_draft(), now=NOW)
    db.put(*PENDING_PATH, {**db.get_data(*PENDING_PATH), "field_of_an_older_release": 1})

    with pytest.raises(QuoteNoLongerWithAdminError):
        await quote_followup.send_pending_proposal(db, PID, now=NOW)
    assert db.get_data(*PENDING_PATH) is None
    assert _outbox(db) == []


async def test_the_rooms_of_a_change_waiting_or_sent_are_known():
    """The quote does not price them yet, but the client's request for them is already done."""
    db = FakeDb()
    _seed(db)
    assert await quote_followup.proposed_room_ids(db, PID, version=4) == frozenset()

    await quote_followup.stage_proposal(db, PID, proposal=_draft(), now=NOW)
    assert await quote_followup.proposed_room_ids(db, PID, version=4) == {"salone1"}
    assert await quote_followup.proposed_room_ids(db, PID, version=5) == frozenset()  # an earlier round

    await quote_followup.send_pending_proposal(db, PID, now=NOW)
    assert await quote_followup.proposed_room_ids(db, PID, version=4) == {"salone1"}
    assert await quote_followup.proposed_room_ids(db, PID, version=5) == frozenset()


async def test_an_unreadable_sent_change_is_an_error_not_no_change(monkeypatch):
    """Read as "nothing sent", the same request would be analysed and offered again."""
    db = FakeDb()
    _seed(db)
    sent = AsyncMock()
    sent.get.side_effect = ServiceUnavailable("firestore down")
    monkeypatch.setattr(quote_followup, "proposal_ref", lambda *_: sent)

    with pytest.raises(ServiceUnavailable):
        await quote_followup.proposed_room_ids(db, PID, version=4)
