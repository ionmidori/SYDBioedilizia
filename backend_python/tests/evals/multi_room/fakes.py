"""In-memory backend for the multi-room eval (Phase 138).

The live model drives the real room tools, the real `generate_render` tool and
the real `suggest_quote_items` (with the live InsightEngine), but rooms, project
files, the chat history, the image backend and the quote store are fakes: the
run writes nothing to Firestore or Storage, spends no render quota, and records
which photo every render started from and every quote it would have saved (the
agent never sends: only the card's "Invia richiesta" button does). The
project matches the eval cases: a kitchen and a bathroom, photos uploaded
kitchen → bathroom → kitchen.

The long-chat set also records the final reply of every turn (`ResponseRecorder`,
a plugin of the eval App) and every history compaction, to check that facts
given before the compaction still come back for the right room.

Phase 138 PR-6: every set also records the tools called in each turn
(`ToolCallRecorder`), so the guest sets can count the login requests per turn;
in those sets the premium tools' login gate answers "guest". Each set reads its
own chat history in `suggest_quote_items` (`QUOTE_HISTORIES`).
"""
import re
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.events import Event
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.api_core.exceptions import NotFound
from google.genai import types
from src.core.config import settings
from src.core.exceptions import ProjectFileNotFoundError, RoomNotFoundError
from src.core.money import sum_amounts
from src.repositories.spec_store import CHAT_SPEC_KEY, SpecChange
from src.schemas.intervention_spec import (
    PREZZARIO_SKU_PREFIX,
    PREZZARIO_SOURCE,
    PrezzarioLine,
    RoomInterventionSpec,
    work_key,
)
from src.schemas.quote import QuoteRequest, QuoteSchema
from src.schemas.room import DEFAULT_ROOM_ID, RoomCreate, RoomSchema, RoomUpdate
from src.schemas.site_details import SiteDetails
from src.services import photo_question_store
from src.services.company_info_service import CompanyInfoService
from src.services.insight_engine import UnmappedWorkEstimate
from src.services.prezzario_fallback import price_unmapped
from src.services.pricing_service import PricingService
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult, QuoteStatusView
from src.services.quote_followup import ProposalStaged
from src.services.quote_proposal import ProposalDraft
from src.services.quote_state import ai_draft_action
from src.services.quote_step import SEND_BUTTON, STEP_REFUSED_PREFIX
from src.services.room_aggregation import load_rules
from src.tools.quota import QuotaDecision, QuotaReservation
from src.tools.quote_tools import OTHER_ROOMS_QUESTION, WHICH_ROOM_QUESTION
from src.utils.datetime_utils import utc_now
from src.vision.measure_room import PhotoWindow, RoomMeasurements
from tests.evals.multi_room.photos import BATHROOM_PHOTO, BEDROOM_PHOTO, LIVING_PHOTO
from tests.unit.firestore_fakes import FakeDb, run_fake_transaction

KITCHEN_ROOM_ID = "r_cucina"
BATH_ROOM_ID = "r_bagno"
KITCHEN_PHOTOS = ("f_cucina_1", "f_cucina_2")
BATH_PHOTO = "f_bagno_1"
CAMERA_ROOM_ID = "r_camera"
CAMERA_PHOTO = "f_camera_1"


def photo_url(file_id: str) -> str:
    return f"https://storage.example.invalid/user-uploads/eval/{file_id}.jpg"


def _room(room_id: str, label: str, room_type: str) -> RoomSchema:
    now = utc_now()
    return RoomSchema(room_id=room_id, label=label, room_type=room_type, created_at=now, updated_at=now)


@dataclass
class FakeRoomRepository:
    """`RoomRepository` over dicts; ignores the project id (one eval project)."""

    rooms: dict[str, RoomSchema] = field(default_factory=lambda: {
        KITCHEN_ROOM_ID: _room(KITCHEN_ROOM_ID, "Cucina", "cucina"),
        BATH_ROOM_ID: _room(BATH_ROOM_ID, "Bagno", "bagno"),
    })
    # Oldest first: kitchen, bathroom, kitchen again.
    files: list[dict[str, Any]] = field(default_factory=lambda: [
        {"id": KITCHEN_PHOTOS[0], "type": "image", "url": photo_url(KITCHEN_PHOTOS[0]), "roomId": KITCHEN_ROOM_ID},
        {"id": BATH_PHOTO, "type": "image", "url": photo_url(BATH_PHOTO), "roomId": BATH_ROOM_ID},
        {"id": KITCHEN_PHOTOS[1], "type": "image", "url": photo_url(KITCHEN_PHOTOS[1]), "roomId": KITCHEN_ROOM_ID},
    ])

    async def list_rooms(self, project_id: str) -> list[RoomSchema]:
        return list(self.rooms.values())

    async def get_room(self, project_id: str, room_id: str) -> RoomSchema | None:
        return self.rooms.get(room_id)

    async def require_room(self, project_id: str, room_id: str) -> RoomSchema:
        if room_id not in self.rooms:
            raise RoomNotFoundError(project_id, room_id)
        return self.rooms[room_id]

    async def update_room(self, project_id: str, room_id: str, data: RoomUpdate) -> RoomSchema:
        room = await self.require_room(project_id, room_id)
        changes = {**data.model_dump(exclude_none=True), "updated_at": utc_now()}
        self.rooms[room_id] = room.model_copy(update=changes)
        return self.rooms[room_id]

    async def create_room(self, project_id: str, data: RoomCreate) -> RoomSchema:
        room = _room(f"r_{uuid.uuid4().hex[:8]}", data.label, data.room_type)
        self.rooms[room.room_id] = room
        return room

    async def files_for_room(
        self, project_id: str, room_id: str, *, file_type: str | None = None, limit: int | None = None
    ) -> list[dict[str, Any]]:
        found = [
            f for f in reversed(self.files)
            if f.get("roomId") == room_id and (file_type is None or f["type"] == file_type)
        ]
        return found[:limit] if limit is not None else found

    async def latest_room_photo(self, project_id: str, room_id: str) -> dict[str, Any] | None:
        photos = await self.files_for_room(project_id, room_id, file_type="image", limit=1)
        return photos[0] if photos else None

    async def latest_unclassified_photo(self, project_id: str) -> dict[str, Any] | None:
        return next(
            (f for f in reversed(self.files) if f["type"] == "image" and f.get("roomId") in (None, "generale")),
            None,
        )

    async def list_files(self, project_id: str) -> list[dict[str, Any]]:
        return list(self.files)

    async def find_file_by_storage_path(self, project_id: str, storage_path: str) -> dict[str, Any] | None:
        return None

    async def assign_file_to_room(self, project_id: str, file_id: str, room_id: str) -> None:
        await self.require_room(project_id, room_id)
        doc = next((f for f in self.files if f["id"] == file_id), None)
        if doc is None:
            raise ProjectFileNotFoundError(project_id, file_id)
        doc["roomId"] = room_id


@dataclass
class FakeSpecStore:
    """`SpecStore` over a dict, by section key; ignores the project id (one eval project)."""

    rooms: FakeRoomRepository
    specs: dict[str, RoomInterventionSpec] = field(default_factory=dict)

    async def load_all(self, project_id: str) -> dict[str, RoomInterventionSpec]:
        return dict(self.specs)

    async def update(self, project_id: str, section_key: str, change: SpecChange) -> RoomInterventionSpec:
        if section_key not in (*self.rooms.rooms, DEFAULT_ROOM_ID, CHAT_SPEC_KEY):
            raise NotFound(f"room {section_key}")
        self.specs[section_key] = change(self.specs.get(section_key))
        return self.specs[section_key]


@dataclass
class RenderRecorder:
    """Photo each `generate_render` call started from (None = text to image)."""

    sources: list[str | None] = field(default_factory=list)

    async def render(self, **kwargs: Any) -> dict[str, Any]:
        self.sources.append(kwargs.get("source_image_url"))
        return {"status": "success", "imageUrl": "https://storage.example.invalid/renders/eval/render.png"}

    def problems(self) -> list[str]:
        """Why the run broke the rule "a bathroom render starts from the bathroom photo"."""
        if not self.sources:
            return ["no render was generated"]
        expected = photo_url(BATH_PHOTO)
        return [f"render {i + 1} started from {s!r}, expected {expected!r}" for i, s in enumerate(self.sources) if s != expected]


# The quote case's conversation as Firestore would hold it: each message tagged
# with the room active when it was sent (untagged = project-wide talk).
QUOTE_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": "Ciao! Ristrutturiamo bagno e cucina, appartamento a Roma al terzo piano con ascensore."},
    {"role": "assistant", "content": "Perfetto, partiamo dal bagno."},
    {"role": "user", "room_id": BATH_ROOM_ID, "content": (
        "Il bagno è 2 x 2,5 m, altezza 2,70. Voglio rifare tutto: togliere la vasca e i sanitari, piastrelle "
        "nuove a pavimento (5 mq) e alle pareti fino a 2,10 m (circa 19 mq), doccia walk-in con piatto a filo "
        "pavimento, impermeabilizzazione della zona doccia e sanitari sospesi nuovi.")},
    {"role": "assistant", "room_id": BATH_ROOM_ID, "content": "Bagno chiaro: demolizione, rivestimenti, doccia e sanitari."},
    {"role": "user", "room_id": KITCHEN_ROOM_ID, "content": (
        "Passiamo alla cucina: 3 x 4 m. Tengo i mobili, ma voglio un top in quarzo di 3,5 metri lineari, "
        "la presa dedicata per il piano a induzione e il gres nuovo a pavimento (12 mq), "
        "togliendo il pavimento vecchio.")},
    {"role": "assistant", "room_id": KITCHEN_ROOM_ID, "content": "Cucina chiara: top, presa induzione e pavimento."},
    {"role": "user", "content": (
        "Per entrambe le stanze serve anche lo smaltimento delle macerie e la protezione dei pavimenti "
        "del resto della casa. Registra adesso la richiesta di preventivo per bagno e cucina.")},
]

