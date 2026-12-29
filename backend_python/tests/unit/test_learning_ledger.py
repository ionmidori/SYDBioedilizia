"""Learning ledger entry (Phase 140 step 2): the net correction of the technician
to the AI draft, anonymous, built by a pure function that never raises."""
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import get_args

import pytest
from pydantic import ValidationError
from src.schemas.intervention_spec import ClientRequest, PrezzarioLine, RoomInterventionSpec, StoredPackage
from src.schemas.learning_ledger import LearningLedgerEntry
from src.schemas.quote import ManualWorkItem, QuoteFinancials, QuoteItem, QuoteRoom, RevisionRoomSpec
from src.services import learning_ledger as ledger
from src.services.intervention_expansion import WarningKind
from src.services.quote_carry_over import CurrentQuote
from src.services.quote_diff import diff_items
from src.services.quote_drafts import build_revision
from src.services.quoted_works import reduced_works

NOW = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)
AI_AT = NOW - timedelta(days=1)
ADMIN = "admin-a"


def _item(sku: str, qty: float = 10.0, price: float = 12.0, room_id: str | None = "bagno1") -> dict:
    return {"sku": sku, "description": sku, "unit": "mq", "qty": qty, "unit_price": price,
            "total": round(qty * price, 2), "room_id": room_id,
            "ai_reasoning": "Macerie di tutta la casa (Bagno di Mario Rossi)"}


def _ai_revision(items: list[dict], version: int = 1) -> dict:
    spec = RevisionRoomSpec(room_id="bagno1", spec=RoomInterventionSpec(
        packages=[StoredPackage(assembly_id="ASM-BAGNO-FULL")], library_version="2.0.0", generated_at=AI_AT,
    ))
    room = QuoteRoom(room_id="bagno1", room_label="Bagno di Mario Rossi", room_type="bagno", floor_mq=6.0)
    return build_revision(
        version, [QuoteItem(**i) for i in items], QuoteFinancials(), "nota interna", "ai", None, AI_AT,
        rooms=[room], specs=[spec],
    )


def _quote(items: list[dict], **overrides) -> dict:
    quote = {
        "quote_number": "PRV-2026-0001", "project_id": "session-token", "items": items,
        "reviewed_by": ADMIN,
        "admin_notes": "Il cliente paga in contanti",
        "client_snapshot": {"uid": "u1", "display_name": "Mario Rossi", "email": "m@example.com"},
        "request": {
            "address": "Via Roma 1, Milano", "summary": "Bagno",
            "manual_work": [{"work": "Smaltimento eternit", "room_id": "bagno1",
                             "room_label": "Bagno di Mario Rossi", "origin": "package"}],
            "ai_warnings": [{"kind": "missing_measure", "message": "Controlla i mq", "room_id": "bagno1",
                             "room_label": "Bagno di Mario Rossi", "skus": ["PAV-001"]}],
        },
    }
    return quote | overrides


def _build(quote: dict, ai_revision: dict, approved_version: int = 3) -> LearningLedgerEntry | None:
    return ledger.build_entry(
        quote=quote, ai_revision=ai_revision, approved_version=approved_version, now=NOW
    )


def test_write_entry_generates_a_distinct_random_doc_id_without_quote_number():
    assert not hasattr(ledger, "entry_id")
    entry = _build(_quote([_item("PIT-001")]), _ai_revision([_item("PIT-001")]))
    assert entry is not None

    written: list[tuple[tuple[str, str], dict]] = []

    class _FakeRef:
        def __init__(self, col: str, doc_id: str) -> None:
            self.path = (col, doc_id)

    class _FakeCollection:
        def __init__(self, col: str) -> None:
            self._col = col

        def document(self, doc_id: str) -> _FakeRef:
            return _FakeRef(self._col, doc_id)

    class _FakeDb:
        def collection(self, col: str) -> _FakeCollection:
            return _FakeCollection(col)

    class _FakeTx:
        def set(self, ref: _FakeRef, data: dict) -> None:
            written.append((ref.path, data))

    doc_id_1 = ledger.write_entry(_FakeTx(), _FakeDb(), entry)
    doc_id_2 = ledger.write_entry(_FakeTx(), _FakeDb(), entry)
    assert isinstance(doc_id_1, str) and len(doc_id_1) == 32
    assert doc_id_1 != doc_id_2
    assert "PRV-2026-0001" not in doc_id_1 and "PRV-2026-0001" not in doc_id_2
    assert written[0][0] == (ledger.LEARNING_LEDGER_COLLECTION, doc_id_1)
    assert written[1][0] == (ledger.LEARNING_LEDGER_COLLECTION, doc_id_2)


