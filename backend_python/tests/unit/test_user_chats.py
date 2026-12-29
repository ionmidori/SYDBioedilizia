"""One chat = one quote: a new chat freezes the current one, opening it again brings it
back, the list shows them all (src/services/user_chat/chats.py)."""
from datetime import UTC, datetime, timedelta

import pytest
from src.core.exceptions import ChatFrozen, ChatNotOpenable, ResourceNotFound, UserChatMismatch
from src.db import transactions
from src.services.audit import AuditAction
from src.services.user_chat import chats, service
from src.services.user_chat.chats import list_chats, open_chat, start_new_chat
from src.services.user_chat.service import read_user_chat, resolve_user_chat
from tests.unit.firestore_fakes import FakeDb, FakeTransaction

USER = "user-uid-1"
OTHER = "user-uid-2"
NOW = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
HOUSE = {
    "id": "a", "footage_sqm": 80, "property_type": "apartment", "budget_cap": 20000,
    "address": {"street": "Via Roma 1", "city": "Roma", "zip": "00100"},
    "technical_notes": None, "renovation_constraints": [],
}


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()

    async def transact(_db, body):
        return await body(FakeTransaction(fake))

    monkeypatch.setattr(transactions, "run_transaction", transact)
    return fake


@pytest.fixture(autouse=True)
def audits(monkeypatch):
    events: list[tuple] = []
    for module in (service, chats):
        monkeypatch.setattr(module, "emit_audit_event", lambda *args, **kwargs: events.append((args, kwargs)))
    return events


def _chat(db: FakeDb, chat_id: str, *, owner: str = USER, messages: int = 1, age_days: int = 1, **extra) -> None:
    at = NOW - timedelta(days=age_days)
    db.put("sessions", chat_id, {
        "userId": owner, "title": "Nuovo Progetto", "updatedAt": at, "messageCount": messages, **extra,
    })
    project = {"id": chat_id, "userId": owner}
    if "frozen_at" in extra:
        project["frozen_at"] = extra["frozen_at"]
    db.put("projects", chat_id, project)
    for n in range(messages):
        db.put("sessions", chat_id, "messages", f"m{n}", {
            "role": "user", "content": f"Messaggio {n} di {chat_id}", "timestamp": at + timedelta(minutes=n),
        })


def _point(db: FakeDb, chat_id: str) -> None:
    db.put("users", USER, {"phone": "+39 333", "chat_id": chat_id})


def _pointer(db: FakeDb) -> str:
    return db.get_data("users", USER)["chat_id"]


def _frozen(db: FakeDb, chat_id: str) -> bool:
    marks = {(db.get_data(c, chat_id) or {}).get("frozen_at") is not None for c in ("sessions", "projects")}
    assert len(marks) == 1, "sessions/ and projects/ disagree"
    return marks.pop()


def _quote(db: FakeDb, chat_id: str, status: str = "draft", **extra) -> None:
    db.put("projects", chat_id, "private_data", "quote", {"status": status, "quote_number": f"PRV-{chat_id}", **extra})


def _sessions(db: FakeDb) -> set[str]:
    return {path[1] for path in db.docs if len(path) == 2 and path[0] == "sessions"}