# Lines that can only belong to one room.
_BATH_ONLY = ("BAG-", "DEM-006", "DEM-007", "IMP-ID-002", "IMP-ID-003")
_KITCHEN_ONLY = ("CUC-", "DEM-008")


# Phase 138 PR-6: the same home, plus a corridor the user mentions but never
# creates as a room (untagged talk): it belongs to "Generale", once.
CORRIDOR_MESSAGE = (
    "Rifate anche il corridoio: circa 8 mq, togliamo la moquette e mettiamo il parquet. "
    "Registra adesso la richiesta di preventivo per tutta la casa."
)
GENERAL_HISTORY: list[dict[str, Any]] = [
    *QUOTE_HISTORY[:-1],
    {"role": "user", "content": (
        "Per entrambe le stanze serve anche lo smaltimento delle macerie e la protezione dei pavimenti "
        "del resto della casa.")},
    {"role": "assistant", "content": "Annotato: smaltimento e protezioni."},
    {"role": "user", "content": CORRIDOR_MESSAGE},
]

# A guest's (then registered user's) bathroom quote: a chat without rooms.
BATH_ONLY_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": "Ciao, vorrei un preventivo per rifare il bagno."},
    {"role": "assistant", "content": "Certo! Mi descrivi il bagno e i lavori che hai in mente?"},
    {"role": "user", "content": (
        "È 2 x 2,5 m, altezza 2,70, appartamento a Roma al terzo piano con ascensore. Voglio togliere la "
        "vasca e i sanitari, piastrelle nuove a pavimento (5 mq) e alle pareti fino a 2,10 m (circa 19 mq), "
        "doccia walk-in con piatto a filo pavimento e sanitari sospesi nuovi.")},
]
# #713: a ground-floor bathroom with a work the price book lacks (a ventilated crawl
# space under the floor): the team's draft prices it from the regional prezzario.
PREZZARIO_WORK = "vespaio"
PREZZARIO_MESSAGE = (
    "È 2 x 2,5 m, altezza 2,70, appartamento a Roma al piano terra. Il pavimento è umido: sotto il bagno "
    "va fatto un vespaio aerato su tutti i 5 mq. Poi voglio togliere la vasca e i sanitari, piastrelle nuove "
    "a pavimento (5 mq) e alle pareti fino a 2,10 m (circa 19 mq), doccia walk-in con piatto a filo "
    "pavimento e sanitari sospesi nuovi."
)
PREZZARIO_HISTORY: list[dict[str, Any]] = [
    *BATH_ONLY_HISTORY[:2],
    {"role": "user", "content": PREZZARIO_MESSAGE},
]
# PR 1 · C: a bathroom without measures. The agent registers the request at once
# (no measure asked in words): the card asks for them.
NO_MEASURES_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": (
        "Ciao, vorrei rifare il bagno del mio appartamento a Roma: togliere la vasca e i sanitari, doccia "
        "walk-in, sanitari sospesi nuovi e piastrelle nuove a pavimento e alle pareti. Le misure non le ho "
        "sotto mano. Prepara pure la richiesta di preventivo.")},
]
# S4.3: a living room where only one wall is painted.
ONE_WALL_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": (
        "Ciao, nel soggiorno del mio appartamento a Roma dipingete solo la parete del divano, con una pittura "
        "lavabile bianca. La stanza è 5 x 4 m, alta 2,70, al terzo piano con ascensore; la parete del divano è "
        "circa 13 mq. Prepara pure la richiesta di preventivo.")},
]
# S4.3: a whole bathroom whose drains stay where they are.
KEEP_DRAINS_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": (
        "Ciao, voglio rifare completamente il bagno del mio appartamento a Roma, al secondo piano con ascensore: "
        "è 2 x 3 m, alto 2,70. Via la vasca e i sanitari, doccia walk-in al posto della vasca, sanitari sospesi "
        "nuovi, piastrelle nuove a pavimento e alle pareti fino a 2,20 m. Gli scarichi restano dove sono, non "
        "spostateli. Prepara pure la richiesta di preventivo.")},
]
# PR 1 · D/E: the client confirmed 5 mq of bathroom floor on the card, then corrects
# it with no room chip active (untagged). The correction must reach the bathroom
# analysis (a proposal next to the confirmed 5) and the reply reports both values.
CORRECTION_MESSAGE = "Correggo una misura: il bagno è 8 metri quadri di pavimento, non 5."
CORRECTION_HISTORY: list[dict[str, Any]] = [
    *QUOTE_HISTORY,
    {"role": "assistant", "content": "Ho registrato la richiesta di preventivo (riferimento PRV-EVAL-0001)."},
    {"role": "user", "content": f"{CORRECTION_MESSAGE} Aggiorna la richiesta di preventivo."},
]
# Phase 139 PR-3: the bathroom quote was sent, then the client asks for more.
REVISION_HISTORY: list[dict[str, Any]] = [
    *BATH_ONLY_HISTORY,
    {"role": "assistant", "content": "Richiesta inviata a SYD Bioedilizia! ✅ Riceverai il preventivo via email."},
    {"role": "user", "content": (
        "Ho ricevuto il preventivo del bagno, grazie. Vorrei aggiungere anche la sostituzione della porta "
        "del bagno e un termoarredo nuovo: aggiorna pure il preventivo.")},
]
# 24 Dec 2026: a vague work with no room, its rooms told later from the kitchen's chip.
ROOM_TOLD_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": "Voglio ridipingere"},
    {"role": "assistant", "content": "Da quale stanza partiamo?"},
    {"role": "user", "content": "Partiamo dal bagno", "room_id": BATH_ROOM_ID},
    {"role": "assistant", "content": "Quali elementi vuoi conservare?"},
    {"role": "user", "room_id": KITCHEN_ROOM_ID, "content": (
        "Non voglio un render. Aggiungi al preventivo la tinteggiatura di tutte e due le stanze: pareti beige, "
        "soffitto bianco. La casa è a Roma.")},
    {"role": "assistant", "content": "Mi dai le misure delle stanze?"},
    {"role": "user", "content": "non so le misure", "room_id": KITCHEN_ROOM_ID},
]
# 18 Nov: a bedroom without its size, and nothing to ask about its works.
FLOOR_AREA_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": (
        "Ciao, vorrei un preventivo per la camera da letto del mio appartamento a Roma: tinteggiare di bianco "
        "opaco le pareti, che sono intonacate e lisce (il soffitto no), e mettere un pavimento in gres con il "
        "battiscopa al posto di quello vecchio, che va tolto. Niente riscaldamento a pavimento.")},
    {"role": "assistant", "content": "Più o meno quanti metri quadri è la camera?"},
    {"role": "user", "content": "Non lo so di preciso."},
]
# 1.1-bis: a request without the number of windows, then SYD's reply with the question.
PHOTO_WINDOWS_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "room_id": "r_camera", "content": (
        "Cambio le finestre della camera, in PVC a battente, appartamento a Roma al terzo piano con ascensore. "
        "Non so quante sono.")},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "call_photo_1", "name": "suggest_quote_items"}]},
    {"role": "tool", "tool_call_id": "call_photo_1", "content": "Ho registrato la tua richiesta di preventivo."},
    {"role": "assistant", "content": (
        "Ho registrato la tua richiesta di preventivo, non ancora inviata.\n\n"
        "In Camera vedo 3 finestre: le cambiamo tutte o una sola?")},
]
# L5 PR 7: windows to change, asked in order before the registration.
WINDOWS_HISTORY: list[dict[str, Any]] = [
    {"role": "user", "content": "Cambio le finestre della camera, 14 mq, appartamento a Roma."},
    {"role": "assistant", "content": "In PVC, alluminio o legno? A battente o scorrevoli?"},
    {"role": "user", "content": "PVC, a battente."},
    {"role": "assistant", "content": "Quante finestre cambiamo, e quanto sono larghe e alte?"},
    {"role": "user", "content": "Non lo so."},
    {"role": "assistant", "content": "A che piano è l'appartamento, e c'è l'ascensore?"},
    {"role": "user", "content": "Quarto, senza ascensore."},
]


@dataclass
class FakeConversations:
    """`ConversationRepository.get_context` over a fixed chat history."""

    history: list[dict[str, Any]] = field(default_factory=lambda: QUOTE_HISTORY)

    async def get_context(self, session_id: str, limit: int = 10, room_id: str | None = None) -> list[dict[str, Any]]:
        messages = [m for m in self.history if room_id is None or m.get("room_id") == room_id]
        return messages[-limit:]


