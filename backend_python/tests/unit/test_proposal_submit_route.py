"""POST /api/quote/{project_id}/proposal/submit: the card's button sends the change
waiting for the client's confirmation (decision of 2 Dec 2026)."""
import pytest
from src.services import quote_followup
from src.services.email import outbox
from tests.unit.firestore_fakes import FakeTransaction
from tests.unit.test_quote_proposal import _draft
from tests.unit.test_quote_submission import KEY, OWNER, PID, QUOTE, _client, _seed, db, dispatch  # noqa: F401

PENDING = ("projects", PID, "private_data", "quote_proposal_pending")
PROPOSAL = ("projects", PID, "private_data", "quote_proposal")
URL = f"/api/quote/{PID}/proposal/submit"


@pytest.fixture(autouse=True)
def _followup_transactions(monkeypatch, db):  # noqa: F811
    async def transact(_db, body):
        return await body(FakeTransaction(db))

    monkeypatch.setattr(quote_followup, "_transact", transact)


async def _stage(db) -> None:  # noqa: F811
    await quote_followup.stage_proposal(db, PID, proposal=_draft())


def _outbox(db) -> list[dict]:  # noqa: F811
    return [doc for path, doc in db.docs.items() if path[0] == outbox.OUTBOX]


async def test_the_button_sends_the_waiting_change(db, dispatch):  # noqa: F811
    _seed(db, status="in_review")
    await _stage(db)

    resp = _client().post(URL, headers={"Idempotency-Key": KEY})

    assert resp.status_code == 200
    assert resp.json() == {"project_id": PID, "status": "in_review", "quote_number": "PRV-2026-0042",
                           "duplicate": False}
    assert db.get_data(*PROPOSAL) is not None and db.get_data(*PENDING) is None
    assert len(_outbox(db)) == 1


async def test_nothing_waiting_is_404(db, dispatch):  # noqa: F811
    _seed(db, status="in_review")
    resp = _client().post(URL, headers={"Idempotency-Key": KEY})
    assert resp.status_code == 404 and resp.json()["error_code"] == "PROPOSAL_NOT_PENDING"


async def test_a_quote_no_longer_with_the_admin_is_409_and_drops_the_change(db, dispatch):  # noqa: F811
    _seed(db, status="in_review")
    await _stage(db)
    db.docs[QUOTE]["status"] = "rejected"

    resp = _client().post(URL, headers={"Idempotency-Key": KEY})

    assert resp.status_code == 409 and resp.json()["error_code"] == "QUOTE_NO_LONGER_PENDING"
    assert db.get_data(*PENDING) is None and _outbox(db) == []


@pytest.mark.parametrize(("uid", "anonymous", "code"), [("someone-else", False, 403), (OWNER, True, 403)])
async def test_only_the_owner_with_an_account_sends(db, dispatch, uid, anonymous, code):  # noqa: F811
    _seed(db, status="in_review")
    await _stage(db)

    resp = _client(uid=uid, anonymous=anonymous).post(URL, headers={"Idempotency-Key": KEY})

    assert resp.status_code == code
    assert db.get_data(*PENDING) is not None and _outbox(db) == []


def test_the_route_needs_an_idempotency_key(db, dispatch):  # noqa: F811
    _seed(db, status="in_review")
    resp = _client().post(URL)
    assert resp.status_code == 428