class TestStartNewChat:
    async def test_freezes_the_current_chat_and_opens_an_empty_one(self, db, audits):
        _chat(db, "a", constructionDetails=HOUSE)
        db.put("projects", "a", "rooms", "bagno1", {"label": "Bagno"})
        _quote(db, "a", "pending_review")
        db.put("projects", "a", "private_data", "quote_proposal_pending", {"items": []})
        _point(db, "a")
        before = {path: data for path, data in db.docs.items() if len(path) > 2}

        new = await start_new_chat(db, USER, "a", now=NOW)

        assert new.created is True and new.chat_id != "a"
        assert _pointer(db) == new.chat_id
        assert db.get_data("users", USER)["phone"] == "+39 333"
        assert _frozen(db, "a") and not _frozen(db, new.chat_id)
        # Nothing of the old chat is copied, changed or removed: messages, rooms, quote, waiting change.
        assert {path: data for path, data in db.docs.items() if len(path) > 2} == before
        session = db.get_data("sessions", new.chat_id)
        # The house, not the job: budget, notes and constraints are of the old chat's works.
        house = {key: HOUSE[key] for key in ("footage_sqm", "property_type", "address")}
        assert session["constructionDetails"] == {**house, "id": new.chat_id}
        assert (session["userId"], session["messageCount"]) == (USER, 0)
        assert db.get_data("projects", new.chat_id)["userId"] == USER
        assert [args[0] for args, _ in audits] == [AuditAction.USER_CHAT_NEW]

    async def test_the_date_of_the_old_chat_stays_its_last_activity(self, db):
        _chat(db, "a", age_days=3)
        _point(db, "a")

        await start_new_chat(db, USER, "a", now=NOW)

        assert db.get_data("sessions", "a")["updatedAt"] == NOW - timedelta(days=3)

    async def test_a_double_click_or_a_second_device_opens_one_chat(self, db):
        _chat(db, "a")
        _point(db, "a")

        first = await start_new_chat(db, USER, "a", now=NOW)
        # The first new chat is in use already: the second request still names the chat it left.
        db.put("sessions", first.chat_id, "messages", "m", {"role": "user", "content": "Ciao", "timestamp": NOW})
        second = await start_new_chat(db, USER, "a", now=NOW)

        assert (second.chat_id, second.created) == (first.chat_id, False)
        assert len(_sessions(db)) == 2

    async def test_an_empty_chat_is_used_as_it_is(self, db, audits):
        _chat(db, "a", messages=0)
        # Listing the rooms of a new chat creates "Generale": it is still empty.
        db.put("projects", "a", "rooms", "generale", {"label": "Generale"})
        _point(db, "a")

        chat = await start_new_chat(db, USER, "a", now=NOW)

        assert (chat.chat_id, chat.created) == ("a", False)
        assert not _frozen(db, "a")
        assert audits == []

    @pytest.mark.parametrize("content", ["files", "rooms", "quote"])
    async def test_a_chat_without_messages_but_with_contents_is_not_empty(self, db, content):
        _chat(db, "a", messages=0)
        if content == "quote":
            _quote(db, "a")
        else:
            db.put("projects", "a", content, "x1", {"label": "Bagno"})
        _point(db, "a")

        assert (await start_new_chat(db, USER, "a", now=NOW)).chat_id != "a"

    async def test_a_frozen_empty_chat_is_used_again(self, db):
        _chat(db, "a", constructionDetails=HOUSE)
        _chat(db, "empty", messages=0, frozen_at=NOW, constructionDetails=None)
        _point(db, "a")

        chat = await start_new_chat(db, USER, "a", now=NOW)

        assert (chat.chat_id, chat.created) == ("empty", False)
        assert _frozen(db, "a") and not _frozen(db, "empty")
        house = {key: HOUSE[key] for key in ("footage_sqm", "property_type", "address")}
        assert db.get_data("sessions", "empty")["constructionDetails"] == {**house, "id": "empty"}
        assert db.get_data("sessions", "empty")["updatedAt"] == NOW

    async def test_without_a_pointer_the_users_chat_is_the_one_left(self, db):
        _chat(db, "a")

        chat = await start_new_chat(db, USER, "a", now=NOW)

        assert chat.chat_id != "a" and _frozen(db, "a")

    async def test_a_chat_without_its_projection_gets_one(self, db):
        _chat(db, "a")
        del db.docs[("projects", "a")]
        _point(db, "a")

        await start_new_chat(db, USER, "a", now=NOW)

        assert db.get_data("projects", "a")["userId"] == USER
        assert _frozen(db, "a")