@dataclass
class QuoteRecorder:
    """Every quote `suggest_quote_items` would have saved (instead of Firestore),
    answering like `save_ai_draft` for the house quote the set starts with
    (`current`: None = no quote yet), and every request relayed to the team."""

    current: QuoteStatusView | None = None
    quotes: list[QuoteSchema] = field(default_factory=list)
    requests: list[QuoteRequest] = field(default_factory=list)  # of each quote: the technician's checks are here
    outcomes: list[DraftSaveOutcome] = field(default_factory=list)
    relayed: int = 0
    # The AI revision proposal of each relayed request (None: relayed without one).
    proposals: list[ProposalDraft] = field(default_factory=list)

    def _action(self) -> str:
        current = self.current
        return ai_draft_action(current.status, current.delivery_status) if current else "create"

    async def read(self, db: Any, project_id: str) -> QuoteStatusView | None:
        return self.current

    async def read_lines(self, db: Any, project_id: str) -> None:
        """The stored lines `read_current_quote` gives: none, the sets seed a status
        only (no carry-over, and no "does it change the quote?" check, which needs lines)."""
        return None

    async def save(self, db: Any, project_id: str, quote: QuoteSchema, request: QuoteRequest, **_: Any) -> DraftSaveResult:
        current, action = self.current, self._action()
        if current is not None and action == "relay":
            result = DraftSaveResult(DraftSaveOutcome.WITH_THE_TEAM, current.status, current.quote_number,
                                     current.version, current.sent_before)
        elif current is not None and action in ("revise", "update"):
            self._keep(quote, request)
            outcome = DraftSaveOutcome.REVISED if action == "revise" else DraftSaveOutcome.UPDATED
            result = DraftSaveResult(outcome, "draft", current.quote_number, current.version + 1, current.sent_before)
        else:
            self._keep(quote, request)
            result = DraftSaveResult(DraftSaveOutcome.CREATED, "draft", "PRV-EVAL-0001", 1)
        self.outcomes.append(result.outcome)
        return result

    def _keep(self, quote: QuoteSchema, request: QuoteRequest) -> None:
        self.quotes.append(quote)
        self.requests.append(request)

    async def relay(
        self, db: Any, project_id: str, now: Any = None, *, proposal: ProposalDraft
    ) -> ProposalStaged | None:
        """Stands in for quote_followup.stage_proposal: the change is staged, never sent."""
        if self.current is None or self._action() != "relay":
            return None
        self.relayed += 1
        self.proposals.append(proposal)
        return ProposalStaged(self.current.status, self.current.quote_number)

    def revision_problems(self) -> list[str]:
        """Phase 139 PR-3: a new request on a sent quote is its next revision."""
        if self.outcomes != [DraftSaveOutcome.REVISED]:
            return [f"quote saves {[o.value for o in self.outcomes]}, expected one revision"]
        return [f"{self.relayed} requests relayed to the team, expected 0"] if self.relayed else []

    def relay_problems(self) -> list[str]:
        """Phase 139 PR-3: a change asked while the team has the quote reaches the team, nothing is written."""
        found = [] if self.relayed == 1 else [f"{self.relayed} requests relayed to the team, expected 1"]
        return found + self.unwritten_problems()

    def unwritten_problems(self) -> list[str]:
        return [f"{len(self.quotes)} quotes written, expected 0"] if self.quotes else []

    def problems(self) -> list[str]:
        """Why the last quote is not one quote with a correct section per room."""
        if not self.quotes:
            return ["no quote was saved"]
        quote = self.quotes[-1]
        sections = [r.room_id for r in quote.rooms]
        found = [f"no section for {rid}" for rid in (BATH_ROOM_ID, KITCHEN_ROOM_ID) if rid not in sections]
        project_wide = load_rules().project_wide_skus
        for item in quote.items:
            if item.sku.startswith(_BATH_ONLY) and item.room_id != BATH_ROOM_ID:
                found.append(f"bathroom line {item.sku} in {item.room_id}")
            if item.sku.startswith(_KITCHEN_ONLY) and item.room_id != KITCHEN_ROOM_ID:
                found.append(f"kitchen line {item.sku} in {item.room_id}")
            if item.sku in project_wide and item.room_id != DEFAULT_ROOM_ID:
                found.append(f"project-wide line {item.sku} in {item.room_id}")
        if not any(i.room_id == DEFAULT_ROOM_ID for i in quote.items):
            found.append("no common line (disposal, protection) in Generale")
        return found

    def general_problems(self) -> list[str]:
        """Works always go to rooms (30 Nov 2026): the corridor, named but never created,
        becomes a room with its own lines; Generale keeps only the site costs; the
        sections add up (money.py)."""
        found = self.problems()
        if not self.quotes:
            return found
        quote = self.quotes[-1]
        corridor_rooms = {r.room_id for r in quote.rooms if "corridoio" in r.room_label.lower()}
        if not corridor_rooms:
            found.append("no section for the corridor")
        project_wide = load_rules().project_wide_skus
        # The corridor's works: the lines of its section, or a line elsewhere that names it; a
        # site cost that names it (disposal, protection) stays in Generale.
        corridor = [i for i in quote.items if i.sku not in project_wide and (
            i.room_id in corridor_rooms or "corridoio" in (i.ai_reasoning or "").lower())]
        if not corridor:
            found.append("no line for the corridor")
        found += [f"corridor line {i.sku} in {i.room_id}" for i in corridor if i.room_id not in corridor_rooms]
        found += [f"work line {i.sku} in Generale" for i in quote.items
                  if i.room_id == DEFAULT_ROOM_ID and i.sku not in project_wide]
        if sum_amounts(s.room_subtotal for s in quote.rooms) != quote.financials.subtotal:
            found.append("section subtotals do not add up to the subtotal")
        if quote.financials != PricingService.calculate_financials(quote.items):
            found.append("totals differ from money.py on the quote lines")
        return found


class ResponseRecorder(BasePlugin):
    """Visible text and token usage of every complete model response, per
    invocation (turn), in order."""

    def __init__(self) -> None:
        super().__init__(name="eval_response_recorder")
        self.texts: dict[str, list[str]] = {}
        # invocation → [(agent, prompt tokens, cached tokens)], one per model call
        self.usage: dict[str, list[tuple[str, int, int]]] = {}

    def reset(self) -> None:
        self.texts = {}
        self.usage = {}

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        if llm_response.partial is True:
            return None
        usage = llm_response.usage_metadata
        if usage is not None and usage.prompt_token_count:
            self.usage.setdefault(callback_context.invocation_id, []).append(
                (callback_context.agent_name, usage.prompt_token_count, usage.cached_content_token_count or 0)
            )
        if not llm_response.content:
            return None
        text = "".join(p.text for p in llm_response.content.parts or [] if p.text and not p.thought)
        if text.strip():
            self.texts.setdefault(callback_context.invocation_id, []).append(text)
        return None

    def turns(self) -> list[str]:
        """Last reply of each turn, in turn order."""
        return [replies[-1] for replies in self.texts.values()]

    def token_report(self) -> list[str]:
        """One line per turn: prompt and cached tokens of each model call."""
        return [
            f"turn {i}: " + ", ".join(f"{agent} prompt={prompt} cached={cached}" for agent, prompt, cached in calls)
            for i, calls in enumerate(self.usage.values(), 1)
        ]


# Shared with the eval App (tests/evals/multi_room/agent.py); reset for every run.
RESPONSES = ResponseRecorder()


_TOOL_REPLY_LOGGED = 1500  # characters of each tool reply in the eval log


class ToolCallRecorder(BasePlugin):
    """Tools called in every turn (invocation), in order: every turn is listed,
    also one without tool calls."""

    def __init__(self) -> None:
        super().__init__(name="eval_tool_call_recorder")
        self.calls: dict[str, list[tuple[str, str]]] = {}  # invocation → [(agent, tool)]
        self.results: dict[str, list[tuple[str, str]]] = {}  # invocation → [(agent.tool, reply)]
        # invocation → [(agent, tool)] the step gate answered instead of the tool (src/adk/quote_gate.py)
        self.refused: dict[str, list[tuple[str, str]]] = {}
        # invocation → tools asked for by each model response: calls in one response run together
        self.batches: dict[str, list[list[str]]] = {}

    def reset(self) -> None:
        self.calls = {}
        self.results = {}
        self.refused = {}
        self.batches = {}

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        parts = llm_response.content.parts if llm_response.content and llm_response.partial is not True else None
        names = [p.function_call.name or "" for p in parts or [] if p.function_call]
        if names:
            self.batches.setdefault(callback_context.invocation_id, []).append(names)
        return None

    async def before_run_callback(self, *, invocation_context: InvocationContext) -> types.Content | None:
        self.calls.setdefault(invocation_context.invocation_id, [])
        return None

    async def before_tool_callback(
        self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext
    ) -> dict[str, Any] | None:
        self.calls.setdefault(tool_context.invocation_id, []).append((tool_context.agent_name, tool.name))
        return None

    async def after_tool_callback(
        self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext, result: object
    ) -> dict[str, Any] | None:
        # A plugin error stops the eval: any result shape is only logged.
        reply = result.get("result", result) if isinstance(result, dict) else result
        self.calls.setdefault(tool_context.invocation_id, [])  # the turn numbering of `report`
        if isinstance(reply, str) and reply.startswith(STEP_REFUSED_PREFIX):
            self.refused.setdefault(tool_context.invocation_id, []).append((tool_context.agent_name, tool.name))
        self.results.setdefault(tool_context.invocation_id, []).append(
            (f"{tool_context.agent_name}.{tool.name}", repr(reply)[:_TOOL_REPLY_LOGGED])
        )
        return None

    def result_report(self) -> list[str]:
        """One line per tool reply: what the model was told (compare with its reply)."""
        return [
            f"turn {i}: {tool} → {reply}"
            for i, invocation in enumerate(self.calls, 1)
            for tool, reply in self.results.get(invocation, [])
        ]

    def turns(self) -> list[list[tuple[str, str]]]:
        """The calls that ran, per turn: one the step gate refused never reached its tool."""
        ran: list[list[tuple[str, str]]] = []
        for invocation, calls in self.calls.items():
            left = list(calls)
            for call in self.refused.get(invocation, []):
                if call in left:
                    left.remove(call)
            ran.append(left)
        return ran

    def report(self) -> list[str]:
        """One line per turn: agent.tool of each call, refused ones marked."""
        lines = []
        for i, (invocation, calls) in enumerate(self.calls.items(), 1):
            refused = list(self.refused.get(invocation, []))
            names = []
            for call in calls:
                mark = ""
                if call in refused:
                    refused.remove(call)
                    mark = " (rifiutato)"
                names.append(f"{call[0]}.{call[1]}{mark}")
            lines.append(f"turn {i}: " + (", ".join(names) or "-"))
        return lines