def test_the_entry_keeps_the_net_correction_and_the_context_of_the_draft():
    ai_items = [_item("PIT-001"), _item("PAV-001", 6.0, 40.0)]
    approved = [_item("PIT-001", 12.0), _item("DEM-001", 1.0, 150.0)]

    entry = _build(_quote(approved), _ai_revision(ai_items))

    assert entry is not None
    assert (entry.ai_version, entry.approved_version) == (1, 3)
    assert (entry.approved_at, entry.ai_created_at) == (NOW, AI_AT)
    assert entry.changes == diff_items(ai_items, approved)
    assert [i.sku for i in entry.ai_items] == ["PIT-001", "PAV-001"]
    assert [i.sku for i in entry.approved_items] == ["PIT-001", "DEM-001"]
    assert entry.ai_subtotal == Decimal("360.00") and entry.approved_subtotal == Decimal("294.00")
    assert entry.specs[0].spec.packages[0].assembly_id == "ASM-BAGNO-FULL"
    assert [(r.room_id, r.room_type, r.floor_mq) for r in entry.rooms] == [("bagno1", "bagno", 6.0)]
    assert entry.manual_work[0].work == "Smaltimento eternit"
    assert entry.ai_warnings[0].skus == ["PAV-001"]


def test_a_room_the_client_cleared_is_flagged_in_the_entry():
    """PR 3 of the card fixes (D8): the team approved lines of a room the client cleared from the chat."""
    entry = ledger.build_entry(
        quote=_quote([_item("PIT-001")]), ai_revision=_ai_revision([_item("PIT-001")]),
        approved_version=3, now=NOW, archived_room_ids={"bagno1"},
    )
    assert entry is not None and [r.archived_by_client for r in entry.rooms] == [True]
    assert [r.archived_by_client for r in _build(_quote([_item("PIT-001")]), _ai_revision([_item("PIT-001")])).rooms] == [False]


def test_an_approval_without_edits_has_no_changes():
    items = [_item("PIT-001")]
    entry = _build(_quote(items), _ai_revision(items), approved_version=1)
    assert entry is not None and entry.changes == []


def _keys(node: object) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in _keys(v)}
    if isinstance(node, list):
        return {k for v in node for k in _keys(v)}
    return set()


def test_ledger_entry_has_no_client_or_quote_identifiers():
    spec_with_free_text = RevisionRoomSpec(
        room_id="bagno1",
        spec=RoomInterventionSpec(
            packages=[StoredPackage(assembly_id="ASM-BAGNO-FULL")],
            unmapped_work_requests=["Spostare citofono di Mario Rossi"],
            library_version="2.0.0",
            generated_at=AI_AT,
        ),
    )
    ai_rev = _ai_revision([_item("PIT-001")]) | {"specs": [spec_with_free_text]}
    quote = _quote([_item("PIT-001")])
    quote["request"]["manual_work"].append({
        "work": "Spostare citofono di Mario Rossi",
        "room_id": "bagno1",
        "room_label": "Bagno di Mario Rossi",
        "origin": "client_request",
    })

    entry = _build(quote, ai_rev)
    assert entry is not None
    dumped = entry.model_dump()

    assert not _keys(dumped) & {
        "quote_number", "approved_by", "project_id", "client_snapshot", "admin_notes", "address", "session_id"
    }
    text = json.dumps(dumped, default=str)
    for secret in (
        "PRV-2026-0001", ADMIN, "Mario Rossi", "Via Roma", "session-token",
        "contanti", "nota interna", "citofono", "example.com",
    ):
        assert secret not in text
    assert all(w.room_label is None for w in [*entry.manual_work, *entry.ai_warnings])
    assert all(i.ai_reasoning is None for i in [*entry.ai_items, *entry.approved_items])
    assert all(m.origin != "client_request" for m in entry.manual_work)
    assert all(s.spec.unmapped_work_requests == [] for s in entry.specs)


def test_a_prezzario_line_leaves_no_client_text_in_the_entry():
    """Its description and the spec's prezzario line are the client's request, verbatim."""
    request = "Vespaio sotto la cucina di Mario Rossi"
    line = PrezzarioLine(work=request, codice="A 3.01.15.f.", unit="mq", unit_price=Decimal("25.62"), qty=6, score=0.9)
    spec = RevisionRoomSpec(room_id="bagno1", spec=RoomInterventionSpec(
        unmapped_work_requests=[request], prezzario_lines=[line], library_version="2.0.0", generated_at=AI_AT,
    ))
    item = _item("PRZ A 3.01.15.f.") | {"description": request, "price_source": line.price_source}
    entry = _build(_quote([item]), _ai_revision([item]) | {"specs": [spec]})
    assert entry is not None

    assert "Mario Rossi" not in json.dumps(entry.model_dump(), default=str)
    assert {i.description for i in [*entry.ai_items, *entry.approved_items]} == {line.price_source}
    assert all(s.spec.prezzario_lines == [] for s in entry.specs)


def test_the_ledger_never_holds_the_client_words():
    request = ClientRequest(
        intent="do_not_touch", element="scarichi", words="non spostare gli scarichi di Mario Rossi",
        covered_by=["Citofono di Mario Rossi"],
    )
    spec = RevisionRoomSpec(room_id="bagno1", spec=RoomInterventionSpec(
        client_requests=[request], library_version="2.0.0", generated_at=AI_AT,
    ))
    entry = _build(_quote([_item("PIT-001")]), _ai_revision([_item("PIT-001")]) | {"specs": [spec]})
    assert entry is not None and entry.specs

    text = json.dumps(entry.model_dump(), default=str)
    assert "Mario Rossi" not in text and "scarichi" not in text and "client_requests" not in text