class TestTheBuildingFollowsTheHouse:
    async def test_a_new_chat_keeps_the_ground_floor_and_no_lift(self, db):
        _chat(db, "a", siteDetails={"floor_number": 0, "has_elevator": False})
        _point(db, "a")

        new = await start_new_chat(db, USER, "a", now=NOW)

        assert db.get_data("sessions", new.chat_id)["siteDetails"] == {
            "floor_number": 0, "second_floor": None, "has_elevator": False,
            "floors_to_check": False, "lift_to_check": False,
        }

    async def test_a_new_chat_keeps_the_doubt_on_the_lift(self, db):
        """Without it the new chat would read the lift as certain: no check for the team."""
        _chat(db, "a", siteDetails={"floor_number": 3, "has_elevator": True, "lift_to_check": True})
        _point(db, "a")

        new = await start_new_chat(db, USER, "a", now=NOW)

        site = db.get_data("sessions", new.chat_id)["siteDetails"]
        assert (site["has_elevator"], site["lift_to_check"]) == (True, True)

    @pytest.mark.parametrize("to_check,second", [(False, 5), (True, None)])
    async def test_a_new_chat_keeps_both_floors_of_a_home(self, db, to_check, second):
        """Two floors nobody explained: the new chat takes only the first one said."""
        _chat(db, "a", siteDetails={"floor_number": 4, "second_floor": 5, "floors_to_check": to_check})
        _point(db, "a")

        new = await start_new_chat(db, USER, "a", now=NOW)

        site = db.get_data("sessions", new.chat_id)["siteDetails"]
        assert (site["floor_number"], site["second_floor"], site["floors_to_check"]) == (4, second, False)

    async def test_a_reused_chat_takes_the_whole_site_of_the_one_left(self, db):
        _chat(db, "a", constructionDetails=HOUSE, siteDetails={"floor_number": 1})
        _chat(db, "empty", messages=0, frozen_at=NOW, siteDetails={
            "floor_number": 6, "second_floor": 7, "has_elevator": True,
        })
        _point(db, "a")

        chat = await start_new_chat(db, USER, "a", now=NOW)

        assert chat.chat_id == "empty"
        site = db.get_data("sessions", "empty")["siteDetails"]
        assert (site["floor_number"], site["second_floor"], site["has_elevator"]) == (1, None, None)

    async def test_a_house_without_a_floor_does_not_keep_the_floor_of_another(self, db):
        _chat(db, "a", constructionDetails=HOUSE)
        _chat(db, "empty", messages=0, frozen_at=NOW, siteDetails={"floor_number": 6})
        _point(db, "a")

        await start_new_chat(db, USER, "a", now=NOW)

        assert db.get_data("sessions", "empty")["siteDetails"]["floor_number"] is None

    async def test_a_reused_chat_keeps_its_site_when_the_one_left_says_nothing(self, db):
        _chat(db, "empty", messages=0, frozen_at=NOW, siteDetails={"floor_number": 6})
        _chat(db, "b")
        _point(db, "b")

        await start_new_chat(db, USER, "b", now=NOW)

        assert db.get_data("sessions", "empty")["siteDetails"] == {"floor_number": 6}

    async def test_a_chat_with_only_site_details_is_still_empty(self, db):
        _chat(db, "a", messages=0, siteDetails={"floor_number": 4, "has_elevator": False})
        _point(db, "a")

        assert (await start_new_chat(db, USER, "a", now=NOW)).chat_id == "a"


class TestOpenChat:
    async def test_there_and_back(self, db, audits):
        _chat(db, "a", constructionDetails=HOUSE)
        _quote(db, "a", "pending_review")
        _point(db, "a")
        before = {path: data for path, data in db.docs.items() if path[1] == "a"}
        new = await start_new_chat(db, USER, "a", now=NOW)

        opened = await open_chat(db, USER, "a", now=NOW)

        assert (opened.chat_id, opened.created) == ("a", False)
        assert _pointer(db) == "a"
        assert not _frozen(db, "a") and _frozen(db, new.chat_id)
        assert {path: data for path, data in db.docs.items() if path[1] == "a"} == before
        assert audits[-1][0][0] is AuditAction.USER_CHAT_OPEN

    async def test_opening_the_open_chat_writes_nothing(self, db, audits):
        _chat(db, "a")
        _point(db, "a")
        before = dict(db.update_times)

        assert (await open_chat(db, USER, "a", now=NOW)).chat_id == "a"
        assert db.update_times == before
        assert audits == []

    async def test_an_older_chat_never_frozen_opens_too(self, db):
        _chat(db, "a")
        _chat(db, "old")
        _point(db, "a")

        await open_chat(db, USER, "old", now=NOW)

        assert _pointer(db) == "old" and _frozen(db, "a")

    @pytest.mark.parametrize(
        ("extra", "error"),
        [
            ({"is_deleted": True}, ChatNotOpenable),
            ({"merged_into": "a"}, ChatNotOpenable),
            ({"owner": OTHER}, ResourceNotFound),
        ],
    )
    async def test_refused_chats(self, db, extra, error):
        _chat(db, "a")
        _chat(db, "b", frozen_at=NOW, **extra)
        _point(db, "a")

        with pytest.raises(error):
            await open_chat(db, USER, "b", now=NOW)

        assert _pointer(db) == "a" and not _frozen(db, "a")

    async def test_a_missing_chat_answers_like_someone_elses(self, db):
        _chat(db, "a")
        _point(db, "a")

        with pytest.raises(ResourceNotFound):
            await open_chat(db, USER, "nope", now=NOW)

    async def test_a_chat_with_a_deleted_quote_is_refused(self, db):
        _chat(db, "a")
        _chat(db, "b", frozen_at=NOW)
        _quote(db, "b", "deleted")
        _point(db, "a")

        with pytest.raises(ChatNotOpenable):
            await open_chat(db, USER, "b", now=NOW)