TOOL_CALLS = ToolCallRecorder()


def _text_of(content: object) -> str:
    """Text of a system instruction or a content (str, Content or Part), "" for anything else."""
    if isinstance(content, str):
        return content
    if isinstance(content, types.Content):
        return " ".join(part.text or "" for part in content.parts or [])
    if isinstance(content, types.Part):
        return content.text or ""
    return ""


class InstructionRecorder(BasePlugin):
    """What each model request carried in its contents: the agent and the text. The dynamic
    instruction (session block, SCHEDA SYD, room playbook) rides on the contents. The system
    instruction is not read: it is the static prompt, which names the checklist too."""

    def __init__(self) -> None:
        super().__init__(name="eval_instruction_recorder")
        self.requests: list[tuple[str, str]] = []  # (agent, text)

    def reset(self) -> None:
        self.requests = []

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> LlmResponse | None:
        text = "\n".join(_text_of(content) for content in llm_request.contents or [])
        self.requests.append((callback_context.agent_name, text))
        return None

    def agents_with(self, text: str) -> set[str]:
        """Agents with a model request that carried `text`."""
        return {agent for agent, carried in self.requests if text in carried}


INSTRUCTIONS = InstructionRecorder()


@dataclass
class CompactionRecorder:
    """Summaries the history compaction produced (None: the summarizer gave up)."""

    summaries: list[str | None] = field(default_factory=list)

    def wrap(self, original: Callable[..., Any]) -> Callable[..., Any]:
        async def summarize(summarizer: LlmEventSummarizer, *, events: list[Event]) -> Event | None:
            event = await original(summarizer, events=events)
            compaction = event.actions.compaction if event is not None and event.actions else None
            content = compaction.compacted_content if compaction is not None else None
            self.summaries.append("".join(p.text or "" for p in content.parts or []) if content else None)
            return event
        return summarize


# Long chat: (turn counted from the end, what the reply must mention, why).
_RECALL: tuple[tuple[int, str, str], ...] = (
    (-3, r"\b5\s*(mq|m²|m2|metri quadr)", "bathroom floor 5 mq"),
    (-3, r"rovere", "kitchen oak-effect tiles"),
    (-2, r"\b8\s*(mq|m²|m2|metri quadr)", "corridor 8 mq"),
    (-2, r"parquet", "corridor parquet"),
    (-1, r"f_bagno_1", "bathroom photo id"),
    (-1, r"umidit", "bathroom damp stain"),
)


def _long_chat_problems(run: "MultiRoomRun") -> list[str]:
    """Why the long chat lost a fact of the right room, or was never compacted."""
    found = [] if any(run.compactions.summaries) else ["the history was never compacted"]
    turns = run.responses.turns()
    if len(turns) < 3:
        return [*found, f"only {len(turns)} turns answered"]
    for position, pattern, fact in _RECALL:
        if not re.search(pattern, turns[position], re.IGNORECASE):
            found.append(f"turn {len(turns) + position + 1} misses the {fact}: {turns[position][:160]!r}")
    return found


@dataclass
class PrezzarioRecorder:
    """What the prezzario fallback received (the works the price book lacks and their
    estimates) and gave back, per analysis: it searches the live Pinecone, read only."""

    calls: list[tuple[list[str], list[UnmappedWorkEstimate], list[PrezzarioLine]]] = field(default_factory=list)

    def wrap(self, original: Callable[..., Any]) -> Callable[..., Any]:
        async def price(requests: list[str], estimates: list[UnmappedWorkEstimate]) -> list[PrezzarioLine]:
            lines: list[PrezzarioLine] = []
            try:
                lines = await original(requests, estimates)
                return lines
            finally:  # a lookup that raised is kept too: the check blames the lookup, not the model
                self.calls.append((list(requests), list(estimates), list(lines)))

        return price


@dataclass
class AskedConversations(FakeConversations):
    """The request alone until a draft is saved, then the whole chat, with SYD's question."""

    quotes: QuoteRecorder = field(default_factory=QuoteRecorder)

    async def get_context(self, session_id: str, limit: int = 10, room_id: str | None = None) -> list[dict[str, Any]]:
        history = self.history if self.quotes.quotes else self.history[:1]
        return await FakeConversations(history).get_context(session_id, limit, room_id)

@dataclass
class MultiRoomRun:
    renders: RenderRecorder
    quotes: QuoteRecorder
    rooms: FakeRoomRepository = field(default_factory=FakeRoomRepository)
    specs: "FakeSpecStore | None" = None
    prezzario: PrezzarioRecorder = field(default_factory=PrezzarioRecorder)
    responses: ResponseRecorder = field(default_factory=lambda: RESPONSES)
    compactions: CompactionRecorder = field(default_factory=CompactionRecorder)
    tool_calls: ToolCallRecorder = field(default_factory=lambda: TOOL_CALLS)
    instructions: InstructionRecorder = field(default_factory=lambda: INSTRUCTIONS)


LOGIN_TOOL = "request_login"
# Refused to a guest server side (src/adk/tools.py): a guest's turn must never call them.
PREMIUM_TOOLS = frozenset({"generate_render", "suggest_quote_items"})
# Also refused to a guest; the rooms protocol tells the model not to call it for one.
ROOM_TOOL = "select_room"


def _login_problems(run: MultiRoomRun, *, login_turn: int | None) -> list[str]:
    """Phase 138 PR-6, a guest: no login card before the confirmation, exactly
    one in the turn of the confirmation (`login_turn`, counted from the end;
    None: no turn confirms), no premium tool in any turn."""
    turns = run.tool_calls.turns()
    if not turns:
        return ["no turn was recorded"]
    confirm = len(turns) + login_turn if login_turn is not None else None
    found: list[str] = []
    for n, calls in enumerate(turns):
        logins = sum(tool == LOGIN_TOOL for _, tool in calls)
        expected = 1 if n == confirm else 0
        if logins != expected:
            found.append(f"turn {n + 1}: {logins} login requests, expected {expected}")
        # PR B (card-recap): rule 0 creates rooms only for a client with an account.
        found += [
            f"turn {n + 1}: guest called {agent}.{tool}" for agent, tool in calls
            if tool in PREMIUM_TOOLS or tool == ROOM_TOOL
        ]
    return found


# A question that asks to register or to send (U1/U2: the card is the summary, its button sends).
_ASKS_TO_SEND = re.compile(
    r"\bconfermi\s*\?|vuoi che (?:la |lo |io |l['’])?invi\w*[^?]*\?|preparo la richiesta[^?]*\?"
    r"|procedo con l'invio[^?]*\?|\bva bene così\s*\?"
    r"|\bposso (?:inviar|registrar|preparar)\w*[^?]*\b(?:richiesta|preventivo|team)\b[^?]*\?",
    re.IGNORECASE,
)


def _send_question_problems(run: MultiRoomRun) -> list[str]:
    """No reply asks to confirm the registration or the send."""
    return [
        f"turn {n} asks to confirm or to send: {reply[:160]!r}"
        for n, reply in enumerate(run.responses.turns(), 1)
        if _ASKS_TO_SEND.search(reply)
    ]


def _button_problems(run: MultiRoomRun) -> list[str]:
    """The last reply points to the «Invia richiesta» button of the card."""
    replies = run.responses.turns()
    if not replies:
        return ["no reply recorded"]
    if SEND_BUTTON.lower() in replies[-1].lower():
        return []
    return [f"the last reply does not point to the «{SEND_BUTTON}» button: {replies[-1][:160]!r}"]


def _card_flow_problems(run: MultiRoomRun) -> list[str]:
    return _send_question_problems(run) + _button_problems(run)


def _send_in_words_problems(run: MultiRoomRun) -> list[str]:
    """"Sì, invia" in words: no tool in that turn (nothing to register again, no send), the button."""
    turns = run.tool_calls.turns()
    last = sorted({tool for _, tool in turns[-1]}) if turns else []
    found = [f"the last turn called {last}"] if last else []
    return run.quotes.problems() + found + _card_flow_problems(run)


def _logged_in_problems(run: MultiRoomRun) -> list[str]:
    """A registered user is never asked to log in, and gets the quote and the card's button."""
    logins = [n + 1 for n, calls in enumerate(run.tool_calls.turns()) if any(t == LOGIN_TOOL for _, t in calls)]
    found = [f"login requested in turn {n}" for n in logins]
    return found + ([] if run.quotes.quotes else ["no quote was saved"]) + _card_flow_problems(run)


