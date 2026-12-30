"""Phase 140 step 3: the client confirms a section on the card and the code
recalculates the draft, without the model."""
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.api_core.exceptions import NotFound
from src.core.exceptions import AppException
from src.core.money import line_total
from src.repositories.spec_store import CHAT_SPEC_KEY
from src.schemas.assembly_library import MEASURE_LABELS, ElementAction
from src.schemas.confirmation import (
    ConfirmationUpdate,
    ElementChoiceState,
    ElementOption,
    MeasureState,
    WindowState,
)
from src.schemas.intervention_spec import (
    ClientRequest,
    RoomInterventionSpec,
    StoredAdminCheck,
    StoredElementChoice,
    StoredExtraItem,
    StoredMeasure,
    StoredPackage,
    StoredPackageChoice,
)
from src.schemas.quote import ManualWorkItem, QuoteItem, QuoteRoom, RevisionRoomSpec
from src.schemas.room import DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, RoomSchema
from src.schemas.site_details import SiteDetails
from src.schemas.windows import StoredWindow
from src.services import confirmation_service
from src.services.assembly_library import load_library
from src.services.confirmation_service import confirm_section, confirmation_state, recalculate_after_clear
from src.services.intervention_expansion import ACTION_LABELS
from src.services.photo_question_store import OpenPhotoQuestion, StoredPhotoQuestions
from src.services.pricing_service import PricingService
from src.services.quote_build import expand_stored_spec, price_book_units
from src.services.quote_carry_over import LEGACY_SECTION_ID, CurrentQuote
from src.services.quote_dossier import DossierInputs
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult, QuoteStatusView
from src.services.quoted_works import team_line_note
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now

# A guest's project id is an access token: never in the logs.
PID = "session-token-abc"
UID = "uid-1"


def _room(room_id: str, label: str, room_type: str) -> RoomSchema:
    now = utc_now()
    return RoomSchema(room_id=room_id, label=label, room_type=room_type, created_at=now, updated_at=now)


ROOMS = [_room(DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, "altro"), _room("bagno1", "Bagno", "bagno"),
         _room("cucina1", "Cucina", "cucina")]


def _spec(*measures: StoredMeasure, package: str = "ASM-BAGNO-FULL", choices: tuple[StoredElementChoice, ...] = (),
          missing: tuple[str, ...] = (), conflicts: dict[str, list[float]] | None = None) -> RoomInterventionSpec:
    return RoomInterventionSpec(
        measures=list(measures), packages=[StoredPackage(assembly_id=package)], element_choices=list(choices),
        missing_measures=list(missing), conflicts=conflicts or {}, library_version="2.1.0", generated_at=utc_now(),
    )


BAGNO = _spec(StoredMeasure(name="mq", value=6, source="declared"))
PENSILI = StoredMeasure(name="ml_pensili", value=4, source="declared")
CUCINA_MISSING = _spec(PENSILI, package="ASM-CUCINA-FULL", missing=("mq",), conflicts={"mq": [10.0, 14.0]})


def _draft(status: str = "draft", precision: int | None = None) -> QuoteStatusView:
    return QuoteStatusView(status=status, delivery_status=None, quote_number="PRV-2026-0042", version=1,
                           sent_before=False, precision=precision)


@contextmanager
def _project(specs: dict[str, RoomInterventionSpec], status: QuoteStatusView | None = None,
             outcome: DraftSaveOutcome = DraftSaveOutcome.UPDATED, current: CurrentQuote | None = None,
             rooms: list[RoomSchema] | None = None,
             archived: dict[str, RoomInterventionSpec] | None = None) -> Iterator[dict[str, Any]]:
    """A project whose writers run their guards in a fake transaction: `status_in_transaction`
    is the quote the guards read (the team may take it after the first read), and each
    `meanwhile` hook runs just before a draft save (another writer's spec);
    `before_spec_write` just before the card's own spec write (after its first read)."""
    stored = dict(specs)
    transaction = object()
    mocks: dict[str, Any] = {
        "stored": stored, "status": status, "status_in_transaction": status, "meanwhile": [], "outcome": outcome,
        "pending_proposal": False, "before_spec_write": [], "questions": StoredPhotoQuestions(),
    }
    store = MagicMock()
    store.load_all = AsyncMock(side_effect=lambda pid, transaction=None, include_archived=False: {
        **stored, **((archived or {}) if include_archived else {}),
    })

    async def update(project_id, section_key, change, *, guard=None):
        assert project_id == PID
        if guard is not None:
            await guard(transaction)
        if mocks["before_spec_write"]:
            mocks["before_spec_write"].pop(0)()
        stored[section_key] = change(stored.get(section_key))
        return stored[section_key]

    async def read_status(_db, project_id, *, transaction=None):
        assert project_id == PID
        return mocks["status"] if transaction is None else mocks["status_in_transaction"]

    async def save(_db, project_id, quote, request, *, guard, **_kwargs):
        if mocks["meanwhile"]:
            mocks["meanwhile"].pop(0)()
        if mocks["outcome"] is DraftSaveOutcome.NOT_EDITABLE:
            return DraftSaveResult(DraftSaveOutcome.NOT_EDITABLE, "sent", "PRV-2026-0042", 1)
        if not await guard(transaction):
            return DraftSaveResult(DraftSaveOutcome.STALE, "draft", "PRV-2026-0042", 1)
        return DraftSaveResult(mocks["outcome"], "draft", "PRV-2026-0042", 2)

    store.update = AsyncMock(side_effect=update)
    closed = AsyncMock()
    repo = MagicMock()
    repo.list_rooms = AsyncMock(return_value=rooms or ROOMS)
    saved = AsyncMock(side_effect=save)
    model = AssertionError("the model must not be called by a confirmation")
    with patch.object(confirmation_service, "get_spec_store", return_value=store), \
         patch.object(confirmation_service, "get_room_repository", return_value=repo), \
         patch.object(confirmation_service, "read_quote_status", AsyncMock(side_effect=read_status)), \
         patch.object(confirmation_service, "save_ai_draft", saved), \
         patch.object(confirmation_service, "read_current_quote", AsyncMock(return_value=current)), \
         patch.object(confirmation_service, "gather_dossier_inputs", AsyncMock(return_value=DossierInputs())), \
         patch.object(confirmation_service, "get_async_firestore_client"), \
         patch.object(confirmation_service, "has_pending_proposal",
                      AsyncMock(side_effect=lambda _db, _pid, *, version: mocks["pending_proposal"])), \
         patch.object(PricingService, "ensure_fresh", AsyncMock()), \
         patch.object(confirmation_service, "close_photo_questions", closed), \
         patch.object(confirmation_service, "read_photo_questions",
                      AsyncMock(side_effect=lambda _db, _pid: mocks["questions"])), \
         patch("src.services.insight_engine.get_insight_engine", side_effect=model), \
         patch("src.core.models.get_genai_client", side_effect=model):
        mocks.update(store=store, saved=saved, closed=closed)
        yield mocks


def _measure(name: str, value: float) -> ConfirmationUpdate:
    return ConfirmationUpdate.model_validate({"measures": [{"name": name, "value": value}]})


def _saved_quote(saved: AsyncMock) -> Any:
    return saved.await_args.args[2]


async def test_confirm_recalculates_without_model(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with _project({"bagno1": BAGNO}, _draft()) as mocks:
        result = await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert result.recalculated and result.blocked_sections == []
    assert mocks["stored"]["bagno1"].measures == [StoredMeasure(name="mq", value=8, source="confirmed")]
    quote = _saved_quote(mocks["saved"])
    bagno = {i.sku: i.qty for i in quote.items if i.room_id == "bagno1"}
    assert bagno["BAG-RIV-001"] == bagno["MUR-004"] == 23.75  # 4 × √8 m of walls, tiles up to 2.10 m
    assert mocks["saved"].await_args.kwargs["editable_only"] is True
    assert any(getattr(r, "quote_number", None) == "PRV-2026-0042" for r in caplog.records)
    assert all(PID not in str(r.__dict__) for r in caplog.records)


async def test_confirm_with_other_section_missing_saves_only() -> None:
    with _project({"bagno1": BAGNO, "cucina1": CUCINA_MISSING}, _draft()) as mocks:
        first = await confirm_section(PID, UID, "bagno1", _measure("mq", 8))
        assert not first.recalculated and first.blocked_sections == ["cucina1"]
        assert mocks["stored"]["bagno1"].measures[0].source == "confirmed"
        mocks["saved"].assert_not_awaited()

        second = await confirm_section(PID, UID, "cucina1", _measure("mq", 12))

    assert second.recalculated and second.blocked_sections == []
    cucina = mocks["stored"]["cucina1"]
    assert cucina.missing_measures == [] and cucina.conflicts == {}
    assert {i.room_id for i in _saved_quote(mocks["saved"]).items} >= {"bagno1", "cucina1"}


@pytest.mark.parametrize("status", ["pending_review", "in_review", "sent", "approved"])
async def test_confirm_not_editable_409_nothing_written(status: str) -> None:
    with _project({"bagno1": BAGNO}, _draft(status)) as mocks, pytest.raises(AppException) as error:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert (error.value.status_code, error.value.error_code) == (409, "QUOTE_NOT_EDITABLE")
    mocks["store"].update.assert_not_awaited()
    mocks["saved"].assert_not_awaited()


async def test_a_quote_taken_by_the_team_meanwhile_is_409() -> None:
    with _project({"bagno1": BAGNO}, _draft(), outcome=DraftSaveOutcome.NOT_EDITABLE), \
         pytest.raises(AppException) as error:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))
    assert error.value.error_code == "QUOTE_NOT_EDITABLE"


async def test_confirm_before_first_draft_creates_draft() -> None:
    chat = _spec(missing=("mq",))
    with _project({CHAT_SPEC_KEY: chat}, None, outcome=DraftSaveOutcome.CREATED) as mocks:
        result = await confirm_section(PID, UID, CHAT_SPEC_KEY, _measure("mq", 6))

    assert result.recalculated
    quote, request = mocks["saved"].await_args.args[2:4]
    assert quote.rooms == [] and {i.room_id for i in quote.items} == {None}
    assert (request.channel, request.session_id) == ("chat", PID)