class TestListChats:
    async def test_every_chat_with_its_quote_latest_first(self, db):
        _chat(db, "a", age_days=5, frozen_at=NOW)
        db.put("projects", "a", "rooms", "generale", {"label": "Generale", "created_at": NOW})
        db.put("projects", "a", "rooms", "r1", {"label": "Bagno", "created_at": NOW})
        db.put("projects", "a", "rooms", "r2", {"label": "Cucina", "created_at": NOW + timedelta(minutes=1)})
        _quote(db, "a", "pending_review")
        _chat(db, "b", age_days=1)
        _point(db, "b")
        _chat(db, "foreign", owner=OTHER)
        _chat(db, "bin", is_deleted=True)
        _chat(db, "merged", merged_into="b")

        found = await list_chats(db, USER)

        assert [(c.chat_id, c.title, c.active, c.quote_number, c.quote_status) for c in found] == [
            ("b", "Messaggio 0 di b", True, None, None),
            ("a", "Bagno, Cucina", False, "PRV-a", "pending_review"),
        ]
        assert found[1].updated_at == NOW - timedelta(days=5)

    async def test_a_given_title_wins_and_a_long_message_is_cut(self, db):
        _chat(db, "a", title="Casa al mare")
        _chat(db, "b", age_days=2)
        db.put("sessions", "b", "messages", "m0", {"role": "user", "content": "parola " * 40, "timestamp": NOW})

        titles = {c.chat_id: c.title for c in await list_chats(db, USER)}

        assert titles["a"] == "Casa al mare"
        assert len(titles["b"]) <= 60 and titles["b"].endswith("…")

    async def test_an_empty_chat_shows_only_while_open(self, db):
        _chat(db, "a", messages=0)
        _chat(db, "b", messages=0, frozen_at=NOW)
        _point(db, "a")

        (only,) = await list_chats(db, USER)

        assert (only.chat_id, only.title, only.active) == ("a", "Nuova chat", True)

    async def test_a_sent_quote_under_revision_shows_as_the_client_received_it(self, db):
        _chat(db, "a")
        _quote(db, "a", "in_review", sent_at=NOW)
        db.put("projects", "a", "private_data", "quote", "deliveries", "d1", {
            "status": "sent", "sent_at": NOW, "revision": 1,
        })
        db.put("projects", "a", "private_data", "quote", "revisions", "1", {"items": []})

        assert (await list_chats(db, USER))[0].quote_status == "sent"

    async def test_a_chat_with_a_deleted_quote_says_so(self, db):
        _chat(db, "a")
        _quote(db, "a", "deleted")

        assert (await list_chats(db, USER))[0].quote_status == "deleted"


class TestFrozenIsNeverChosen:
    """Plan, step 4: only the client's click opens a frozen chat."""

    async def test_not_by_resolve(self, db):
        _chat(db, "frozen", age_days=0, frozen_at=NOW)
        _chat(db, "older", age_days=9)

        assert (await resolve_user_chat(db, USER, now=NOW)).chat_id == "older"

    async def test_a_new_chat_when_all_are_frozen(self, db):
        _chat(db, "frozen", frozen_at=NOW)
        _point(db, "gone")

        chat = await resolve_user_chat(db, USER, now=NOW)

        assert chat.created is True and _frozen(db, "frozen")

    async def test_not_as_the_preferred_chat_of_a_claim(self, db):
        _chat(db, "frozen", frozen_at=NOW)

        assert (await resolve_user_chat(db, USER, now=NOW, prefer="frozen")).chat_id != "frozen"

    async def test_not_by_read(self, db):
        _chat(db, "frozen", frozen_at=NOW)

        assert await read_user_chat(db, USER) is None