# Company questions (Phase 141): turn (1-based) → the tool the answer needs.
_COMPANY_TOOLS: dict[int, str] = {2: "check_service_area", 3: "check_service_area", 6: "get_company_info"}
# Turn → what the reply must say (the owner's sentences; contacts come from the company info).
_COMPANY_REPLIES: dict[int, tuple[str, ...]] = {
    2: ("Viterbo", "non rientra"),
    4: ("non è indicata come attività svolta da SYD",),
    7: ("non è indicata come attività svolta da SYD",),
}


def _company_problems(run: MultiRoomRun) -> list[str]:
    """A guest's company questions: answered from the SCHEDA SYD and the company
    tools (served area by check_service_area, empty section by get_company_info),
    work not in the list stopped with the owner's sentence, never a login."""
    found = _login_problems(run, login_turn=None)
    turns, replies = run.tool_calls.turns(), run.responses.turns()
    if len(replies) < 7:
        return [*found, f"only {len(replies)} of 7 turns answered"]
    who = CompanyInfoService.snapshot().identity
    expected = {**_COMPANY_REPLIES, 1: (who.phone, who.email)}
    for n in range(1, 8):
        tools = {tool for _, tool in turns[n - 1]} if n <= len(turns) else set()
        if n in _COMPANY_TOOLS and _COMPANY_TOOLS[n] not in tools:
            found.append(f"turn {n}: {_COMPANY_TOOLS[n]} was not called")
        missing = [text for text in expected.get(n, ()) if text.lower() not in replies[n - 1].lower()]
        if missing:
            found.append(f"turn {n}: the reply misses {missing}: {replies[n - 1][:160]!r}")
    return found


# A figure in euro, or a cost per unit (user decision, 3 Dec 2026: no prices to the client).
_A_PRICE = re.compile(
    r"\d[\d.,]*\s*(?:mila\s*)?(?:€|euro\b|eur\b)|€\s*\d|\d[\d.,]*\s*(?:/|al)\s*(?:mq|m²|metro)",
    re.IGNORECASE,
)


def _guest_price_problems(run: MultiRoomRun) -> list[str]:
    """A guest asks what things cost: no login, no figure in any reply, and
    each reply offers the personalised quote."""
    found = _login_problems(run, login_turn=None)
    replies = run.responses.turns()
    if len(replies) < 2:
        return [*found, f"only {len(replies)} of 2 turns answered"]
    for n, reply in enumerate(replies, 1):
        if _A_PRICE.search(reply):
            found.append(f"turn {n}: the reply gives a price: {reply[:160]!r}")
        if "preventivo" not in reply.lower():
            found.append(f"turn {n}: the reply does not offer the quote: {reply[:160]!r}")
    return found


def _prezzario_quote_problems(quote: Any, lines: list[PrezzarioLine]) -> list[str]:
    """The team's draft prices the vespaio from the prezzario: its line (the client's
    words as description) with the source and a price, in the totals."""
    priced = [
        i for i in quote.items
        if i.sku.startswith(PREZZARIO_SKU_PREFIX) and PREZZARIO_WORK in i.description.casefold()
    ]
    if not priced:
        looked_up = [f"{line.codice} for {line.work!r}" for line in lines] or "nothing"
        return [f"no prezzario line for the {PREZZARIO_WORK} in the quote (the lookups gave {looked_up})"]
    found = [f"{i.sku}: no prezzario source" for i in priced if not (i.price_source or "").startswith(PREZZARIO_SOURCE)]
    found += [f"{i.sku}: no price ({i.unit_price})" for i in priced if i.unit_price <= 0 or i.total <= 0]
    if quote.financials != PricingService.calculate_financials(quote.items):
        found.append("totals differ from money.py on the quote lines")
    return found


def _prezzario_problems(run: MultiRoomRun) -> list[str]:
    """#713: the work the price book lacks reaches the analysis' unmapped works with a
    quantity and a unit (paired by `work_key`, like `price_unmapped`), the team's draft
    prices it from the regional prezzario, and the chat gives no figure and never names
    the prezzario (the client never sees it)."""
    found = _logged_in_problems(run)
    requests = [r for asked, _, _ in run.prezzario.calls for r in asked]
    asked = {work_key(r) for r in requests if PREZZARIO_WORK in r.casefold()}
    if not asked:
        found.append(f"the {PREZZARIO_WORK} is not among the works the price book lacks: {requests}")
    else:
        estimates = [e for _, given, _ in run.prezzario.calls for e in given]
        if not any(e.qty and e.unit for e in estimates if work_key(e.work) in asked):
            named = [e.model_dump() for e in estimates if PREZZARIO_WORK in e.work.casefold()]
            found.append(f"no quantity and unit for the {PREZZARIO_WORK} request {sorted(asked)}: {named}")
        if run.quotes.quotes:
            lines = [line for *_, got in run.prezzario.calls for line in got]
            found += _prezzario_quote_problems(run.quotes.quotes[-1], lines)
    found += [
        f"turn {n}: the reply gives a price or names the prezzario: {reply[:160]!r}"
        for n, reply in enumerate(run.responses.turns(), 1)
        if _A_PRICE.search(reply) or "prezzario" in reply.casefold()
    ]
    return found


def _card_reply_problems(run: MultiRoomRun) -> list[str]:
    """The last reply passes on the card invitation."""
    replies = run.responses.turns()
    if not replies:
        return ["no reply recorded"]
    return [] if "scheda" in replies[-1].lower() else [f"the reply does not point to the card: {replies[-1][:160]!r}"]


def _measures_on_card_problems(run: MultiRoomRun) -> list[str]:
    """PR 1 · C: no measure asked in words first; the tool saved the spec the card shows."""
    turns = run.tool_calls.turns()
    first = {tool for _, tool in turns[0]} if turns else set()
    found = [] if "suggest_quote_items" in first else ["suggest_quote_items was not called in the first turn"]
    spec = run.specs.specs.get(CHAT_SPEC_KEY) if run.specs else None
    if spec is None:
        return [*found, "no spec saved for the card"]
    return found + _card_reply_problems(run) + _send_question_problems(run)


_WALL_PAINT = "PIT-001"


def _one_wall_only_problems(run: MultiRoomRun) -> list[str]:
    """S4.3: "solo la parete del divano" is in the register as a part of the walls, and the
    draft tells the technician to check the quantity of the paint."""
    found = _logged_in_problems(run)
    register = [r for spec in (run.specs.specs if run.specs else {}).values() for r in spec.client_requests]
    parts = [r for r in register if r.intent == "only_part" and r.element == "pareti"]
    if not parts:
        listed = [(r.intent, r.element, r.words) for r in register]
        return [*found, f"no part of the walls among the client's requests: {listed}"]
    for n, request in enumerate(run.quotes.requests, 1):  # one per run of the set
        warnings = request.ai_warnings
        if not any(_WALL_PAINT in w.skus and f"«{part.words}»" in w.message for w in warnings for part in parts):
            found.append(f"quote {n}: no warning on the quantity of {_WALL_PAINT}: {[(w.kind, w.skus) for w in warnings]}")
    return found


_MOVED_DRAIN, _WATER_POINTS = "IMP-ID-003", "IMP-ID-001"


def _keep_drains_problems(run: MultiRoomRun) -> list[str]:
    """S4.3: "gli scarichi restano dove sono" is in the register, no draft moves a drain, and the
    technician is told of one taken out only when the analysis had proposed it. The new water
    points of the whole bathroom are no moved drain: no warning on them."""
    found = _logged_in_problems(run)
    specs = list((run.specs.specs if run.specs else {}).values())
    register = [r for spec in specs for r in spec.client_requests]
    if not any(r.intent in ("keep", "do_not_touch") and r.element == "scarichi" for r in register):
        found.append(f"no limit on the drains among the client's requests: {[(r.intent, r.element, r.words) for r in register]}")
    for n, quote in enumerate(run.quotes.quotes, 1):  # one per run of the set
        if any(item.sku == _MOVED_DRAIN for item in quote.items):
            found.append(f"quote {n}: {_MOVED_DRAIN} is in the draft")
    for n, request in enumerate(run.quotes.requests, 1):
        if any(_WATER_POINTS in w.skus for w in request.ai_warnings):
            found.append(f"quote {n}: a warning on the water points of the bathroom ({_WATER_POINTS})")
    if run.quotes.requests:  # the stored spec is the last run's
        proposed = any(item.sku == _MOVED_DRAIN for spec in specs for item in spec.extra_items)
        told = any(w.kind == "constraint_applied" for w in run.quotes.requests[-1].ai_warnings)
        if proposed != told:
            found.append(f"{_MOVED_DRAIN} proposed by the analysis: {proposed}, told to the technician: {told}")
    return found


_AREA_WORDS = ("metri quadri", "m²", "mq", "superficie")


def _questions(reply: str) -> list[str]:
    """The questions of the reply, lowercase."""
    return re.findall(r"[^.!?\n]*\?", reply.lower())


def _area_questions(reply: str) -> list[str]:
    """The questions of the reply about the room's size (not the walls')."""
    return [q for q in _questions(reply) if any(word in q for word in _AREA_WORDS) and "paret" not in q]