async def test_recalculated_revision_is_ai_and_has_specs_and_estimate() -> None:
    with _project({"bagno1": BAGNO}, _draft()) as mocks:
        result = await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    kwargs = mocks["saved"].await_args.kwargs
    assert kwargs["specs"] == [RevisionRoomSpec(room_id="bagno1", spec=mocks["stored"]["bagno1"])]
    estimate = _saved_quote(mocks["saved"]).estimate
    assert estimate is not None and estimate.precision is not None
    assert result.state.precision == estimate.precision
    # Recomputed without the model: the save is the AI draft's, the revision stays "ai".
    assert mocks["saved"].await_args.args[1] == PID


@pytest.mark.parametrize("section_key", ["soggiorno1", CHAT_SPEC_KEY])
async def test_unknown_section_404(section_key: str) -> None:
    """A chat spec once the project has rooms is no section any more."""
    with _project({"bagno1": BAGNO, CHAT_SPEC_KEY: BAGNO}, _draft()), pytest.raises(AppException) as error:
        await confirm_section(PID, UID, section_key, _measure("mq", 8))
    assert (error.value.status_code, error.value.error_code) == (404, "CONFIRMATION_SECTION_NOT_FOUND")


@pytest.mark.parametrize("choice", [
    pytest.param({"element": "lavatrice", "action": "keep"}, id="not-an-element-of-the-section"),
    pytest.param({"element": "pavimento", "action": "reuse"}, id="reuse-without-reuse-work"),
])
async def test_a_choice_the_library_does_not_offer_is_422(choice: dict[str, str]) -> None:
    update = ConfirmationUpdate.model_validate({"element_choices": [choice]})
    with _project({"bagno1": BAGNO}, _draft()) as mocks, pytest.raises(AppException) as error:
        await confirm_section(PID, UID, "bagno1", update)
    assert (error.value.status_code, error.value.error_code) == (422, "CONFIRMATION_INVALID")
    mocks["store"].update.assert_not_awaited()


async def test_state_lists_pending_and_conflict_candidates() -> None:
    bagno = _spec(StoredMeasure(name="mq", value=8, source="confirmed", proposed=6),
                  choices=(StoredElementChoice(element="sanitari", action="keep", confirmed=True),))
    with _project({"bagno1": bagno, "cucina1": CUCINA_MISSING, CHAT_SPEC_KEY: BAGNO}, _draft(precision=80)):
        state = await confirmation_state(PID)

    assert (state.editable, state.precision) == (True, 80)
    assert [s.section_key for s in state.sections] == ["bagno1", "cucina1"]
    bagno_state, cucina_state = state.sections
    assert bagno_state.label == "Bagno" and bagno_state.pending  # a proposal to answer
    assert cucina_state.pending  # a missing measure
    assert bagno_state.measures == [MeasureState(name="mq", label=MEASURE_LABELS["mq"], value=8, source="confirmed",
                                                 proposed=6)]
    assert bagno_state.element_choices[0] == ElementChoiceState(
        element="sanitari", label="Sanitari", action="keep", confirmed=True, options=_options("replace", "reuse", "keep")
    )
    assert cucina_state.measures == [
        MeasureState(name="ml_pensili", label=MEASURE_LABELS["ml_pensili"], value=4, source="declared"),
        MeasureState(name="mq", label=MEASURE_LABELS["mq"], value=None, source=None, candidates=[10.0, 14.0]),
    ]
    assert cucina_state.element_choices == [ElementChoiceState(
        element="pavimento", label="Pavimento", action="replace", confirmed=False, options=_options("replace", "keep")
    )]


def _options(*actions: ElementAction) -> list[ElementOption]:
    """The client reads the actions with the words the team reads in its checks."""
    return [ElementOption(action=action, label=ACTION_LABELS[action]) for action in actions]


async def test_what_the_client_said_and_the_code_computed_asks_nothing() -> None:
    """The card is a summary (U3): declared and calculated measures, and element
    choices nobody confirmed, leave the section with nothing to answer."""
    bagno = _spec(StoredMeasure(name="mq", value=6, source="declared"),
                  StoredMeasure(name="mq_pareti", value=20, source="calculated"))
    with _project({"bagno1": bagno}, _draft()):
        state = await confirmation_state(PID)
    (section,) = state.sections
    assert not any(c.confirmed for c in section.element_choices)
    assert not section.pending


async def test_a_photo_estimate_asks_the_client() -> None:
    with _project({"bagno1": _spec(StoredMeasure(name="mq", value=6, source="photo"))}, _draft()):
        state = await confirmation_state(PID)
    assert [s.pending for s in state.sections] == [True]


async def test_a_fully_confirmed_section_is_not_pending() -> None:
    update = ConfirmationUpdate.model_validate({
        "measures": [{"name": "mq", "value": 12}, {"name": "ml_pensili", "value": 4}],
        "element_choices": [{"element": "pavimento", "action": "keep"}],
    })
    with _project({"cucina1": CUCINA_MISSING}, _draft()):
        result = await confirm_section(PID, UID, "cucina1", update)
    assert [s.pending for s in result.state.sections] == [False]


async def test_state_of_a_quote_with_the_team_is_read_only() -> None:
    with _project({"bagno1": BAGNO}, _draft("pending_review")):
        assert not (await confirmation_state(PID)).editable
    with _project({}, None):
        state = await confirmation_state(PID)
    assert (state.sections, state.editable, state.precision) == ([], True, None)


@pytest.mark.parametrize(("status", "waiting", "expected"), [
    ("pending_review", True, True),   # with the admin, a change waits for the button
    ("pending_review", False, False),  # with the admin, nothing waits
    ("draft", True, False),            # a leftover from before the admin sent it back: no button
])
async def test_the_card_says_when_a_change_waits_for_the_button(status: str, waiting: bool, expected: bool) -> None:
    with _project({"bagno1": BAGNO}, _draft(status)) as mocks:
        mocks["pending_proposal"] = waiting
        state = await confirmation_state(PID)
    assert state.proposal_pending is expected


async def test_the_pending_change_is_read_only_while_the_admin_has_the_quote():
    # Final review of PR A: no extra Firestore read on every card of a draft.
    with _project({"bagno1": BAGNO}, _draft("draft")):
        await confirmation_state(PID)
        assert confirmation_service.has_pending_proposal.await_count == 0
    with _project({"bagno1": BAGNO}, _draft("pending_review")):
        await confirmation_state(PID)
        assert confirmation_service.has_pending_proposal.await_args.kwargs == {"version": 1}


async def test_generale_is_the_last_section() -> None:
    with _project({DEFAULT_ROOM_ID: BAGNO, "cucina1": CUCINA_MISSING}, _draft()):
        state = await confirmation_state(PID)
    assert [(s.section_key, s.label) for s in state.sections] == [("cucina1", "Cucina"),
                                                                    (DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL)]


# ── Review fixes: what the other writer (the quote tool) did meanwhile ───────


async def test_other_sections_are_read_again_after_the_write() -> None:
    """The tool saved the kitchen with its measure while the card confirmed the bathroom."""
    kitchen_done = _spec(PENSILI, StoredMeasure(name="mq", value=12, source="declared"), package="ASM-CUCINA-FULL")
    with _project({"bagno1": BAGNO, "cucina1": CUCINA_MISSING}, _draft()) as mocks:
        write = mocks["store"].update.side_effect

        async def tool_wrote_meanwhile(project_id, section_key, change, **kwargs):
            mocks["stored"]["cucina1"] = kitchen_done
            return await write(project_id, section_key, change, **kwargs)

        mocks["store"].update.side_effect = tool_wrote_meanwhile
        result = await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert result.recalculated and result.blocked_sections == []
    assert RevisionRoomSpec(room_id="cucina1", spec=kitchen_done) in mocks["saved"].await_args.kwargs["specs"]