def test_a_prezzario_line_the_team_repriced_still_leaves_no_client_text():
    """A new price drops the line's source: the SKU still tells the line came from a request."""
    item = _item("PRZ A 3.01.15.f.") | {"description": "Vespaio di Mario Rossi", "price_source": None}
    entry = _build(_quote([item]), _ai_revision([item]))
    assert entry is not None
    assert "Mario Rossi" not in json.dumps(entry.model_dump(), default=str)
    assert {i.description for i in entry.approved_items} == {"Prezzario Regionale Lazio 2023 · art. A 3.01.15.f."}


def test_a_reduced_work_leaves_no_client_text_in_the_entry():
    """The team's check names the works that leave the quote, a client's request or prezzario line included."""
    current = CurrentQuote(
        items=[QuoteItem(**_item("PRZ A 3.01.15.f.") | {"description": "Vespaio di Mario Rossi"})],
        rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno di Mario Rossi", room_type="bagno")],
        manual_work=[ManualWorkItem(work="Spostare citofono di Mario Rossi", room_id="bagno1", origin="client_request")],
        version=1,
    )
    warning = reduced_works(current, [], [], "bagno1", "Bagno di Mario Rossi")
    assert warning is not None and "Vespaio di Mario Rossi" in warning.message and "citofono" in warning.message
    quote = _quote([_item("PIT-001")])
    quote["request"]["ai_warnings"].append(warning.model_dump(exclude_none=True))

    entry = _build(quote, _ai_revision([_item("PIT-001")]))
    assert entry is not None
    text = json.dumps(entry.model_dump(), default=str)
    assert "Mario Rossi" not in text and "citofono" not in text and "Vespaio" not in text
    assert entry.ai_warnings[-1].skus == ["PRZ A 3.01.15.f."]
    assert entry.ai_warnings[0].message == "Controlla i mq"


@pytest.mark.parametrize("kind", ["constraint_violated", "constraint_applied", "request_unplaced"])
def test_the_ledger_replaces_the_request_warnings(kind: str):
    """These checks quote the client: the entry keeps their kind and codes, never the words."""
    assert kind in get_args(WarningKind)
    quote = _quote([_item("PIT-001")])
    quote["request"]["ai_warnings"].append(
        {"kind": kind, "message": "Il cliente chiede: «la porta di Mario Rossi resta»", "skus": ["DEM-005"]}
    )
    entry = _build(quote, _ai_revision([_item("PIT-001")]))
    assert entry is not None
    assert "Mario Rossi" not in json.dumps(entry.model_dump(), default=str)
    warning = entry.ai_warnings[-1]
    assert (warning.kind, warning.skus) == (kind, ["DEM-005"]) and warning.message


def test_the_floor_stays_out_of_the_ledger():
    """The entry outlives the client's data: where the home is does not go in it."""
    assert "site_check" in get_args(WarningKind)
    quote = _quote([_item("PIT-001")])
    quote["request"]["ai_warnings"].append(
        {"kind": "site_check", "message": "Infissi al 4° piano, senza ascensore: verificare trasporto e montaggio"}
    )
    entry = _build(quote, _ai_revision([_item("PIT-001")]))
    assert entry is not None
    assert entry.ai_warnings[-1].message == "Accesso al cantiere da verificare"


def test_the_entry_rejects_a_field_it_does_not_know():
    entry = _build(_quote([_item("PIT-001")]), _ai_revision([_item("PIT-001")]))
    assert entry is not None
    with pytest.raises(ValidationError):
        LearningLedgerEntry(**entry.model_dump(), project_id="session-token")


@pytest.mark.parametrize("quote_overrides,revision_overrides", [
    ({"quote_number": None}, {}),
    ({}, {"items": [{"sku": "PIT-001"}]}),  # a legacy revision that no longer validates
    ({"items": [{"sku": "PIT-001", "qty": -1}]}, {}),
])
def test_an_entry_that_cannot_be_built_is_none(quote_overrides, revision_overrides):
    revision = _ai_revision([_item("PIT-001")]) | revision_overrides
    assert _build(_quote([_item("PIT-001")]) | quote_overrides, revision) is None


def test_lines_the_team_priced_are_not_counted_as_ai_output():
    """A proposal carries the team's edited lines (manual_override, quote_carry_over):
    they are no AI suggestion, so neither side of the entry counts them."""
    team = {**_item("ADMIN-EDIT", 1.0, 99.0), "manual_override": True}
    ai = _item("BAG-RIV-001")
    entry = _build(_quote([team, _item("BAG-RIV-001", qty=12.0)]), _ai_revision([team, ai]))

    assert entry is not None
    assert [i.sku for i in entry.ai_items] == ["BAG-RIV-001"]
    assert [i.sku for i in entry.approved_items] == ["BAG-RIV-001"]
    assert [c.sku for c in entry.changes] == ["BAG-RIV-001"]
    assert entry.ai_subtotal == Decimal("120.00")