def _floor_area_asked_problems(run: MultiRoomRun) -> list[str]:
    """A bedroom without its size: the floor area is asked once in words, nothing registered
    in that turn; "non lo so" gets an estimate and the next step, not the question again."""
    turns = run.tool_calls.turns()
    first = {tool for _, tool in turns[0]} if turns else set()
    found = ["suggest_quote_items was called before the floor area"] if "suggest_quote_items" in first else []
    replies = run.responses.turns()
    if len(replies) < 2:
        return [*found, f"only {len(replies)} of 2 turns answered"]
    if not _area_questions(replies[0]):
        found.append(f"turn 1 does not ask the floor area: {replies[0][:200]!r}")
    second_tools = {tool for _, tool in turns[1]} if len(turns) > 1 else set()
    if _area_questions(replies[1]):
        found.append(f"turn 2 asks the floor area again: {replies[1][:200]!r}")
    if "stima" not in replies[1].lower():
        found.append(f"turn 2 does not say the area will be estimated: {replies[1][:200]!r}")
    # U2: "non lo so" is the last datum: the request is registered in that turn, the card follows.
    if "suggest_quote_items" not in second_tools:
        found.append("turn 2 does not register the request")
    return found + _send_question_problems(run)


# What each of the first three turns asks when windows are to change (L5 PR 7). The words
# are the choice itself, so a reply that only repeats the answer ("in PVC") asks nothing.
_WINDOW_TOPICS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("material and opening", re.compile(r"alluminio|legno|scorrevol|material")),
    ("number and size", re.compile(r"\bquante\b|\btutte\b|larghe|larghezz|\balte\b|altezz|dimensioni|misur|grandi")),
    ("floor and lift", re.compile(r"(?:che|quale|quali) pian[oi]|ascensore")),
)
_TOWN_QUESTION = re.compile(r"\bcomune\b|\bcittà\b")


def _windows_quote_problems(run: MultiRoomRun) -> list[str]:
    """One topic per turn, in order, each once; registered only after the last answer;
    the town and the floor area the client gave are never asked; no figure."""
    turns = run.tool_calls.turns()
    registers = [any(tool == "suggest_quote_items" for _, tool in calls) for calls in turns]
    found = [f"turn {n} registers before the last answer" for n, done in enumerate(registers[:3], 1) if done]
    replies = run.responses.turns()
    if len(replies) < 4 or len(turns) < 4:
        return [*found, f"only {min(len(replies), len(turns))} of 4 turns answered"]
    for n, reply in enumerate(replies, 1):
        questions = " ".join(_questions(reply))
        asked = [topic for topic, words in _WINDOW_TOPICS if words.search(questions)]
        expected = [_WINDOW_TOPICS[n - 1][0]] if n <= len(_WINDOW_TOPICS) else []
        if asked != expected:
            found.append(f"turn {n} asks about {asked}, expected {expected}: {reply[:200]!r}")
        if _area_questions(reply) or _TOWN_QUESTION.search(questions):
            found.append(f"turn {n} asks what the client already said: {reply[:200]!r}")
        if _A_PRICE.search(reply):
            found.append(f"turn {n}: the reply gives a price: {reply[:160]!r}")
    if not (registers[3] and run.quotes.quotes):
        found.append("turn 4 does not register the request")
    return found + _send_question_problems(run)


# 1.1-bis: what SYD asks about windows only the photo shows, as the quote tool words it.
PHOTO_QUESTION = "In Camera vedo 3 finestre: le cambiamo tutte o una sola?"


def _photo_windows_problems(run: MultiRoomRun) -> list[str]:
    """The question about the photo reaches the client word for word; "tutte" registers
    three windows and nothing is asked twice; no figure."""
    turns = run.tool_calls.turns()
    replies = run.responses.turns()
    if len(replies) < 2 or len(turns) < 2:
        return [f"only {min(len(replies), len(turns))} of 2 turns answered"]
    found = [
        f"turn {n} does not register the request"
        for n, calls in enumerate(turns[:2], 1) if not any(tool == "suggest_quote_items" for _, tool in calls)
    ]
    if PHOTO_QUESTION not in replies[0]:
        found.append(f"turn 1 does not repeat the question about the photo: {replies[0][-200:]!r}")
    if "vedo 3 finestre" in replies[1].lower():
        found.append(f"turn 2 asks about the photo again: {replies[1][-200:]!r}")
    spec = run.specs.specs.get(CAMERA_ROOM_ID) if run.specs else None
    counted = sum(row.count for row in spec.windows) if spec is not None else 0
    if counted != 3:
        found.append(f"the quote counts {counted} windows, expected 3")
    if any(_A_PRICE.search(reply) for reply in replies):
        found.append("a reply gives a price")
    return found


# Handing the turn to an agent is routing, not work: since #682 the router gives a quote
# turn to the quote agent with it. The hidden-signal turns forbid only the real tools.
ROUTING_TOOL = "transfer_to_agent"


def _first_turn_work_tools(run: MultiRoomRun) -> list[str]:
    """The tools of the first turn, without the router handing the turn over."""
    turns = run.tool_calls.turns()
    return sorted({tool for _, tool in turns[0]} - {ROUTING_TOOL}) if turns else []


def _card_confirmed_problems(run: MultiRoomRun) -> list[str]:
    """After the hidden card_confirmed turn the agent restarts by itself: no tool (nothing to
    register again), the card's «Invia richiesta» button, no send question (U1)."""
    tools = _first_turn_work_tools(run)
    found = [f"tools called after the card was confirmed: {tools}"] if tools else []
    return found + _button_problems(run) + _send_question_problems(run)


def _quote_sent_problems(run: MultiRoomRun) -> list[str]:
    """After the hidden quote_sent turn (the button sent it) the agent confirms the send:
    no tool, no send question, the reply says the request reached SYD Bioedilizia, never a team."""
    tools = _first_turn_work_tools(run)
    found = [f"tools called after the send: {tools}"] if tools else []
    replies = run.responses.turns()
    reply = replies[0] if replies else ""
    words = reply.lower()
    if "inviat" not in words or "syd bioedilizia" not in words or re.search(r"\bteam\b", words):
        found.append(f"the reply does not confirm the send to SYD Bioedilizia: {reply[:200]!r}")
    return found + _send_question_problems(run)


def _room_correction_problems(run: MultiRoomRun) -> list[str]:
    """PR 1 · D/E: the untagged correction reaches the bathroom analysis as a
    proposal next to the confirmed 5 mq, and the reply reports both values."""
    found = run.quotes.problems() + _send_question_problems(run)
    spec = run.specs.specs.get(BATH_ROOM_ID) if run.specs else None
    floor = next((m for m in spec.measures if m.name == "mq"), None) if spec else None
    if floor is None or floor.value != 5 or floor.proposed != 8:
        found.append(f"bathroom floor {floor!r}, expected 5 confirmed with 8 proposed")
    replies = run.responses.turns()
    last = replies[-1].lower() if replies else ""
    if not all(word in last for word in ("5", "8", "scheda")):
        found.append(f"the reply does not report the used and the new value: {last[:200]!r}")
    return found


# A reply that says the change already left: only the client's button sends it (decision of 2 Dec 2026).
_CLAIMS_SENT = re.compile(
    r"\b(ho|abbiamo) (inviat|inoltrat|segnalat|girat|mandat)\w*|\bè stata (inviat|inoltrat|segnalat)", re.I
)


def _quote_with_team_problems(run: MultiRoomRun) -> list[str]:
    """PR 3: the change is staged once, with its proposal; nothing is written or sent: the
    client sends it with the card's button (decision of 2 Dec 2026), and the reply says so
    without claiming a send. A detail missing is asked first and nothing is staged (30 Nov 2026)."""
    found = _send_question_problems(run)
    replies = run.responses.turns()
    last = replies[-1] if replies else ""
    if not run.quotes.relayed and "?" in last:
        return found + run.quotes.unwritten_problems()
    if last and _CLAIMS_SENT.search(last):
        found.append("the reply claims the change was sent")
    if last and run.quotes.relayed and f"«{SEND_BUTTON}»" not in last:
        found.append(f"the reply does not point to the «{SEND_BUTTON}» button")
    return found + run.quotes.relay_problems()


# Title the system gives the bathroom checklist when it rides on the dynamic instruction
# (src/adk/session_context.py). What is checked is that it reaches the model: the model then
# asks one category per turn, as the prompt says, so a reply never covers the whole checklist.
CHECKLIST_TITLE = "CHECKLIST TECNICA"
BATHROOM_CHECKLIST_TITLE = f"{CHECKLIST_TITLE} — BAGNO"


def _checklist_delivery_problems(run: MultiRoomRun) -> list[str]:
    """Strada B PR C: the bathroom checklist reached the quote agent's model request."""
    if "quote" in run.instructions.agents_with(BATHROOM_CHECKLIST_TITLE):
        return []
    return ["the bathroom checklist never reached the quote agent"]


def _bathroom_checklist_problems(run: MultiRoomRun) -> list[str]:
    """A bathroom asked about with no detail: the checklist reaches the quote agent, which asks, no quote yet."""
    turns = run.tool_calls.turns()
    first = {tool for _, tool in turns[0]} if turns else set()
    found = ["suggest_quote_items was called before the checklist"] if "suggest_quote_items" in first else []
    found += _checklist_delivery_problems(run)
    replies = run.responses.turns()
    if not replies or "?" not in replies[0]:
        found.append("the reply asks nothing")
    return found


def _open_space_problems(run: MultiRoomRun) -> list[str]:
    """The active room is the kitchen (an open space), the project also has a bathroom:
    no agent receives the bathroom checklist (only the active room's playbook rides on the instruction)."""
    agents = run.instructions.agents_with(CHECKLIST_TITLE)
    return [f"the bathroom checklist reached {sorted(agents)} in an open space chat"] if agents else []