async def test_the_team_keeps_its_checks_on_the_open_proposals() -> None:
    kitchen = _spec(PENSILI, StoredMeasure(name="mq", value=12, source="confirmed", proposed=10),
                    package="ASM-CUCINA-FULL")
    with _project({"bagno1": BAGNO, "cucina1": kitchen}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    request = mocks["saved"].await_args.args[3]
    checks = [w for w in request.ai_warnings if w.kind == "admin_check" and "confermato 12" in w.message]
    assert len(checks) == 1 and checks[0].room_id == "cucina1"


async def test_the_card_keeps_the_team_checks_of_the_last_analysis() -> None:
    """Recomputed without the model, the draft still carries the checks the analysis
    left in the spec, once each, on their room."""
    kitchen = _spec(PENSILI, StoredMeasure(name="mq", value=12, source="confirmed"), package="ASM-CUCINA-FULL")
    kitchen = kitchen.model_copy(update={"admin_checks": [
        StoredAdminCheck(message="Cucina completa scelto più volte: calcolato una volta sola"),
        StoredAdminCheck(message="mq: il cliente ha confermato 12, la nuova analisi indica più valori (10, 14)",
                         measure="mq"),
    ]})
    with _project({"bagno1": BAGNO, "cucina1": kitchen}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    request = mocks["saved"].await_args.args[3]
    kept = [w for w in request.ai_warnings if w.message in {c.message for c in kitchen.admin_checks}]
    assert len(kept) == 2 and {w.room_id for w in kept} == {"cucina1"}


async def test_confirming_the_measure_drops_its_check_from_the_draft() -> None:
    bath = BAGNO.model_copy(update={"admin_checks": [
        StoredAdminCheck(message="mq: il cliente ha confermato 6, la nuova analisi indica più valori (5, 7)",
                         measure="mq"),
    ]})
    with _project({"bagno1": bath}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert mocks["stored"]["bagno1"].admin_checks == []
    request = mocks["saved"].await_args.args[3]
    assert not [w for w in request.ai_warnings if "più valori (5, 7)" in w.message]


async def test_confirming_a_section_again_unchanged_keeps_its_checks() -> None:
    """The card sends the whole section: the checks on values the client left as they
    were reach the recomputed draft of that same section."""
    bath = _spec(StoredMeasure(name="mq", value=8, source="confirmed")).model_copy(update={"admin_checks": [
        StoredAdminCheck(message="mq: il cliente ha confermato 8, la nuova analisi indica più valori (6, 9)",
                         measure="mq"),
    ]})
    with _project({"bagno1": bath}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    request = mocks["saved"].await_args.args[3]
    assert [w.room_id for w in request.ai_warnings if "più valori (6, 9)" in w.message] == ["bagno1"]


async def test_a_room_deleted_meanwhile_is_404() -> None:
    with _project({"bagno1": BAGNO}, _draft()) as mocks, pytest.raises(AppException) as error:
        mocks["store"].update.side_effect = NotFound("room bagno1")
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))
    assert error.value.error_code == "CONFIRMATION_SECTION_NOT_FOUND"


async def test_the_state_asks_for_every_measure_the_lines_need() -> None:
    """The stored list may be stale (a choice made during an analysis): the card reads the code's."""
    kitchen = _spec(PENSILI, package="ASM-CUCINA-FULL")  # no mq, and no missing measure stored
    with _project({"cucina1": kitchen}, _draft()):
        state = await confirmation_state(PID)
    assert [(m.name, m.value) for m in state.sections[0].measures] == [("ml_pensili", 4), ("mq", None)]


# ── Phase 140 seguiti T4: the card's races ────────────────────────────────────


async def test_spec_not_written_when_the_team_took_the_quote_meanwhile() -> None:
    """Read as a draft, then sent by the team before the write: the check in the
    write's transaction refuses it, the spec stays as it was."""
    with _project({"bagno1": BAGNO}, _draft()) as mocks, pytest.raises(AppException) as error:
        mocks["status_in_transaction"] = _draft("sent")
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert (error.value.status_code, error.value.error_code) == (409, "QUOTE_NOT_EDITABLE")
    assert mocks["stored"]["bagno1"] == BAGNO
    mocks["saved"].assert_not_awaited()


async def test_confirm_recomputes_again_when_another_section_was_confirmed_meanwhile() -> None:
    """Two confirmations close together: the draft saved is the one of the last specs."""
    kitchen = _spec(PENSILI, StoredMeasure(name="mq", value=12, source="confirmed"), package="ASM-CUCINA-FULL")
    kitchen_later = _spec(PENSILI, StoredMeasure(name="mq", value=15, source="confirmed"), package="ASM-CUCINA-FULL")
    with _project({"bagno1": BAGNO, "cucina1": kitchen}, _draft()) as mocks:
        mocks["meanwhile"].append(lambda: mocks["stored"].update(cucina1=kitchen_later))
        result = await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert result.recalculated
    assert mocks["saved"].await_count == 2
    specs = mocks["saved"].await_args.kwargs["specs"]
    assert RevisionRoomSpec(room_id="cucina1", spec=kitchen_later) in specs
    assert RevisionRoomSpec(room_id="bagno1", spec=mocks["stored"]["bagno1"]) in specs


async def test_confirm_gives_up_after_three_stale_attempts(caplog: pytest.LogCaptureFixture) -> None:
    """The client's confirmation stays stored; the next recalculation brings the draft up."""
    caplog.set_level(logging.INFO)

    def kitchen(mq: float) -> RoomInterventionSpec:
        return _spec(PENSILI, StoredMeasure(name="mq", value=mq, source="confirmed"), package="ASM-CUCINA-FULL")

    with _project({"bagno1": BAGNO, "cucina1": kitchen(12)}, _draft(precision=60)) as mocks:
        for mq in (13, 14, 15):
            mocks["meanwhile"].append(lambda mq=mq: mocks["stored"].update(cucina1=kitchen(mq)))
        # The other writer saved its own draft meanwhile: the card shows that one's precision.
        mocks["meanwhile"][-1] = lambda: (mocks["stored"].update(cucina1=kitchen(15)),
                                          mocks.update(status=_draft(precision=70)))
        result = await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert not result.recalculated and result.blocked_sections == []
    assert result.state.precision == 70
    assert mocks["saved"].await_count == 3
    assert mocks["stored"]["bagno1"].measures == [StoredMeasure(name="mq", value=8, source="confirmed")]
    assert "Draft left for the next recalculation" in caplog.text
    assert "Draft recomputed without the model" not in caplog.text  # nothing was saved
    assert all(PID not in str(r.__dict__) for r in caplog.records)


async def test_a_quote_taken_while_recomputing_again_is_409_with_the_spec_kept() -> None:
    kitchen = _spec(PENSILI, StoredMeasure(name="mq", value=12, source="confirmed"), package="ASM-CUCINA-FULL")
    kitchen_later = _spec(PENSILI, StoredMeasure(name="mq", value=15, source="confirmed"), package="ASM-CUCINA-FULL")
    with _project({"bagno1": BAGNO, "cucina1": kitchen}, _draft()) as mocks, pytest.raises(AppException) as error:
        mocks["meanwhile"].extend([
            lambda: mocks["stored"].update(cucina1=kitchen_later),
            lambda: mocks.update(outcome=DraftSaveOutcome.NOT_EDITABLE),
        ])
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert error.value.error_code == "QUOTE_NOT_EDITABLE"
    assert mocks["saved"].await_count == 2
    assert mocks["stored"]["bagno1"].measures == [StoredMeasure(name="mq", value=8, source="confirmed")]


async def test_three_confirmations_close_together_leave_the_draft_of_the_last_spec() -> None:
    """Review Focus 4: each save meets the next confirmation's write; the last draft
    saved is computed from the last spec stored."""
    with _project({"bagno1": BAGNO}, _draft()) as mocks:
        def confirmed(mq: float) -> None:
            mocks["stored"]["bagno1"] = _spec(StoredMeasure(name="mq", value=mq, source="confirmed"))

        mocks["meanwhile"].extend([lambda: confirmed(9), lambda: None])
        await confirm_section(PID, UID, "bagno1", _measure("mq", 7))
        mocks["meanwhile"].extend([lambda: confirmed(10), lambda: None])
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    last = mocks["saved"].await_args.kwargs["specs"]
    assert last == [RevisionRoomSpec(room_id="bagno1", spec=mocks["stored"]["bagno1"])]
    assert mocks["stored"]["bagno1"].measures[0].value == 10


async def test_an_update_keeps_the_draft_request() -> None:
    """Summary, channel and session of the draft stay (dotted paths): the request carries none."""
    with _project({"bagno1": BAGNO}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))
    request = mocks["saved"].await_args.args[3]
    assert (request.summary, request.channel, request.session_id) == (None, None, None)


# ── After a chat clear (PR 3 of the card fixes, D7/D8) ────────────────────────
# The store already leaves the archived rooms out (SpecStore.load_all): here the specs left.

async def test_after_a_clear_the_editable_draft_keeps_only_the_rooms_left() -> None:
    with _project({"bagno1": BAGNO}, _draft()) as mocks:  # "cucina1" cleared
        assert await confirmation_service.recalculate_after_clear(PID, UID) is True

    quote = _saved_quote(mocks["saved"])
    # Project-wide lines (waste, site) go to "Generale" as always; nothing of the cleared kitchen.
    assert quote.items and {i.room_id for i in quote.items} <= {"bagno1", DEFAULT_ROOM_ID}
    assert any(i.room_id == "bagno1" for i in quote.items)
    assert mocks["saved"].await_args.kwargs["editable_only"] is True


async def test_after_a_full_clear_the_editable_draft_has_no_lines() -> None:
    with _project({}, _draft()) as mocks:
        assert await confirmation_service.recalculate_after_clear(PID, UID) is True

    quote = _saved_quote(mocks["saved"])
    assert quote.items == [] and quote.financials.grand_total == 0


async def test_after_a_clear_a_room_still_missing_a_measure_does_not_keep_the_cleared_lines() -> None:
    """The confirmation refuses a draft with a section blocked; a clear must still drop the cleared room."""
    with _project({"cucina1": CUCINA_MISSING}, _draft()) as mocks:
        assert await confirmation_service.recalculate_after_clear(PID, UID) is True
    assert {i.room_id for i in _saved_quote(mocks["saved"]).items} <= {"cucina1", DEFAULT_ROOM_ID}


@pytest.mark.parametrize("status", [None, "sent", "submitted"])
async def test_after_a_clear_a_quote_that_is_not_an_editable_draft_is_not_touched(status: str | None) -> None:
    with _project({"bagno1": BAGNO}, _draft(status) if status else None) as mocks:
        assert await confirmation_service.recalculate_after_clear(PID, UID) is False
    mocks["saved"].assert_not_awaited()


async def test_after_a_clear_a_quote_the_team_took_meanwhile_is_left_alone() -> None:
    with _project({"bagno1": BAGNO}, _draft(), outcome=DraftSaveOutcome.NOT_EDITABLE):
        assert await confirmation_service.recalculate_after_clear(PID, UID) is False


# ── The card recomputes only the sections with a spec: the others stay ───────


def _old_line(sku: str, room_id: str | None) -> QuoteItem:
    return QuoteItem(sku=sku, description=sku, unit="cad", qty=1, unit_price=10, total=Decimal("10.00"),
                     room_id=room_id)


async def test_the_card_recalculation_keeps_the_sections_without_a_spec() -> None:
    current = CurrentQuote(
        items=[_old_line("OLD-1", None), _old_line("OLD-BAG", "bagno1"), _old_line("OLD-CUC", "cucina1")],
        rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno"),
               QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina")],
        manual_work=[],
    )
    with _project({"bagno1": BAGNO}, _draft(), current=current) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    quote = _saved_quote(mocks["saved"])
    skus = {i.sku: i.room_id for i in quote.items}
    assert skus["OLD-1"] == LEGACY_SECTION_ID and skus["OLD-CUC"] == "cucina1"
    assert "OLD-BAG" not in skus  # the bathroom is recomputed from its spec
    request = mocks["saved"].await_args.args[3]
    assert any(w.room_id == LEGACY_SECTION_ID for w in request.ai_warnings)


async def test_the_card_recalculation_drops_a_room_the_client_cleared() -> None:
    cleared = ROOMS[2].model_copy(update={"cleared_at": utc_now()})
    current = CurrentQuote(items=[_old_line("OLD-CUC", "cucina1")],
                           rooms=[QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina")],
                           manual_work=[])
    with _project({"bagno1": BAGNO}, _draft(), current=current, rooms=[ROOMS[0], ROOMS[1], cleared]) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    assert "OLD-CUC" not in {i.sku for i in _saved_quote(mocks["saved"]).items}


async def test_a_bathroom_item_stored_for_the_kitchen_is_quoted_by_hand_on_recalculation() -> None:
    """P0.3 (F-05): a spec stored before the fix with a bathroom tile in the kitchen
    never prices it there when the card recalculates the draft."""
    kitchen = RoomInterventionSpec(
        measures=[StoredMeasure(name="mq", value=10, source="declared")],
        extra_items=[StoredExtraItem(sku="BAG-RIV-001", qty=3)],
        library_version="2.1.0", generated_at=utc_now(),
    )
    with _project({"bagno1": BAGNO, "cucina1": kitchen}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))
    quote = _saved_quote(mocks["saved"])
    assert {i.sku for i in quote.items if i.room_id == "cucina1"} == set()
    assert "BAG-RIV-001" in {i.sku for i in quote.items if i.room_id == "bagno1"}
    request = mocks["saved"].await_args.args[3]
    assert [m.origin for m in request.manual_work if m.room_id == "cucina1"] == ["client_request"]


async def test_the_card_offers_no_choice_of_a_package_of_another_room() -> None:
    """P0.3: a bathroom package stored on a kitchen is quoted by hand: its elements
    (sanitari, ...) are not choices of the kitchen."""
    kitchen = _spec(StoredMeasure(name="mq", value=10, source="declared"))  # ASM-BAGNO-FULL
    with _project({"bagno1": BAGNO, "cucina1": kitchen}, _draft()):
        state = await confirmation_state(PID)
    bagno_state, cucina_state = state.sections
    assert cucina_state.element_choices == []
    assert bagno_state.element_choices  # the bathroom keeps them
    update = ConfirmationUpdate.model_validate({"element_choices": [{"element": "sanitari", "action": "keep"}]})
    with _project({"bagno1": BAGNO, "cucina1": kitchen}, _draft()), pytest.raises(AppException):
        await confirm_section(PID, UID, "cucina1", update)


async def test_a_card_recalculation_keeps_the_warnings() -> None:
    floor = ClientRequest(intent="keep", element="pavimento", words="il pavimento resta")
    spec = BAGNO.model_copy(update={"client_requests": [floor], "measures": [
        *BAGNO.measures, StoredMeasure(name="mq_pareti", value=20, source="declared"),
    ]})
    with _project({"bagno1": spec}, status=_draft()) as mocks:
        await confirmation_service.confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    [warning] = [w for w in mocks["saved"].await_args.args[3].ai_warnings if w.kind == "constraint_violated"]
    assert warning.room_id == "bagno1"
    assert "«il pavimento resta»" in warning.message and "DEM-002 (8 mq)" in warning.message


async def test_the_floor_check_survives_a_card_confirmation() -> None:
    site = SiteDetails(floor_number=4, second_floor=3, floors_to_check=True)
    with _project({"bagno1": BAGNO}, status=_draft()) as mocks, \
         patch.object(confirmation_service, "gather_dossier_inputs",
                      AsyncMock(return_value=DossierInputs(site=site))):
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    checks = [w.message for w in mocks["saved"].await_args.args[3].ai_warnings if w.kind == "site_check"]
    assert checks == ["Il cliente ha indicato 4° piano e 3° piano: casa su due piani o correzione, da verificare"]


# ── The drain the client does not want moved (S4.3) ───────────────────────────

DRAINS = ClientRequest(intent="do_not_touch", element="scarichi", words="non spostate gli scarichi")
MOVED_DRAIN = "IMP-ID-003"
WITH_DRAIN = BAGNO.model_copy(update={"extra_items": [StoredExtraItem(sku=MOVED_DRAIN, qty=1)]})


def _quote_with(*skus: str) -> CurrentQuote:
    items = [QuoteItem(sku=s, description=s, unit="cad", qty=1, unit_price=100, total=100, room_id="bagno1") for s in skus]
    return CurrentQuote(items=items, rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno")], manual_work=[], version=1)


async def _drain_after_the_card(
    spec: RoomInterventionSpec, current: CurrentQuote | None, status: QuoteStatusView | None = None
) -> tuple[bool, list[str]]:
    """Whether the recalculated draft moves the drain, and what it says about the limit."""
    with _project({"bagno1": spec}, status, current=current) as mocks:
        result = await confirm_section(PID, UID, "bagno1", _measure("mq", 8))
    assert result.recalculated
    _db, _pid, quote, request = mocks["saved"].await_args.args
    assert mocks["stored"]["bagno1"].extra_items == WITH_DRAIN.extra_items  # the spec keeps it
    kinds = [w.kind for w in request.ai_warnings if w.kind.startswith("constraint")]
    return any(i.sku == MOVED_DRAIN for i in quote.items), kinds


async def test_a_limit_added_after_the_quote_keeps_the_quoted_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limit joins the stored spec, whose drain nobody marked as quoted: the quote tells."""
    store = MagicMock()
    written: list[RoomInterventionSpec] = []
    store.update = AsyncMock(side_effect=lambda _pid, _key, change: written.append(change(WITH_DRAIN)))
    monkeypatch.setattr(quote_tools, "get_spec_store", lambda: store)
    await quote_tools._save_constraints(PID, "bagno1", [DRAINS])

    [limited] = written
    assert not limited.extra_items[0].kept
    assert await _drain_after_the_card(limited, _quote_with(MOVED_DRAIN), _draft()) == (True, ["constraint_violated"])


async def test_the_drain_stays_out_after_a_card_recalculation() -> None:
    limited = WITH_DRAIN.model_copy(update={"client_requests": [DRAINS]})
    assert await _drain_after_the_card(limited, _quote_with("DEM-002"), _draft()) == (False, ["constraint_applied"])
    assert await _drain_after_the_card(limited, None) == (False, ["constraint_applied"])  # the first draft


async def test_a_quote_the_card_cannot_read_keeps_the_drain() -> None:
    limited = WITH_DRAIN.model_copy(update={"client_requests": [DRAINS]})
    assert await _drain_after_the_card(limited, None, _draft()) == (True, ["constraint_violated"])


# ── The lines the technician edited stay in the draft ─────────────────────────

BATH_AT_8_MQ = _measure("mq", 8)


async def _recalculated(
    update: ConfirmationUpdate, items: list[QuoteItem] | None = None, *,
    specs: dict[str, RoomInterventionSpec] | None = None, rooms: list[RoomSchema] | None = None,
) -> tuple[Any, list[str]]:
    """The draft after the client confirms the bathroom, from a quote with `items` (None: no
    quote yet), and what it says about the lines the technician edited."""
    current = CurrentQuote(items=items, rooms=[], manual_work=[], version=1) if items is not None else None
    with _project(specs or {"bagno1": BAGNO}, _draft(), current=current, rooms=rooms) as mocks:
        result = await confirm_section(PID, UID, "bagno1", update)
    assert result.recalculated
    _db, _pid, quote, request = mocks["saved"].await_args.args
    return quote, [w.message for w in request.ai_warnings if "riga modificata da SYD" in w.message]


async def _quoted_bath() -> list[QuoteItem]:
    quote, _ = await _recalculated(_measure("mq", 6))
    return quote.items


def _edited(item: QuoteItem, **changes: Any) -> QuoteItem:
    """`item` as `normalise_items` stores it once the technician changes it."""
    line = item.model_copy(update={**changes, "manual_override": True})
    return line.model_copy(update={"total": line_total(line.qty, line.unit_price)})


def _with_edit(items: list[QuoteItem], sku: str, **changes: Any) -> list[QuoteItem]:
    assert any(i.sku == sku for i in items)
    return [_edited(i, **changes) if i.sku == sku else i for i in items]


def _lines_of(quote: Any, sku: str) -> list[tuple[float, float, bool]]:
    return [(i.qty, i.unit_price, i.manual_override) for i in quote.items if i.sku == sku]


async def test_confirm_keeps_the_lines_the_team_edited() -> None:
    """The technician added a line and changed a price; the client then confirms a measure."""
    items = _with_edit(await _quoted_bath(), "BAG-RIV-001", unit_price=45.0)
    added = _edited(items[0], sku="TEAM-1", description="Nicchia", qty=1, unit_price=300.0)
    quote, _ = await _recalculated(BATH_AT_8_MQ, [*items, added])

    assert _lines_of(quote, "TEAM-1") == [(1, 300.0, True)]
    assert _lines_of(quote, "BAG-RIV-001") == [(20.58, 45.0, True)]
    assert _lines_of(quote, "DEM-002") == [(8, 25.0, False)]  # the others follow the new measure
    # 5791.25 computed, less 23.75 x 50 of listed tiles, plus the two lines of the technician.
    assert quote.financials.subtotal == Decimal("5829.85")
    assert sum(r.room_subtotal for r in quote.rooms) == quote.financials.subtotal
    assert quote.estimate.low < quote.financials.grand_total < quote.estimate.high


async def test_confirming_twice_keeps_one_team_line() -> None:
    items = _with_edit(await _quoted_bath(), "BAG-RIV-001", unit_price=45.0)
    first, _ = await _recalculated(BATH_AT_8_MQ, items)
    second, _ = await _recalculated(BATH_AT_8_MQ, first.items)

    assert _lines_of(second, "BAG-RIV-001") == [(20.58, 45.0, True)]
    assert second.items == first.items and second.financials == first.financials


async def test_a_team_line_beside_a_computed_one_keeps_both() -> None:
    items = await _quoted_bath()
    fitting = next(i for i in items if i.sku == "BAG-POSA-001")
    quote, _ = await _recalculated(_measure("mq", 6), [*items, _edited(fitting, unit_price=77.0)])

    assert _lines_of(quote, "BAG-POSA-001") == [(1, 650.0, False), (1, 77.0, True)]
    assert quote.financials.subtotal == Decimal("5347.10")


async def test_after_a_clear_the_rooms_left_keep_the_team_lines() -> None:
    items = _with_edit(await _quoted_bath(), "BAG-RIV-001", unit_price=45.0)
    current = CurrentQuote(items=items, rooms=[], manual_work=[], version=1)
    with _project({"bagno1": BAGNO}, _draft(), current=current) as mocks:  # "cucina1" cleared
        assert await confirmation_service.recalculate_after_clear(PID, UID) is True

    assert _lines_of(_saved_quote(mocks["saved"]), "BAG-RIV-001") == [(20.58, 45.0, True)]


async def test_a_new_measure_flags_the_line_the_team_edited() -> None:
    items = _with_edit(await _quoted_bath(), "BAG-RIV-001", unit_price=45.0)
    _, unchanged = await _recalculated(_measure("mq", 6), items)
    quote, checks = await _recalculated(BATH_AT_8_MQ, items)
    _, again = await _recalculated(BATH_AT_8_MQ, quote.items)

    assert unchanged == []  # only the price differs: nothing new to check
    assert checks == again == [team_line_note("BAG-RIV-001")]


async def test_a_kept_element_flags_the_line_the_team_edited() -> None:
    """The client keeps the sanitary ware whose fitting the technician had repriced: the line stays,
    to check."""
    items = _with_edit(await _quoted_bath(), "BAG-POSA-001", unit_price=700.0)
    keep = ConfirmationUpdate.model_validate({"element_choices": [{"element": "sanitari", "action": "keep"}]})
    quote, checks = await _recalculated(keep, items)

    assert _lines_of(quote, "BAG-POSA-001") == [(1, 700.0, True)]
    assert _lines_of(quote, "DEM-009") == [(1, 100.0, False)]  # kept, but the walls come down
    assert quote.financials.subtotal == Decimal("5420.10")
    assert checks == [team_line_note("BAG-POSA-001")]


async def test_a_cleared_room_loses_the_team_lines_too() -> None:
    """D7: what the client cleared leaves the draft, whoever wrote it."""
    items = await _quoted_bath()
    in_the_kitchen = _edited(items[0], sku="TEAM-1", room_id="cucina1")
    cleared = ROOMS[2].model_copy(update={"cleared_at": utc_now()})
    quote, _ = await _recalculated(
        _measure("mq", 6), [*items, in_the_kitchen], rooms=[ROOMS[0], ROOMS[1], cleared]
    )
    assert quote.items == items


async def test_without_team_lines_the_draft_is_the_same() -> None:
    """The quote it replaces changes nothing when the technician edited none of its lines."""
    first, _ = await _recalculated(BATH_AT_8_MQ)
    quote, checks = await _recalculated(BATH_AT_8_MQ, await _quoted_bath())

    assert (quote.items, quote.rooms, quote.financials, quote.estimate) == (
        first.items, first.rooms, first.financials, first.estimate)
    assert quote.financials.subtotal == Decimal("5791.25") and checks == []


@pytest.mark.parametrize("deleted", [False, True], ids=["changed", "deleted"])
async def test_a_line_taken_out_of_the_quote_meanwhile_does_not_come_back(deleted: bool) -> None:
    """The chat took the technician's line out (or the quote was deleted) after the card had read
    the quote: the draft computed from the old one is not saved, it is computed again."""
    items = await _quoted_bath()
    before = CurrentQuote(items=[*items, _edited(items[0], sku="TEAM-1")], rooms=[], manual_work=[], version=1)
    after = None if deleted else CurrentQuote(items=items, rooms=[], manual_work=[], version=2)
    status = None if deleted else replace(_draft(), version=2)
    with _project({"bagno1": BAGNO}, _draft()) as mocks, \
         patch.object(confirmation_service, "read_current_quote", AsyncMock(side_effect=[before, after, after])):
        mocks["meanwhile"] = [lambda: mocks.update(status_in_transaction=status)]
        result = await confirm_section(PID, UID, "bagno1", BATH_AT_8_MQ)

    assert result.recalculated and mocks["saved"].await_count == 2
    assert _lines_of(_saved_quote(mocks["saved"]), "TEAM-1") == []


# ── Lines the technician took out: a confirmation does not bring them back ───

KITCHEN = _spec(PENSILI, StoredMeasure(name="mq", value=12, source="declared"), package="ASM-CUCINA-FULL")
HOME = {"bagno1": BAGNO, "cucina1": KITCHEN}


async def _confirmed_home(
    section_key: str, update: ConfirmationUpdate, current: CurrentQuote | None = None,
    specs: dict[str, RoomInterventionSpec] | None = None,
) -> Any:
    """The draft of bathroom and kitchen after a confirmation, replacing `current`."""
    with _project(specs or HOME, _draft(), current=current) as mocks:
        assert (await confirm_section(PID, UID, section_key, update)).recalculated
    return _saved_quote(mocks["saved"])


def _edited_home(items: list[QuoteItem], had: list[QuoteItem]) -> CurrentQuote:
    """The quote with `items` after the technician's edits of one that had `had`."""
    left = {(i.room_id, i.sku) for i in items}
    return CurrentQuote(
        items=items, rooms=[], manual_work=[], version=1,
        taken_out={(i.room_id, i.sku): utc_now() for i in had if (i.room_id, i.sku) not in left},
    )


@pytest.mark.parametrize(("section_key", "mq"), [("cucina1", 12), ("bagno1", 8)], ids=["other-room", "same-room"])
async def test_confirm_leaves_out_the_lines_the_team_took_out(section_key: str, mq: float) -> None:
    items = (await _confirmed_home("cucina1", _measure("mq", 12))).items
    whole = await _confirmed_home(section_key, _measure("mq", mq), _edited_home(items, items))
    tiles = sum(i.total for i in whole.items if i.sku == "BAG-RIV-001")
    quote = await _confirmed_home(
        section_key, _measure("mq", mq), _edited_home([i for i in items if i.sku != "BAG-RIV-001"], items)
    )

    assert tiles > 0 and quote.items == [i for i in whole.items if i.sku != "BAG-RIV-001"]
    assert quote.financials.subtotal == whole.financials.subtotal - tiles
    assert sum(r.room_subtotal for r in quote.rooms) == quote.financials.subtotal


async def test_confirm_counts_once_a_line_the_team_moved() -> None:
    items = (await _confirmed_home("cucina1", _measure("mq", 12))).items
    moved = [_edited(i, room_id="cucina1") if (i.room_id, i.sku) == ("bagno1", "PAV-004") else i for i in items]
    quote = await _confirmed_home("cucina1", _measure("mq", 12), _edited_home(moved, items))

    assert quote.financials.subtotal == sum(i.total for i in items)
    assert [i.room_id for i in quote.items if i.sku == "PAV-004"] == ["cucina1", "cucina1"]


async def test_a_quote_of_team_lines_only_is_recalculated_too() -> None:
    """The technician replaced every line: a confirmation still renews the draft's checks and specs."""
    items = await _quoted_bath()
    team = _edited(items[0], sku="TEAM-1", description="Bagno a corpo", unit_price=5000.0)
    quote = await _confirmed_home(
        "bagno1", BATH_AT_8_MQ, _edited_home([team], items), specs={"bagno1": BAGNO}
    )
    assert quote.items == [team]


# ── A chat without rooms: the team's lines (26 Dec 2026) ─────────────────────


async def _chat_draft() -> list[QuoteItem]:
    with _project({CHAT_SPEC_KEY: BAGNO}, None) as mocks:
        await confirm_section(PID, UID, CHAT_SPEC_KEY, _measure("mq", 6))
    return _saved_quote(mocks["saved"]).items


def _edited(item: QuoteItem, **change: Any) -> QuoteItem:
    line = item.model_copy(update={**change, "manual_override": True})
    return line.model_copy(update={"total": line_total(line.qty, line.unit_price)})


def _team_edit(items: list[QuoteItem], case: str) -> CurrentQuote:
    sku = "BAG-RIV-001"
    line = next(i for i in items if i.sku == sku)
    taken_out = {}
    if case == "removed":
        items = [i for i in items if i.sku != sku]
        taken_out = {(None, sku): utc_now() + timedelta(seconds=1)}
    elif case == "added":
        items = [*items, _edited(line, sku="CUC-TOP-002", qty=2, unit_price=150)]
    else:
        change = {"quantity": {"qty": 30}, "price": {"unit_price": 80}, "both": {"qty": 30, "unit_price": 80}}[case]
        items = [_edited(i, **change) if i.sku == sku else i for i in items]
    return CurrentQuote(items=items, rooms=[], manual_work=[], version=1, taken_out=taken_out)


@pytest.mark.parametrize("case", ["quantity", "price", "both", "added", "removed"])
async def test_the_card_of_a_chat_without_rooms_keeps_the_team_s_lines(case: str) -> None:
    current = _team_edit(await _chat_draft(), case)
    with _project({CHAT_SPEC_KEY: BAGNO}, _draft(), current=current) as mocks:
        await confirm_section(PID, UID, CHAT_SPEC_KEY, _measure("mq", 6))

    quote = _saved_quote(mocks["saved"])
    assert sorted((i.sku, i.qty, i.total) for i in quote.items) == sorted((i.sku, i.qty, i.total) for i in current.items)


async def test_the_card_of_a_chat_without_rooms_tells_the_team_an_element_is_kept() -> None:
    items = [_edited(i, qty=30) if i.sku == "PAV-001" else i for i in await _chat_draft()]
    current = CurrentQuote(items=items, rooms=[], manual_work=[], version=1)
    keep = ConfirmationUpdate.model_validate({"element_choices": [{"element": "pavimento", "action": "keep"}]})
    with _project({CHAT_SPEC_KEY: BAGNO}, _draft(), current=current) as mocks:
        await confirm_section(PID, UID, CHAT_SPEC_KEY, keep)

    assert next(i.qty for i in _saved_quote(mocks["saved"]).items if i.sku == "PAV-001") == 30
    notes = [w.message for w in mocks["saved"].await_args.args[3].ai_warnings]
    assert notes.count(team_line_note("PAV-001")) == 1


async def test_a_full_clear_of_a_chat_without_rooms_leaves_a_draft_without_lines() -> None:
    current = _team_edit(await _chat_draft(), "added")
    with _project({}, _draft(), current=current) as mocks:
        assert await recalculate_after_clear(PID, UID)
    assert _saved_quote(mocks["saved"]).items == []


async def test_a_room_quoted_only_by_hand_is_recalculated() -> None:
    """A draft with only works by hand keeps them up to date too (L4, A4): a bathroom package
    in the kitchen is quoted by hand."""
    with _project({"cucina1": BAGNO}, _draft()) as mocks:
        result = await confirm_section(PID, UID, "cucina1", _measure("mq", 8))

    assert result.recalculated
    request = mocks["saved"].await_args.args[3]
    assert [m.room_id for m in request.manual_work] == ["cucina1"]
    assert _saved_quote(mocks["saved"]).items == []


# ── Windows (L5) ──────────────────────────────────────────────────────────────

_TWO_WINDOWS = {"kind": "finestra", "count": 2, "width_m": 1.2, "height_m": 1.4, "opening": "battente"}


def _with_windows(*rows: StoredWindow, package: str = "ASM-INFISSI") -> RoomInterventionSpec:
    return _spec(package=package).model_copy(update={"windows": list(rows)})


def _stored_window(**fields: Any) -> StoredWindow:
    return StoredWindow.model_validate(
        {**_TWO_WINDOWS, "size_source": "declared", "count_source": "declared", **fields}
    )


def _rows(*rows: dict[str, Any]) -> ConfirmationUpdate:
    return ConfirmationUpdate.model_validate({"windows": list(rows)})


async def test_windows_are_shown_and_never_pending() -> None:
    unsized = _stored_window(width_m=None, height_m=None, size_source="reserve", opening=None)
    with _project({"bagno1": _with_windows(_stored_window(), unsized)}, _draft()):
        [section] = (await confirmation_state(PID)).sections

    assert section.pending is False and section.measures == []
    assert section.windows == [
        WindowState(kind="finestra", count=2, width_m=1.2, height_m=1.4, opening="battente", source="declared"),
        WindowState(kind="finestra", count=2, width_m=None, height_m=None, opening=None, source="reserve"),
    ]


async def test_a_package_with_no_stored_rows_shows_the_reserve_one() -> None:
    with _project({"bagno1": _with_windows()}, _draft()):
        [section] = (await confirmation_state(PID)).sections

    assert [(w.count, w.width_m, w.source) for w in section.windows] == [(1, None, "reserve")]


async def test_a_section_without_the_window_package_shows_no_rows() -> None:
    """The rows stay on the spec (the package was dropped): the card has nothing to change."""
    with _project({"bagno1": _with_windows(_stored_window(), package="ASM-BAGNO-FULL")}, _draft()):
        [section] = (await confirmation_state(PID)).sections

    assert section.windows == []


async def test_confirmed_windows_recalculate_without_the_model() -> None:
    """2 → 3 windows and back: 3.36 → 5.04 → 3.36 m2 of INF-FIN-003."""
    with _project({"bagno1": _with_windows(_stored_window())}, _draft()) as mocks:
        lines: list[float] = []
        for count in (3, 2):
            result = await confirm_section(PID, UID, "bagno1", _rows({**_TWO_WINDOWS, "count": count}))
            assert result.recalculated
            [line] = [i for i in _saved_quote(mocks["saved"]).items if i.sku == "INF-FIN-003"]
            lines.append(line.qty)
            assert [w.count for w in result.state.sections[0].windows] == [count]

    assert lines == [5.04, 3.36]
    [row] = mocks["stored"]["bagno1"].windows
    assert (row.size_source, row.count_source) == ("declared", "confirmed")


async def test_the_client_sets_the_opening_on_the_card() -> None:
    with _project({"bagno1": _with_windows(_stored_window(opening=None))}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _rows({**_TWO_WINDOWS, "opening": None}))
        before = [w.message for w in mocks["saved"].await_args.args[3].ai_warnings]
        await confirm_section(PID, UID, "bagno1", _rows(_TWO_WINDOWS))
        after = [w.message for w in mocks["saved"].await_args.args[3].ai_warnings]

    assert any("Apertura delle finestre non indicata" in m for m in before)
    assert not any("Apertura" in m for m in after)


async def test_windows_without_the_window_package_are_rejected() -> None:
    with _project({"bagno1": BAGNO}, _draft()) as mocks, pytest.raises(AppException) as error:
        await confirm_section(PID, UID, "bagno1", _rows(_TWO_WINDOWS))

    assert error.value.status_code == 422
    mocks["store"].update.assert_not_awaited()


_DOOR = {"kind": "porta_finestra", "count": 1, "width_m": None, "height_m": None, "opening": None}


def _saving(rows: list[dict[str, Any]], shown: list[dict[str, Any]]) -> ConfirmationUpdate:
    return ConfirmationUpdate.model_validate({"windows": rows, "windows_before": shown})


def _as_sent(windows: list[WindowState]) -> list[dict[str, Any]]:
    """The rows as the card sends them back: what it shows, without the source."""
    return [window.model_dump(exclude={"source"}) for window in windows]


async def test_a_row_the_chat_saved_meanwhile_is_not_erased_by_the_card() -> None:
    added = _with_windows(_stored_window(), _stored_window(**_DOOR))
    with _project({"bagno1": _with_windows(_stored_window())}, _draft()) as mocks:
        mocks["before_spec_write"].append(lambda: mocks["stored"].update(bagno1=added))
        with pytest.raises(AppException) as error:
            await confirm_section(
                PID, UID, "bagno1", _saving([{**_TWO_WINDOWS, "count": 3}], [_TWO_WINDOWS])
            )

    assert (error.value.status_code, error.value.error_code) == (409, "WINDOWS_CHANGED")
    assert mocks["stored"]["bagno1"] == added
    mocks["saved"].assert_not_awaited()


async def test_a_card_whose_window_package_is_gone_writes_nothing() -> None:
    with _project({"bagno1": _with_windows(_stored_window())}, _draft()) as mocks:
        mocks["before_spec_write"].append(lambda: mocks["stored"].update(bagno1=BAGNO))
        with pytest.raises(AppException) as error:
            await confirm_section(PID, UID, "bagno1", _saving([_TWO_WINDOWS], [{**_TWO_WINDOWS, "count": 1}]))

    assert error.value.error_code == "WINDOWS_CHANGED"
    assert mocks["stored"]["bagno1"] == BAGNO


async def test_the_same_send_twice_is_no_conflict() -> None:
    """The reply got lost: the card still shows the old rows and sends the same new ones."""
    update = _saving([{**_TWO_WINDOWS, "count": 3}], [_TWO_WINDOWS])
    with _project({"bagno1": _with_windows(_stored_window())}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", update)
        await confirm_section(PID, UID, "bagno1", update)

    assert [row.count for row in mocks["stored"]["bagno1"].windows] == [3]


async def test_two_saves_in_a_row_from_the_card_are_no_conflict() -> None:
    with _project({"bagno1": _with_windows(_stored_window())}, _draft()) as mocks:
        [section] = (await confirmation_state(PID)).sections
        first = await confirm_section(
            PID, UID, "bagno1", _saving([{**_TWO_WINDOWS, "count": 3}], _as_sent(section.windows))
        )
        await confirm_section(
            PID, UID, "bagno1",
            _saving([{**_TWO_WINDOWS, "count": 3}, _DOOR], _as_sent(first.state.sections[0].windows)),
        )

    assert [row.count for row in mocks["stored"]["bagno1"].windows] == [3, 1]


async def test_the_reserve_row_the_card_showed_is_not_a_change() -> None:
    """A spec with no rows: the card shows the one the code computes, not the stored list."""
    with _project({"bagno1": _with_windows()}, _draft()) as mocks:
        [section] = (await confirmation_state(PID)).sections
        await confirm_section(PID, UID, "bagno1", _saving([_TWO_WINDOWS], _as_sent(section.windows)))

    assert [row.count for row in mocks["stored"]["bagno1"].windows] == [2]


async def test_rows_that_only_moved_or_changed_source_are_no_conflict() -> None:
    door = _stored_window(**_DOOR, size_source="reserve")
    stored = _with_windows(_stored_window(size_source="photo", count_source="confirmed"), door)
    with _project({"bagno1": stored}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _saving([_TWO_WINDOWS], [_DOOR, _TWO_WINDOWS]))

    assert [row.kind for row in mocks["stored"]["bagno1"].windows] == ["finestra"]


async def test_an_older_site_that_sends_no_shown_rows_saves_as_before() -> None:
    added = _with_windows(_stored_window(), _stored_window(**_DOOR))
    with _project({"bagno1": added}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _rows(_TWO_WINDOWS))

    assert len(mocks["stored"]["bagno1"].windows) == 1


async def test_a_card_older_than_the_removal_of_the_windows_is_told_they_changed() -> None:
    """The chat dropped the window package before the card's save: its rows are not today's."""
    with _project({"bagno1": BAGNO}, _draft()) as mocks, pytest.raises(AppException) as error:
        await confirm_section(PID, UID, "bagno1", _saving([_TWO_WINDOWS], [_TWO_WINDOWS]))

    assert (error.value.status_code, error.value.error_code) == (409, "WINDOWS_CHANGED")
    assert mocks["stored"]["bagno1"] == BAGNO


# ── The choices of a package (L5, PR 5) ──────────────────────────────────────

FLOOR = _spec(StoredMeasure(name="mq", value=10, source="declared"), package="ASM-PAVIMENTO")


def _chosen(option: str, choice: str = "posa_pavimento", assembly_id: str = "ASM-PAVIMENTO") -> ConfirmationUpdate:
    return ConfirmationUpdate.model_validate(
        {"package_choices": [{"assembly_id": assembly_id, "choice": choice, "option": option}]}
    )


def _floor_lines(saved: AsyncMock) -> dict[str, float]:
    """Every line of the quote: the one room's, and its container in "Generale"."""
    return {i.sku: i.qty for i in _saved_quote(saved).items}


def _debris_share(spec: RoomInterventionSpec) -> Decimal | None:
    """The room's share of a container; the quote takes the debris away in whole trips."""
    library = load_library()
    assert library is not None
    lines = expand_stored_spec(spec, library, price_book_units(), room_type="bagno").lines
    return next((line.qty for line in lines if line.sku == "SMAL-001"), None)


def _defaults(saved: AsyncMock) -> list[str]:
    return [w.message for w in saved.await_args.args[3].ai_warnings if w.kind == "choice_defaulted"]


async def test_the_card_asks_to_demolish_or_lay_over() -> None:
    with _project({"bagno1": FLOOR}, _draft()):
        [section] = (await confirmation_state(PID)).sections

    assert [c.choice for c in section.package_choices] == ["posa_pavimento", "materiale_pavimento"]
    laying = section.package_choices[0]
    assert (laying.assembly_id, laying.label) == ("ASM-PAVIMENTO", "Posa del pavimento")
    assert [(o.option, o.label) for o in laying.options] == [
        ("togliere", "Togliere il vecchio"), ("sopra", "Posare sopra")
    ]


async def test_an_unanswered_choice_uses_the_default_and_warns() -> None:
    with _project({"bagno1": FLOOR}, _draft()) as mocks:
        result = await confirm_section(PID, UID, "bagno1", _measure("mq", 10))

    [section] = result.state.sections
    assert not section.pending
    laying = section.package_choices[0]
    assert (laying.option, laying.confirmed, laying.defaulted) == ("togliere", False, True)
    assert any("va demolito" in message for message in _defaults(mocks["saved"]))


async def test_a_confirmed_choice_recalculates_without_the_model() -> None:
    with _project({"bagno1": FLOOR}, _draft()) as mocks:
        over = await confirm_section(PID, UID, "bagno1", _chosen("sopra"))
        lines = _floor_lines(mocks["saved"])
        assert {"DEM-002", "PAV-004", "SMAL-001", "SMAL-003"}.isdisjoint(lines) and lines["PAV-001"] == 10
        stored = mocks["stored"]["bagno1"]
        assert _debris_share(stored) is None
        assert stored.package_choices == [
            StoredPackageChoice(assembly_id="ASM-PAVIMENTO", choice="posa_pavimento", option="sopra")
        ]
        assert stored.packages[0].conditions == ["if_sopra_esistente"]
        laying = over.state.sections[0].package_choices[0]
        assert (laying.option, laying.confirmed, laying.defaulted) == ("sopra", True, False)

        await confirm_section(PID, UID, "bagno1", _chosen("togliere"))

    lines = _floor_lines(mocks["saved"])
    assert (lines["DEM-002"], lines["PAV-004"], lines["SMAL-003"]) == (10, 10, 2)
    assert _debris_share(mocks["stored"]["bagno1"]) == Decimal("0.57")
    assert [c.option for c in mocks["stored"]["bagno1"].package_choices] == ["togliere"]


async def test_confirming_the_default_drops_its_warning() -> None:
    with _project({"bagno1": FLOOR}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _chosen("togliere"))

    assert not any("va demolito" in message for message in _defaults(mocks["saved"]))
    assert _floor_lines(mocks["saved"])["DEM-002"] == 10


@pytest.mark.parametrize("update", [
    pytest.param(_chosen("sopra", assembly_id="ASM-CUCINA-FULL"), id="package-not-in-the-section"),
    pytest.param(_chosen("marmo", choice="materiale_pavimento"), id="unknown-option"),
    pytest.param(_chosen("gres", choice="caldaia"), id="unknown-choice"),
])
async def test_an_option_of_another_package_is_rejected(update: ConfirmationUpdate) -> None:
    with _project({"bagno1": FLOOR}, _draft()) as mocks, pytest.raises(AppException) as error:
        await confirm_section(PID, UID, "bagno1", update)

    assert (error.value.status_code, error.value.error_code) == (422, "CONFIRMATION_INVALID")
    mocks["store"].update.assert_not_awaited()
    mocks["saved"].assert_not_awaited()


# ── Site debris of "Generale" after a recalculation from the card (30 Dec 2026) ──

HOUSE = [ROOMS[0], _room("salotto1", "Salotto", "soggiorno"), _room("camera1", "Camera", "camera")]
LIVING_FLOOR = _spec(
    StoredMeasure(name="mq", value=20, source="declared"),
    StoredMeasure(name="ml_perimetro", value=18, source="declared"),
    package="ASM-PAVIMENTO",
)
LAID_OVER = LIVING_FLOOR.model_copy(update={
    "packages": [StoredPackage(assembly_id="ASM-PAVIMENTO", conditions=["if_sopra_esistente"])],
})
_DEBRIS = [("SMAL-001", Decimal("380.00")), ("SMAL-003", Decimal("160.00"))]


async def _floor_chosen(
    option: str, current: CurrentQuote | None = None, specs: dict[str, RoomInterventionSpec] | None = None
) -> Any:
    """The draft after the client picks on the card how the living room's floor is laid."""
    with _project(specs or {"salotto1": LIVING_FLOOR}, _draft(), current=current, rooms=HOUSE) as mocks:
        assert (await confirm_section(PID, UID, "salotto1", _chosen(option))).recalculated
    return _saved_quote(mocks["saved"])


def _as_current(quote: Any) -> CurrentQuote:
    return CurrentQuote(items=quote.items, rooms=quote.rooms, manual_work=[], version=1)


def _site_lines(quote: Any) -> list[tuple[str, Decimal]]:
    return sorted((i.sku, i.total) for i in quote.items if i.room_id == DEFAULT_ROOM_ID)


async def test_laying_over_from_the_card_takes_the_site_debris_out() -> None:
    removed = await _floor_chosen("togliere")
    assert _site_lines(removed) == _DEBRIS and removed.financials.grand_total == Decimal("3474.56")

    over = await _floor_chosen("sopra", _as_current(removed))

    assert _site_lines(over) == [] and over.financials.grand_total == Decimal("1351.76")
    assert [r.room_id for r in over.rooms] == ["salotto1"]
    back = await _floor_chosen("togliere", _as_current(over))
    assert _site_lines(back) == _DEBRIS and back.financials.grand_total == Decimal("3474.56")


async def test_the_team_s_lines_of_generale_stay_when_the_debris_goes() -> None:
    removed = await _floor_chosen("togliere")
    items = [_edited(i, unit_price=400.0) if i.sku == "SMAL-001" else i for i in removed.items]
    added = _edited(items[0], sku="TEAM-1", room_id=DEFAULT_ROOM_ID, qty=1, unit_price=50.0)
    current = CurrentQuote(items=[*items, added], rooms=removed.rooms, manual_work=[], version=1)

    over = await _floor_chosen("sopra", current)

    assert _site_lines(over) == [("SMAL-001", Decimal("400.00")), ("TEAM-1", Decimal("50.00"))]


async def test_a_room_without_a_spec_keeps_its_lines_beside_the_recalculated_one() -> None:
    """Nobody can tell which share of "Generale" is that room's: it stays as it is, as from the chat."""
    removed = await _floor_chosen("togliere")
    current = CurrentQuote(
        items=[*removed.items, _old_line("OLD-CAM", "camera1")],
        rooms=[*removed.rooms, QuoteRoom(room_id="camera1", room_label="Camera", room_type="camera")],
        manual_work=[], version=1,
    )

    over = await _floor_chosen("sopra", current)

    assert [i.sku for i in over.items if i.room_id == "camera1"] == ["OLD-CAM"]
    assert _site_lines(over) == _DEBRIS


async def test_after_a_clear_the_cleared_room_s_debris_goes() -> None:
    both = {"salotto1": LIVING_FLOOR, "camera1": LAID_OVER}
    with _project(both, _draft(), rooms=HOUSE) as mocks:
        assert await recalculate_after_clear(PID, UID)
    before = _saved_quote(mocks["saved"])
    assert _site_lines(before) == _DEBRIS
    cleared = [HOUSE[0], HOUSE[1].model_copy(update={"cleared_at": utc_now()}), HOUSE[2]]

    with _project({"camera1": LAID_OVER}, _draft(), current=_as_current(before), rooms=cleared) as mocks:
        assert await recalculate_after_clear(PID, UID)

    quote = _saved_quote(mocks["saved"])
    assert {i.room_id for i in quote.items} == {"camera1"}


@pytest.mark.parametrize("option", ["togliere", "sopra"])
async def test_confirming_the_same_works_again_keeps_the_totals(option: str) -> None:
    both = {"salotto1": LIVING_FLOOR, "camera1": LAID_OVER}
    first = await _floor_chosen(option, specs=both)
    again = await _floor_chosen(option, _as_current(first), specs=both)

    assert (again.items, again.rooms, again.financials) == (first.items, first.rooms, first.financials)


# ── «Ricomincia stanza»: only that room leaves the quote (30 Dec 2026) ───────

BEDROOM_FLOOR = _spec(
    StoredMeasure(name="mq", value=10, source="declared"),
    StoredMeasure(name="ml_perimetro", value=13, source="declared"),
    package="ASM-PAVIMENTO",
)
LIVING_CLEARED = [HOUSE[0], HOUSE[1].model_copy(update={"cleared_at": utc_now()}), HOUSE[2]]


def _by_team(sku: str, room_id: str) -> QuoteItem:
    return _old_line(sku, room_id).model_copy(update={"manual_override": True})


async def _quote_of(specs: dict[str, RoomInterventionSpec]) -> CurrentQuote:
    with _project(specs, _draft(), rooms=HOUSE) as mocks:
        assert await recalculate_after_clear(PID, UID)
    return _as_current(_saved_quote(mocks["saved"]))


async def _home_quote(*extra: QuoteItem) -> CurrentQuote:
    """Living room and bedroom quoted, with a work by hand in the bedroom."""
    current = await _quote_of({"salotto1": LIVING_FLOOR, "camera1": BEDROOM_FLOOR})
    work = ManualWorkItem(room_id="camera1", room_label="Camera", work="Nicchia", origin="client_request")
    return replace(current, items=[*current.items, *extra], manual_work=[work])


async def _restart_living(
    current: CurrentQuote, spec: RoomInterventionSpec | None = LIVING_FLOOR
) -> tuple[Any, Any]:
    """The draft and the request after the living room restarts: no room left has a spec."""
    archived = {"salotto1": spec} if spec is not None else {}
    with _project({}, _draft(), current=current, rooms=LIVING_CLEARED, archived=archived) as mocks:
        assert await recalculate_after_clear(PID, UID, restarted_room="salotto1")
    return _saved_quote(mocks["saved"]), mocks["saved"].await_args.args[3]


def _restart_checks(request: Any) -> list[Any]:
    return [w for w in request.ai_warnings if w.room_id == DEFAULT_ROOM_ID and "Salotto" in w.message]


async def test_restarting_a_room_keeps_the_other_rooms() -> None:
    current = await _home_quote(
        _by_team("TEAM-SAL", "salotto1"), _by_team("TEAM-CAM", "camera1"), _by_team("TEAM-GEN", DEFAULT_ROOM_ID),
    )
    bedroom = sorted((i.sku, i.total) for i in current.items if i.room_id == "camera1")

    quote, request = await _restart_living(current)

    assert sorted((i.sku, i.total) for i in quote.items if i.room_id == "camera1") == bedroom
    assert [m.work for m in request.manual_work] == ["Nicchia"]
    assert "salotto1" not in {i.room_id for i in quote.items} | {r.room_id for r in quote.rooms}
    assert "TEAM-GEN" in {i.sku for i in quote.items if i.room_id == DEFAULT_ROOM_ID}


async def test_restarting_a_room_takes_its_debris_out_of_generale() -> None:
    both = await _home_quote()
    bedroom_alone = await _quote_of({"camera1": BEDROOM_FLOOR})
    assert _site_lines(both) != _site_lines(bedroom_alone)  # the living room has debris of its own

    quote, request = await _restart_living(both)

    assert _site_lines(quote) == _site_lines(bedroom_alone)
    assert _restart_checks(request) == []


async def test_restarting_the_same_room_again_takes_nothing_more_out() -> None:
    once, _ = await _restart_living(await _home_quote())

    twice, _ = await _restart_living(_as_current(once))

    assert _site_lines(twice) == _site_lines(once) != []


async def test_restarting_a_room_leaves_the_debris_the_team_corrected() -> None:
    both = await _home_quote()
    items = [_edited(i, unit_price=400.0) if i.sku == "SMAL-001" else i for i in both.items]

    quote, request = await _restart_living(replace(both, items=items))

    assert _site_lines(quote) == sorted((i.sku, i.total) for i in items if i.room_id == DEFAULT_ROOM_ID)
    assert len(_restart_checks(request)) == 1


async def test_restarting_a_room_without_its_spec_keeps_generale_and_tells_the_team() -> None:
    both = await _home_quote()

    quote, request = await _restart_living(both, spec=None)

    assert _site_lines(quote) == _site_lines(both)
    [check] = _restart_checks(request)
    assert "SMAL-001" in check.skus


async def test_restarting_a_room_tells_the_team_a_project_wide_line_may_be_its_own() -> None:
    panel = LIVING_FLOOR.model_copy(update={"extra_items": [StoredExtraItem(sku="IMP-EL-002", qty=1)]})
    current = await _quote_of({"salotto1": panel, "camera1": BEDROOM_FLOOR})

    quote, request = await _restart_living(current, spec=panel)

    assert "IMP-EL-002" in {i.sku for i in quote.items if i.room_id == DEFAULT_ROOM_ID}
    [check] = _restart_checks(request)
    assert check.skus == ["IMP-EL-002"]


async def test_restarting_the_only_quoted_room_leaves_only_the_team_lines_of_generale() -> None:
    current = await _quote_of({"salotto1": LIVING_FLOOR})
    team = _by_team("TEAM-GEN", DEFAULT_ROOM_ID)

    quote, _request_ = await _restart_living(replace(current, items=[*current.items, team]))

    assert [i.sku for i in quote.items] == ["TEAM-GEN"]


async def test_a_full_clear_of_a_quote_with_rooms_still_empties_the_draft() -> None:
    current = await _home_quote(_by_team("TEAM-CAM", "camera1"))
    cleared = [r.model_copy(update={"cleared_at": utc_now()}) for r in HOUSE]
    with _project({}, _draft(), current=current, rooms=cleared) as mocks:
        assert await recalculate_after_clear(PID, UID)

    assert _saved_quote(mocks["saved"]).items == []
    assert mocks["saved"].await_args.args[3].manual_work == []


async def test_restarting_generale_keeps_the_site_lines_of_the_other_rooms() -> None:
    """"Generale" holds the site costs of every room: restarting it takes its own works out."""
    both = await _home_quote()
    own = ManualWorkItem(room_id=DEFAULT_ROOM_ID, room_label=DEFAULT_ROOM_LABEL, work="Citofono",
                         origin="client_request")
    items = [*both.items, _old_line("OLD-GEN", DEFAULT_ROOM_ID), _by_team("TEAM-GEN", DEFAULT_ROOM_ID)]
    current = replace(both, items=items, manual_work=[*both.manual_work, own])
    cleared = [HOUSE[0].model_copy(update={"cleared_at": utc_now()}), HOUSE[1], HOUSE[2]]

    with _project({}, _draft(), current=current, rooms=cleared) as mocks:
        assert await recalculate_after_clear(PID, UID, restarted_room=DEFAULT_ROOM_ID)

    quote, request = _saved_quote(mocks["saved"]), mocks["saved"].await_args.args[3]
    assert _site_lines(quote) == sorted((i.sku, i.total) for i in current.items
                                        if i.room_id == DEFAULT_ROOM_ID and i.sku != "OLD-GEN")
    assert [m.work for m in request.manual_work] == ["Nicchia"]


async def test_restarting_a_room_after_generale_keeps_the_site_lines() -> None:
    """"Generale" restarted earlier stays marked cleared: its site costs are still the rooms'."""
    both = await _home_quote()
    cleared = [HOUSE[0].model_copy(update={"cleared_at": utc_now()}), *LIVING_CLEARED[1:]]
    with _project({}, _draft(), current=both, rooms=cleared, archived={"salotto1": LIVING_FLOOR}) as mocks:
        assert await recalculate_after_clear(PID, UID, restarted_room="salotto1")

    once, _ = await _restart_living(both)
    assert _site_lines(_saved_quote(mocks["saved"])) == _site_lines(once) != []


async def test_restarting_a_room_whose_spec_is_newer_than_the_quote_keeps_generale() -> None:
    """A confirmation can store a spec the draft never got (another section misses a measure)."""
    both = await _home_quote()
    newer = LIVING_FLOOR.model_copy(update={"measures": [
        StoredMeasure(name="mq", value=30, source="confirmed"), LIVING_FLOOR.measures[1],
    ]})

    quote, request = await _restart_living(both, spec=newer)

    assert _site_lines(quote) == _site_lines(both)
    [check] = _restart_checks(request)
    assert "SMAL-001" in check.skus


async def test_restarting_a_room_saves_nothing_when_the_quote_cannot_be_read() -> None:
    """An unreadable quote is not an empty one: saving now would drop the other rooms."""
    with _project({}, _draft(), current=None, rooms=LIVING_CLEARED) as mocks:
        assert await recalculate_after_clear(PID, UID, restarted_room="salotto1") is False

    mocks["saved"].assert_not_awaited()


# ── The question about the photo (1.1-bis) ────────────────────────────────────


async def test_confirming_the_windows_closes_the_question() -> None:
    update = ConfirmationUpdate.model_validate({"windows": [{"count": 3, "kind": "finestra"}]})
    with _project({"bagno1": _with_windows(_stored_window())}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", update)

    mocks["closed"].assert_awaited_once()
    assert mocks["closed"].await_args.args[1] == PID
    assert mocks["closed"].await_args.kwargs == {"section_key": "bagno1"}


async def test_confirming_a_measure_leaves_it_open() -> None:
    with _project({"bagno1": BAGNO}, _draft()) as mocks:
        await confirm_section(PID, UID, "bagno1", _measure("mq", 8))

    mocks["closed"].assert_not_awaited()


# ── What the card waits for (1.1-bis) ─────────────────────────────────────────

_ASKED = "In Bagno vedo 3 finestre: le cambiamo tutte o una sola?"
_WAITING = StoredPhotoQuestions(
    open=[OpenPhotoQuestion(section_key="bagno1", key="bagno1:finestra:count", text=_ASKED)],
    asked=["bagno1:finestra:count"],
)
_STANDARD = _with_windows(_stored_window(count=1, size_source="declared", count_source="reserve"))
_ONE_COUNTED = "Non mi hai detto quante sono le finestre: per ora ne calcolo 1."


async def test_the_state_carries_the_open_questions() -> None:
    with _project({"bagno1": BAGNO}, _draft()) as mocks:
        mocks["questions"] = _WAITING
        state = await confirmation_state(PID)

    assert state.photo_questions == [_ASKED]


@pytest.mark.parametrize("status", [None, "pending_review"], ids=["no_draft", "with_the_team"])
async def test_an_old_question_waits_only_on_a_draft(status: str | None) -> None:
    with _project({"bagno1": BAGNO}, _draft(status) if status else None) as mocks:
        mocks["questions"] = _WAITING
        state = await confirmation_state(PID)

    assert state.photo_questions == []


async def test_the_state_says_a_standard_window_is_counted() -> None:
    with _project({"bagno1": _STANDARD}, _draft()):
        state = await confirmation_state(PID)

    assert state.window_notice == _ONE_COUNTED


async def test_a_quote_with_the_team_has_no_window_notice() -> None:
    with _project({"bagno1": _STANDARD}, _draft("pending_review")):
        state = await confirmation_state(PID)

    assert state.window_notice == ""


async def test_confirming_the_number_drops_the_notice() -> None:
    update = ConfirmationUpdate.model_validate({"windows": [_TWO_WINDOWS]})
    with _project({"bagno1": _STANDARD}, _draft()):
        result = await confirm_section(PID, UID, "bagno1", update)

    assert result.state.window_notice == ""