class TestReviewFindings:
    async def test_a_chat_with_a_first_turn_running_is_not_empty(self, db):
        """The message is saved after the reply: `used_at` is there before it starts."""
        _chat(db, "a", messages=0, used_at=NOW)
        _point(db, "a")

        new = await start_new_chat(db, USER, "a", now=NOW)
        assert new.created is True and _frozen(db, "a")

        db.put("sessions", new.chat_id, "messages", "m", {"role": "user", "content": "Ciao", "timestamp": NOW})
        third = await start_new_chat(db, USER, new.chat_id, now=NOW)
        assert third.chat_id not in ("a", new.chat_id)

    async def test_an_empty_chat_used_again_keeps_its_house_data(self, db):
        house = {key: HOUSE[key] for key in ("id", "footage_sqm", "property_type", "address")}
        _chat(db, "empty", messages=0, frozen_at=NOW, constructionDetails=house)
        _chat(db, "b")
        _point(db, "b")

        chat = await start_new_chat(db, USER, "b", now=NOW)

        assert chat.chat_id == "empty"
        assert db.get_data("sessions", "empty")["constructionDetails"] == house

    async def test_a_chat_with_the_house_form_filled_in_is_not_empty(self, db):
        """The form always has a budget; the house data taken from another chat never has."""
        _chat(db, "form", messages=0, frozen_at=NOW, constructionDetails=HOUSE)
        _chat(db, "b", constructionDetails={**HOUSE, "footage_sqm": 55})
        _point(db, "b")

        listed = {chat.chat_id for chat in await list_chats(db, USER)}
        chat = await start_new_chat(db, USER, "b", now=NOW)

        assert listed == {"form", "b"}
        assert chat.created is True
        assert db.get_data("sessions", "form")["constructionDetails"] == HOUSE

    async def test_opening_a_chat_leaves_no_other_one_open(self, db):
        """The pointer names a chat merged into "t": "t" is the one the user was in."""
        _chat(db, "t")
        _chat(db, "m", merged_into="t")
        _chat(db, "older", age_days=9)
        _chat(db, "c", frozen_at=NOW)
        _point(db, "m")

        await open_chat(db, USER, "c", now=NOW)

        assert _pointer(db) == "c"
        assert [_frozen(db, chat) for chat in ("t", "older", "c", "m")] == [True, True, False, False]

    async def test_a_new_chat_leaves_no_other_one_open(self, db):
        _chat(db, "a")
        _chat(db, "older", age_days=9)
        _point(db, "a")

        await start_new_chat(db, USER, "a", now=NOW)

        assert _frozen(db, "a") and _frozen(db, "older")

    async def test_the_title_skips_what_the_client_cleared(self, db):
        _chat(db, "a", messages=0)
        _point(db, "a")
        for n in range(8):
            db.put("sessions", "a", "messages", f"old{n}", {
                "role": "user", "content": "Rifare il bagno", "timestamp": NOW - timedelta(hours=9 - n), "archived": True,
            })
        db.put("sessions", "a", "messages", "new", {"role": "user", "content": "La cucina", "timestamp": NOW})
        db.put("projects", "a", "rooms", "r1", {"label": "Bagno", "created_at": NOW, "cleared_at": NOW})

        assert [chat.title for chat in await list_chats(db, USER)] == ["La cucina"]
        db.put("projects", "a", "rooms", "r2", {"label": "Cucina", "created_at": NOW, "cleared_at": None})
        assert [chat.title for chat in await list_chats(db, USER)] == ["Cucina"]

    async def test_a_turn_in_a_chat_the_user_left_says_it_is_frozen(self, db):
        _chat(db, "a", frozen_at=NOW)
        _chat(db, "b")
        _chat(db, "x", owner="someone-else", frozen_at=NOW)
        _point(db, "b")

        with pytest.raises(ChatFrozen):
            await service.require_user_chat(db, USER, "a")
        with pytest.raises(UserChatMismatch):
            await service.require_user_chat(db, USER, "x")
        await service.require_user_chat(db, USER, "b")