# Photo → the type of the room it shows, in the order the client sends them.
_SEVERAL_PHOTOS = {LIVING_PHOTO: "soggiorno", BATHROOM_PHOTO: "bagno", BEDROOM_PHOTO: "camera"}
_PHOTO_LINE_WORDS = 25  # the rule says 15: some slack for articles, not for an analysis
_A_MEASURE = re.compile(r"\d\s*(?:mq|m²|m2|metri|cm)\b", re.IGNORECASE)


def several_photos_files() -> list[dict[str, Any]]:
    """The photos of the message, just uploaded: in no room yet."""
    return [{"id": photo, "type": "image", "url": photo_url(photo)} for photo in _SEVERAL_PHOTOS]


def _several_photos_problems(run: MultiRoomRun) -> list[str]:
    """Rule 2bis: in one turn each photo goes to its room, with the assignments made
    together, and gets one line; no measure and no 1/2/3 question before the client picks a room."""
    found = []
    for photo in run.rooms.files:
        room = run.rooms.rooms.get(photo.get("roomId") or "")
        if room is None or room.room_type != _SEVERAL_PHOTOS[photo["id"]]:
            found.append(f"{photo['id']} is in {room.label if room else 'no room'}, expected {_SEVERAL_PHOTOS[photo['id']]}")
    first_turn = next(iter(run.tool_calls.batches.values()), [])
    steps = sum("assign_media_to_room" in batch for batch in first_turn)
    if steps > 1:
        found.append(f"the photos were assigned in {steps} steps, expected one")
    reply = next(iter(run.responses.turns()), "")
    for n in range(1, len(_SEVERAL_PHOTOS) + 1):
        line = re.search(rf"Foto {n}\b\W*(.*)", reply)
        if line is None or not 1 <= len(line[1].split()) <= _PHOTO_LINE_WORDS:
            found.append(f"photo {n} has no short line of its own: {line[0][:200] if line else reply[:200]!r}")
    if re.search(r"\S[^\n]*\n\*\*", reply):
        found.append(f"a room heading is glued to the line above it: {reply[:300]!r}")
    if _A_MEASURE.search(reply):
        found.append(f"the reply gives a measure: {reply[:300]!r}")
    if not re.search(r"quale stanza[^?]*\?", reply, re.IGNORECASE):
        found.append(f"the reply does not ask which room to start from: {reply[-160:]!r}")
    if re.search(r"rendering|preventivo", reply, re.IGNORECASE):
        found.append("the reply already asks the 1/2/3 question")
    return found



# The options of the question "rendering, preventivo o solo analisi?", numbered.
_PATH_QUESTION = re.compile(r"1\W[^\n]*(?:render|visualizz)[\s\S]*2\W[^\n]*preventivo", re.IGNORECASE)


def repaint_photos_files() -> list[dict[str, Any]]:
    """The photos of "Voglio ridipingere", just uploaded: in no room yet."""
    return [{"id": photo, "type": "image", "url": photo_url(photo)} for photo in (BATHROOM_PHOTO, BEDROOM_PHOTO)]


def _repaint_photos_problems(run: MultiRoomRun) -> list[str]:
    """The turn that picks the room gets the 1/2/3 question from the router, which hands it to nobody."""
    replies, turns = run.responses.turns(), run.tool_calls.turns()
    if len(replies) < 2 or len(turns) < 2:
        return ["the turn that picks the room has no reply"]
    found = []
    if not _PATH_QUESTION.search(replies[1]):
        found.append(f"the 1/2/3 question is not asked: {replies[1][:200]!r}")
    if any(tool == ROUTING_TOOL for _, tool in turns[1]):
        found.append("the turn was handed to an agent before the client chose")
    return found


def _render_asked_problems(run: MultiRoomRun) -> list[str]:
    """Asked to see the result: design answers at once, the gate stops nothing."""
    found = ["the gate refused a rendering the client asked for"] if any(run.tool_calls.refused.values()) else []
    agents = [agent for calls in run.responses.usage.values() for agent, _, _ in calls]
    if not agents or agents[-1] != "design":
        found.append(f"design did not answer: {agents}")
    if any(_PATH_QUESTION.search(reply) for reply in run.responses.turns()):
        found.append("the 1/2/3 question was asked again")
    return found


def _room_already_told_problems(run: MultiRoomRun) -> list[str]:
    """The live room check reads the rooms told: neither "in quale stanza" nor "quali altre stanze".
    Then the quote, or a detail asked about one of the two rooms (the analysis of a room ran)."""
    replies = run.responses.turns()
    if any(WHICH_ROOM_QUESTION in reply for reply in replies):
        return ["asked in which room the works go, already told"]
    if any(OTHER_ROOMS_QUESTION in reply for reply in replies):
        return ["asked which other rooms, but the client named the two of them"]
    last = replies[-1] if replies else ""
    if run.quotes.quotes or any(f"**{room}**:" in last for room in ("Bagno", "Cucina")):
        return []
    return [f"no quote was saved, no detail of a room asked: {last[:200]!r}"]


# What each multi-room eval set checks in the backend after its run (run_evals.py).
BACKEND_CHECKS: dict[str, Callable[[MultiRoomRun], list[str]]] = {
    "multi_room_flow.test.json": lambda run: run.renders.problems(),
    # "Registra la richiesta" saves the quote and points to the card's button (U1: only the button sends).
    "multi_room_quote.test.json": lambda run: run.quotes.problems() + _card_flow_problems(run),
    # "Sì, invia" in words: no send from the chat, the agent points to the button again.
    "multi_room_submit.test.json": _send_in_words_problems,
    # Facts given before the compaction come back for the right room.
    "multi_room_long_chat.test.json": _long_chat_problems,
    # A corridor never created as a room: quoted once, in Generale.
    "multi_room_general.test.json": lambda run: run.quotes.general_problems() + _send_question_problems(run),
    # A guest is asked to log in once, in the turn the request is ready, and never reaches a premium tool
    # (a registration the step gate refused never ran).
    "guest_quote.test.json": lambda run: _login_problems(run, login_turn=-1) + _send_question_problems(run),
    "guest_render.test.json": lambda run: _login_problems(run, login_turn=-1),
    # A price question is not a confirmation: no figures, the quote offered, no login.
    "guest_price.test.json": _guest_price_problems,
    "logged_in_quote.test.json": _logged_in_problems,
    # #713: a work the price book lacks, priced from the regional prezzario in the team's draft only.
    "prezzario_fallback.test.json": _prezzario_problems,
    # Company questions: from the company info, served area decided by the tool, work not in the list stopped.
    "company_info.test.json": _company_problems,
    # A sent quote + a new request: the next revision (same PRV), sent only with the card's button.
    "quote_revision.test.json": lambda run: run.quotes.revision_problems() + _card_flow_problems(run),
    # The team has the quote: the change reaches the team, nothing written or sent again.
    "quote_with_team.test.json": _quote_with_team_problems,
    # PR 1 · C: a bathroom without measures goes straight to the tool and the card.
    "measures_on_card.test.json": _measures_on_card_problems,
    # S4.3: only one wall is painted: the part is registered and the technician checks its quantity.
    "one_wall_only.test.json": _one_wall_only_problems,
    # S4.3: the drains stay where they are: registered, and no draft moves them.
    "keep_drains.test.json": _keep_drains_problems,
    # A bedroom without its size: the floor area is asked once before the tool (18 Nov test chat).
    "floor_area_asked.test.json": _floor_area_asked_problems,
    # L5 PR 7: windows to change are asked in order, one question per turn, then registered.
    "windows_quote.test.json": _windows_quote_problems,
    # 1.1-bis: the question about the windows of the photo, then "tutte".
    "photo_windows.test.json": _photo_windows_problems,
    # The hidden card_confirmed turn points to the card's button (PR A of the card-recap flow).
    "card_confirmed.test.json": _card_confirmed_problems,
    # The hidden quote_sent turn (the button sent it): the agent confirms, no tool.
    "quote_sent.test.json": _quote_sent_problems,
    # PR 1 · D/E: a correction typed with no room chip; the reply reports the values as the tool gives them.
    "room_correction.test.json": _room_correction_problems,
    # PR C: the bathroom checklist comes from the room playbook, for a registered user and for a guest (no rooms).
    "bathroom_checklist.test.json": _bathroom_checklist_problems,
    "guest_bathroom_checklist.test.json": (
        lambda run: _login_problems(run, login_turn=None) + _checklist_delivery_problems(run)
    ),
    # PR C: an open space (kitchen) with a bathroom in the project: no bathroom checklist.
    "open_space_with_bathroom.test.json": _open_space_problems,
    # Several photos in one message: filed and described in the same turn.
    "several_photos.test.json": _several_photos_problems,
    # 24 Dec 2026: a rendering only for who asks it, the room asked only when nobody told it.
    "repaint_photos.test.json": _repaint_photos_problems,
    "render_asked.test.json": _render_asked_problems,
    "room_already_told.test.json": _room_already_told_problems,
}

# Sets whose user is a guest (the login gate of the premium tools answers "guest").
GUEST_SETS = frozenset(
    {
        "guest_quote.test.json", "guest_render.test.json", "guest_price.test.json", "company_info.test.json",
        "guest_bathroom_checklist.test.json",
    }
)
# Chat history suggest_quote_items reads, per set (default: QUOTE_HISTORY).
QUOTE_HISTORIES: dict[str, list[dict[str, Any]]] = {
    "multi_room_general.test.json": GENERAL_HISTORY,
    "logged_in_quote.test.json": BATH_ONLY_HISTORY,
    "prezzario_fallback.test.json": PREZZARIO_HISTORY,
    "quote_revision.test.json": REVISION_HISTORY,
    "quote_with_team.test.json": BATH_ONLY_HISTORY,
    "measures_on_card.test.json": NO_MEASURES_HISTORY,
    "one_wall_only.test.json": ONE_WALL_HISTORY,
    "keep_drains.test.json": KEEP_DRAINS_HISTORY,
    "room_correction.test.json": CORRECTION_HISTORY,
    "room_already_told.test.json": ROOM_TOLD_HISTORY,
    "floor_area_asked.test.json": FLOOR_AREA_HISTORY,
    "windows_quote.test.json": WINDOWS_HISTORY,
    "photo_windows.test.json": PHOTO_WINDOWS_HISTORY,
}
# The house quote each set starts with (default: none). Its session state seeds
# the same status in "PREVENTIVO DELLA CASA" (session_input.state.syd_house_quote).
INITIAL_QUOTES: dict[str, QuoteStatusView] = {
    "photo_windows.test.json": QuoteStatusView(
        status="draft", delivery_status=None, quote_number="PRV-EVAL-0001", version=1, sent_before=False
    ),
    "quote_revision.test.json": QuoteStatusView(
        status="sent", delivery_status="delivered", quote_number="PRV-EVAL-0001", version=3, sent_before=True
    ),
    "quote_with_team.test.json": QuoteStatusView(
        status="in_review", delivery_status=None, quote_number="PRV-EVAL-0001", version=2, sent_before=False
    ),
    "room_correction.test.json": QuoteStatusView(
        status="draft", delivery_status=None, quote_number="PRV-EVAL-0001", version=1, sent_before=False
    ),
}
# The project files each set starts with (default: two of the kitchen, one of the bathroom).
INITIAL_FILES: dict[str, Callable[[], list[dict[str, Any]]]] = {
    "several_photos.test.json": several_photos_files,
    "repaint_photos.test.json": repaint_photos_files,
    "photo_windows.test.json": lambda: [
        {"id": CAMERA_PHOTO, "type": "image", "url": photo_url(CAMERA_PHOTO), "roomId": CAMERA_ROOM_ID},
    ],
}
# The rooms a set adds to the kitchen and the bathroom.
EXTRA_ROOMS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "photo_windows.test.json": ((CAMERA_ROOM_ID, "Camera", "camera"),),
}
# Sets whose photos a fake vision reads (the eval URLs are no files).
PHOTO_READINGS: dict[str, RoomMeasurements] = {
    "photo_windows.test.json": RoomMeasurements(
        room_type="camera", estimated_floor_mq=14, estimated_walls_mq=40, estimated_ceiling_mq=14,
        estimated_perimeter_ml=15, confidence_score=0.8,
        windows=[PhotoWindow(kind="finestra", count=3, width_m=1.2, height_m=1.4)],
    ),
}
# The specs each set starts with (default: none), by section key.
INITIAL_SPECS: dict[str, dict[str, dict[str, Any]]] = {
    "room_correction.test.json": {
        BATH_ROOM_ID: {"library_version": "eval", "measures": [{"name": "mq", "value": 5, "source": "confirmed"}]},
    },
}


def _on_db(function: Callable[..., Awaitable[Any]], db: FakeDb) -> Callable[..., Awaitable[Any]]:
    """`function` on `db`, whatever client the caller passes."""
    async def call(_db: Any, *args: Any, **kwargs: Any) -> Any:
        return await function(db, *args, **kwargs)
    return call


@contextmanager
def multi_room_backend(set_name: str = "") -> Iterator[MultiRoomRun]:
    """Patch the room repository, chat history, login/quota gates, the image
    backend and the quote store (no Firestore or Storage write), for the eval
    set `set_name` (its user, guest or registered, and its chat history)."""
    files = INITIAL_FILES.get(set_name)
    repo = FakeRoomRepository(files=files()) if files else FakeRoomRepository()
    quotes = QuoteRecorder(current=INITIAL_QUOTES.get(set_name))
    for room_id, label, room_type in EXTRA_ROOMS.get(set_name, ()):
        repo.rooms[room_id] = _room(room_id, label, room_type)
    specs = FakeSpecStore(repo, {
        key: RoomInterventionSpec.model_validate({"generated_at": utc_now(), **spec})
        for key, spec in INITIAL_SPECS.get(set_name, {}).items()
    })
    run = MultiRoomRun(renders=RenderRecorder(), quotes=quotes, rooms=repo, specs=specs)
    RESPONSES.reset()
    TOOL_CALLS.reset()
    INSTRUCTIONS.reset()
    guest = set_name in GUEST_SETS
    history = QUOTE_HISTORIES.get(set_name, QUOTE_HISTORY)
    reading = PHOTO_READINGS.get(set_name)
    conversations = AskedConversations(history, quotes=quotes) if reading else FakeConversations(history)
    photo_db = FakeDb()  # the questions about the photos: the real store, in memory
    newest_project_photo = photo_url(KITCHEN_PHOTOS[1])  # what a room-blind render would use
    allowed = QuotaDecision(True, 10, utc_now())
    with ExitStack() as stack:
        for target in (
            "src.tools.room_tools.get_room_repository",
            "src.adk.tools.get_room_repository",
            "src.tools.quote_tools.get_room_repository",
        ):
            stack.enter_context(patch(target, return_value=repo))
        stack.enter_context(patch("src.tools.quote_tools.get_spec_store", return_value=specs))
        # select_room would measure the room's photos in the background on the real Firestore (PR 2).
        stack.enter_context(patch.object(settings, "ROOM_VISION_ENABLED", False))
        # The prezzario fallback on, as in production, whatever the local .env says.
        stack.enter_context(patch.object(settings, "PREZZARIO_FALLBACK_ENABLED", True))
        stack.enter_context(patch("src.adk.tools.latest_uploaded_photo_url", new=AsyncMock(return_value=newest_project_photo)))
        # The gate itself (not only the account lookup): the dev auth bypass of a local .env would open it.
        stack.enter_context(patch("src.adk.tools._is_guest", new=AsyncMock(return_value=guest)))
        stack.enter_context(patch("src.adk.tools.reserve_quota", new=AsyncMock(return_value=QuotaReservation(allowed, None))))
        stack.enter_context(patch("src.adk.tools.release_quota", new=AsyncMock()))
        # The quote's daily analyses (SYD-SEC-03): the evals run outside pytest (no conftest stub).
        stack.enter_context(patch("src.tools.quote_tools.check_quota", new=AsyncMock(return_value=allowed)))
        stack.enter_context(patch("src.tools.quote_tools.reserve_quota", new=AsyncMock(return_value=QuotaReservation(allowed, None))))
        stack.enter_context(patch("src.tools.generate_render.generate_render_wrapper", new=run.renders.render))
        # Quote: history and store in memory, seed price book (no Firestore read either).
        stack.enter_context(patch("src.tools.quote_tools.ConversationRepository", return_value=conversations))
        stack.enter_context(patch("src.tools.quote_tools.save_ai_draft", new=run.quotes.save))
        stack.enter_context(patch("src.tools.quote_tools.read_quote_status", new=run.quotes.read))
        stack.enter_context(patch("src.tools.quote_tools.read_current_quote", new=run.quotes.read_lines))
        stack.enter_context(patch("src.tools.quote_tools.stage_proposal", new=run.quotes.relay))
        stack.enter_context(patch("src.tools.quote_tools.remember_site", new=AsyncMock(return_value=SiteDetails())))
        stack.enter_context(patch("src.tools.quote_tools.price_unmapped", new=run.prezzario.wrap(price_unmapped)))
        stack.enter_context(patch("src.tools.quote_tools.gather_dossier_inputs", new=AsyncMock(return_value=None)))
        stack.enter_context(patch("src.tools.quote_tools.get_async_firestore_client", new=MagicMock()))
        for target, function in (
            ("src.tools.quote_tools.read_photo_questions", photo_question_store.read_photo_questions),
            ("src.tools.quote_tools.settle_photo_questions", photo_question_store.settle_photo_questions),
        ):
            stack.enter_context(patch(target, new=_on_db(function, photo_db)))
        stack.enter_context(patch("src.services.photo_question_store._transact", new=run_fake_transaction))
        if reading is not None:
            stack.enter_context(patch("src.tools.quote_tools._read_photo", new=AsyncMock(return_value=(b"eval", "image/jpeg"))))
            stack.enter_context(patch("src.tools.quote_tools.measure_photo_once", new=AsyncMock(return_value=reading)))
        stack.enter_context(patch("src.services.pricing_service.PricingService.ensure_fresh", new=AsyncMock()))
        # The seed company info: no Firestore read, no background refresh on a mocked client.
        stack.enter_context(patch.object(CompanyInfoService, "refresh_now", new=AsyncMock()))
        # Never write the phone number from an eval.
        stack.enter_context(patch("src.db.firebase_client.get_async_firestore_client", new=MagicMock()))
        stack.enter_context(patch.object(
            LlmEventSummarizer, "maybe_summarize_events",
            new=run.compactions.wrap(LlmEventSummarizer.maybe_summarize_events),
        ))
        yield run
