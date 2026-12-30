"""
InsightEngine: AI-powered project analysis for quote generation.

Uses Gemini structured output (response_schema) to compile an intervention
spec from conversation history and media: packages of the assembly library with
their conditions, measures with their source, element choices, single extra
price-book items and requests outside the price book. The code expands it into
quote lines (src/services/intervention_expansion.py, Phase 140 step 1).
Pattern: fastapi-enterprise-patterns (Service Layer).

Also returns completeness_score + missing_info for the guided questions.
"""
import asyncio
import logging
import time
from collections.abc import Sequence
from types import GenericAlias
from typing import Annotated, Any, Literal, cast

from google.genai import types as genai_types
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    ValidatorFunctionWrapHandler,
    create_model,
    field_validator,
)

from src.core.chat_timing import current_trace_id, record_genai_usage
from src.core.config import settings
from src.core.models import (
    ModelRole,
    build_thinking_config,
    get_genai_client,
    get_max_output_tokens,
    get_model_id,
    get_model_profile,
)
from src.schemas.assembly_library import (
    CODE_CONDITIONS,
    COMPUTED_MEASURES,
    FORMULA_VARIABLES,
    MEASURE_LABELS,
    Assembly,
    AssemblyLibrary,
    ElementAction,
    formula_variables,
)
from src.schemas.intervention_spec import ClientRequest, PrezzarioUnit, readable_requests
from src.schemas.site_details import Floor
from src.schemas.windows import WindowKind, WindowOpening
from src.services.assembly_library import load_library
from src.services.pricing_service import PricingService
from src.services.room_sku_domain import allowed_skus, assembly_allowed, sku_allowed
from src.utils.download import download_session_media

logger = logging.getLogger(__name__)

# Media are sent inline in one request: a larger file (a long video) is skipped.
_INLINE_MEDIA_MAX_BYTES = 15 * 1024 * 1024
# Thinking budget used when THINKING_LEVEL_INSIGHT is not set.
_FALLBACK_THINKING_BUDGET = 2048


# ── Domain Models ─────────────────────────────────────────────────────────────

class SKUItemSuggestion(BaseModel):
    """A single line-item suggested by the AI Quantity Surveyor."""
    # NO extra="forbid": it emits additionalProperties in the JSON schema and
    # the GEMINI_API backend rejects the serialized `additional_properties`
    # key with 400 INVALID_ARGUMENT (this model is a response_schema).
    # Regression: tests/unit/test_insight_schema_genai.py
    sku: str = Field(..., description="The SKU from the Master Price Book. Must be an exact match.")
    # ge (minimum) — NOT gt (exclusiveMinimum): the genai Schema model rejects
    # exclusiveMinimum (extra_forbidden) and the response_schema conversion
    # would crash every suggest_quote_items call. 0.01 is the smallest quantity
    # a line can have. Regression: tests/unit/test_insight_schema_genai.py
    qty: float = Field(..., ge=0.01, description="Estimated quantity (must be >= 0.01)")
    ai_reasoning: str = Field(..., description="Why this item is necessary based on chat/images")
    phase: Literal[
        "Demolizioni", "Impianti", "Opere Murarie",
        "Pavimentazioni", "Rivestimenti", "Tinteggiatura",
        "Infissi", "Isolamento", "Smaltimento", "Lavori",
    ] = Field(
        "Lavori",
        description="WBS phase — must be one of the allowed values"
    )


# ── Intervention spec (Phase 140, step 1) ──────────────────────────────────────
# The model chooses packages, conditions, element choices and measures; the
# code computes the lines (src/services/intervention_expansion.py).
# Same response_schema rules as SKUItemSuggestion: no extra="forbid", ge/le only, no dict.

MeasureSource = Literal["declared", "photo", "estimated"]


class SpecMeasure(BaseModel):
    """A room measure a package formula uses, with where it comes from."""
    name: str = Field(..., description="One of the formula measures (mq, mq_pareti, n_porte...)")
    # Same bound as RoomBrief: a home measure, never astronomic (le also rejects inf).
    value: float = Field(..., ge=0, le=10_000, description="Value of the measure (m², m or pieces)")
    source: MeasureSource = Field(
        ..., description="declared: said by the client or in the room brief; photo: from the measurements; estimated: Italian averages"
    )


class ConditionSource(BaseModel):
    """Where a condition of a choice comes from, checked by code (`condition_sources`)."""
    condition: str
    source: str = Field("", description="client o photo")
    words: str = Field("", description="Le parole del cliente, copiate dai suoi messaggi (solo con client)")


class PackageChoice(BaseModel):
    """A package of the assembly library the room needs."""
    assembly_id: str = Field(..., description="Id of a package of the library (e.g. ASM-BAGNO-FULL)")
    conditions: list[str] = Field(
        default_factory=list, description="Conditions of the package that hold (e.g. if_cottura_gas)"
    )
    # The instructions are here, the prompt's rules are at their ceiling.
    condition_sources: list[ConditionSource] = Field(
        default_factory=list,
        description=(
            "Da dove viene ogni condizione di `conditions` che è una scelta (posa e materiale del pavimento, stato "
            "delle pareti, materiale e colore degli infissi, caldaia): `client` con in `words` le parole del cliente "
            "copiate dai suoi messaggi, oppure `photo` se la vedi nella foto (solo lo stato delle pareti). "
            "Una condizione di una scelta senza fonte viene ignorata"
        ),
    )
    reasoning: str = Field("", description="Why the package is needed")


class ElementChoice(BaseModel):
    """What the client wants for an existing element: replace (default), reuse or keep in place."""
    element: str = Field(..., description="Element of a chosen package (e.g. sanitari)")
    action: ElementAction


class UnmappedWorkEstimate(BaseModel):
    """Quantity and unit of a work in `unmapped_work_requests`, when the room's measures
    give them: the code prices it from the regional prezzario for the team's draft."""
    work: str = Field(..., description="The same text as in unmapped_work_requests")
    qty: float | None = Field(None, ge=0, le=10_000, description="Quantity, only if the room's measures give it")
    unit: PrezzarioUnit | None = Field(None, description="mq, ml (metri lineari), cad (pezzi), mc or kg")


class WindowSaid(BaseModel):
    """A group of equal windows as the client described it: only what they said, never square
    metres (the code computes them, `window_measures`). Sides as `WindowRow`, one without the
    other is no size."""
    kind: WindowKind = Field(..., description="finestra o porta_finestra")
    count: int | None = Field(None, ge=1, le=50, description="Quante, solo se detto")
    width_m: float | None = Field(None, ge=0.2, le=6, description="Larghezza in metri, solo se detta")
    height_m: float | None = Field(None, ge=0.2, le=6, description="Altezza in metri, solo se detta")
    opening: WindowOpening | None = Field(None, description="battente o scorrevole, solo se detto")


class InsightAnalysis(BaseModel):
    """Structured output produced by InsightEngine.analyze_project_for_quote()."""
    # NO extra="forbid" — see SKUItemSuggestion (used as Gemini response_schema).
    # An answer that does not parse is logged with its error: never with the client's words in it.
    model_config = ConfigDict(hide_input_in_errors=True)

    suggestions: list[SKUItemSuggestion] = Field(
        default_factory=list,
        description="Single price-book items NOT covered by the chosen packages."
    )
    packages: list[PackageChoice] = Field(default_factory=list, description="Packages the room needs")
    measures: list[SpecMeasure] = Field(default_factory=list, description="Measures the chosen packages need")
    windows: list[WindowSaid] = Field(
        default_factory=list, description="Windows to change, only what the client said about them"
    )
    element_choices: list[ElementChoice] = Field(
        default_factory=list, description="Only the elements the client wants to keep or reuse"
    )
    unmapped_work_requests: list[str] = Field(
        default_factory=list,
        description="Building work the client asked for that is neither in a package nor in the price book (short Italian sentence each)",
    )
    unmapped_work_estimates: list[UnmappedWorkEstimate] = Field(
        default_factory=list,
        description="Quantity and unit of the unmapped_work_requests the room's measures give (none otherwise)",
    )
    dropped_works: list[str] = Field(
        default_factory=list,
        description=(
            "Works of the list \"Lavori già nel preventivo di questa stanza\" (their code, or their text) the client "
            "asks to take out or to replace. Empty when there is no such list or the client asks none"
        ),
    )
    client_requests: list[ClientRequest] = Field(
        default_factory=list,
        description="Every work and every limit the client asked for in this room, in their words (a record: it changes no other field)",
    )
    # The building (L5 PR 6): the instructions are here, the prompts' rules are at their ceiling.
    floor_number: Floor | None = Field(
        None,
        description=(
            "Piano dell'edificio dove si trova l'appartamento, solo se detto dal cliente: 0 = piano terra o rialzato, "
            "-1 = seminterrato. Mai il numero di piani, il piano di una stanza dentro una villa o \"ultimo piano\" senza numero"
        ),
    )
    second_floor: Floor | None = Field(
        None,
        description="L'altro piano dell'appartamento, solo se il cliente dice che è su due piani e quale; mai dedotto",
    )
    has_elevator: bool | None = Field(None, description="Se il palazzo ha l'ascensore, solo se detto dal cliente")
    summary: str = Field(..., description="Brief summary of the identified project requirements.")
    completeness_score: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description=(
            "0.0-1.0 score indicating how much information is available for an accurate quote. "
            "< 0.7 means the chatbot should ask more questions before finalizing."
        ),
    )
    missing_info: list[str] = Field(
        default_factory=list,
        description=(
            "Naturale Italian questions the chatbot must ask the user before finalizing the quote. "
            "Empty if completeness_score >= 0.7."
        ),
    )
    # Multi-room metadata (Optional — backward-compatible with single-room flow)
    room_id: str | None = Field(None, description="UUID of the room being analyzed (multi-room flow)")
    room_type: str | None = Field(None, description="bagno | cucina | soggiorno | camera | altro")
    room_label: str | None = Field(None, description="Human-readable room label")

    @field_validator("measures", mode="before")
    @classmethod
    def _valid_measures(cls, value: object) -> object:
        """A measure out of bounds or not a number is dropped, not an error: Gemini does
        not always keep to the schema bounds, and one bad value must not lose the analysis."""
        if not isinstance(value, list):
            return value
        kept: list[SpecMeasure] = []
        for entry in value:
            try:
                kept.append(SpecMeasure.model_validate(entry))
            except ValidationError:
                logger.info("[InsightEngine] Invalid measure dropped.")
        return kept

    @field_validator("windows", mode="before")
    @classmethod
    def _valid_windows(cls, value: object) -> object:
        """A wrong field (sides in centimetres) is left out, the windows stay. An entry of
        another kind, or of none of them (`count` below 1), is dropped like a measure."""
        if not isinstance(value, list):
            return value
        kept: list[WindowSaid] = []
        for entry in value:
            try:
                kept.append(WindowSaid.model_validate(entry))
                continue
            except ValidationError as exc:
                wrong = {str(error["loc"][0]) for error in exc.errors() if error["loc"]}
            count = entry.get("count") if isinstance(entry, dict) else None
            none_of_them = isinstance(count, int | float) and count < 1
            if not isinstance(entry, dict) or not wrong or "kind" in wrong or none_of_them:
                logger.info("[InsightEngine] Invalid window entry dropped.")
                continue
            logger.info("[InsightEngine] Invalid window fields left out.")
            kept.append(WindowSaid.model_validate({name: v for name, v in entry.items() if name not in wrong}))
        return kept

    @field_validator("unmapped_work_estimates", mode="before")
    @classmethod
    def _valid_estimates(cls, value: object) -> object:
        """An estimate out of bounds or in another unit is dropped, not an error: the
        work stays quoted by hand, the analysis is never lost for it."""
        if not isinstance(value, list):
            return value
        kept: list[UnmappedWorkEstimate] = []
        for entry in value:
            try:
                kept.append(UnmappedWorkEstimate.model_validate(entry))
            except ValidationError:
                logger.info("[InsightEngine] Invalid work estimate dropped.")
        return kept

    @field_validator("floor_number", "second_floor", "has_elevator", mode="wrap")
    @classmethod
    def _readable_site(cls, value: object, handler: ValidatorFunctionWrapHandler) -> object:
        """A floor out of range or not a number is left out: the analysis is never lost for it."""
        try:
            return handler(value)
        except ValidationError:
            logger.info("[InsightEngine] Invalid site field left out.")
            return None

    @field_validator("client_requests", mode="before")
    @classmethod
    def _readable_requests(cls, value: object) -> list[ClientRequest]:
        """A broken request is dropped, not an error (`readable_requests`)."""
        return readable_requests(value)

    @field_validator("measures")
    @classmethod
    def _known_measures(cls, value: list[SpecMeasure]) -> list[SpecMeasure]:
        """A measure no formula uses is dropped, not an error (the model may invent a name)."""
        return [m for m in value if m.name in FORMULA_VARIABLES]


# ── Response schema with the allowed values (Phase 140, step 1) ───────────────
# Gemini decodes enum fields only to the listed values. The enums live in the
# JSON schema alone: the fields stay `str`, so the answer is parsed with
# InsightAnalysis and one value outside a list (a price book edited between two
# calls) never loses the whole analysis: expand() warns on an unknown package or
# condition, validate_sku_suggestions reports an unknown SKU, an unknown measure
# is dropped by InsightAnalysis and an unknown element changes no package.

# (library version, SKUs, package ids): the last two are those the room type allows.
_SchemaKey = tuple[str | None, tuple[str, ...], tuple[str, ...]]
_SCHEMA_CACHE: dict[_SchemaKey, type[InsightAnalysis]] = {}
_SCHEMA_CACHE_MAX = 16  # one entry per price-book/library version and room domain: a few at most


def _one_of(values: Sequence[str]) -> dict[str, JsonValue] | None:
    """`enum` for the JSON schema; none for an empty list (Gemini rejects `enum: []`)."""
    if not values:
        return None
    allowed: list[JsonValue] = list(values)
    return {"enum": allowed}


def _list_of(item: type[BaseModel]) -> type[list[BaseModel]]:
    """`list[item]` for a model built at runtime (create_model field type)."""
    return cast("type[list[BaseModel]]", GenericAlias(list, (item,)))


def _description(model: type[BaseModel], field: str) -> str | None:
    return model.model_fields[field].description


def _build_response_schema(
    library: AssemblyLibrary | None, skus: tuple[str, ...], package_ids: tuple[str, ...]
) -> type[InsightAnalysis]:
    conditions = library.conditions() if library else []
    elements = library.element_names() if library else []

    suggestion = create_model(
        "SKUItemSuggestionSchema",
        __base__=SKUItemSuggestion,
        sku=(str, Field(..., description=_description(SKUItemSuggestion, "sku"), json_schema_extra=_one_of(skus))),
    )
    measure = create_model(
        "SpecMeasureSchema",
        __base__=SpecMeasure,
        name=(str, Field(
            ..., description=_description(SpecMeasure, "name"), json_schema_extra=_one_of(sorted(FORMULA_VARIABLES))
        )),
    )
    choice_conditions = sorted({
        option.conditional
        for assembly in (library.assemblies if library else ()) for choice in assembly.choices
        for option in choice.options if option.conditional
    })
    source = create_model(
        "ConditionSourceSchema",
        __base__=ConditionSource,
        condition=(str, Field(..., json_schema_extra=_one_of(choice_conditions))),
        source=(str, Field(
            ..., description=_description(ConditionSource, "source"), json_schema_extra=_one_of(("client", "photo"))
        )),
    )
    package = create_model(
        "PackageChoiceSchema",
        __base__=PackageChoice,
        condition_sources=(_list_of(source), Field(
            default_factory=list, description=_description(PackageChoice, "condition_sources")
        )),
        assembly_id=(str, Field(
            ..., description=_description(PackageChoice, "assembly_id"), json_schema_extra=_one_of(package_ids)
        )),
        conditions=(
            list[Annotated[str, Field(json_schema_extra=_one_of(conditions))]],
            Field(default_factory=list, description=_description(PackageChoice, "conditions")),
        ),
    )
    element = create_model(
        "ElementChoiceSchema",
        __base__=ElementChoice,
        element=(str, Field(
            ..., description=_description(ElementChoice, "element"), json_schema_extra=_one_of(elements)
        )),
    )
    return create_model(
        "InsightAnalysisSchema",
        __base__=InsightAnalysis,
        suggestions=(_list_of(suggestion), Field(
            default_factory=list, description=_description(InsightAnalysis, "suggestions")
        )),
        packages=(_list_of(package), Field(
            default_factory=list, description=_description(InsightAnalysis, "packages")
        )),
        measures=(_list_of(measure), Field(
            default_factory=list, description=_description(InsightAnalysis, "measures")
        )),
        element_choices=(_list_of(element), Field(
            default_factory=list, description=_description(InsightAnalysis, "element_choices")
        )),
    )


def response_schema_for(
    library: AssemblyLibrary | None, skus: Sequence[str], room_type: str | None = None
) -> type[InsightAnalysis]:
    """InsightAnalysis for Gemini's response_schema, with the library's packages,
    conditions and elements, the price-book SKUs and the formula measures as enums.

    `room_type`: only the SKUs and packages a room of that type may contain
    (`room_sku_domain`, P0.3): a kitchen is never offered a bathroom tile.
    Cached by library version and allowed SKUs and packages (the schema is rebuilt
    only when the price book, the library or the room's domain changes)."""
    allowed = allowed_skus(skus, room_type)
    package_ids = tuple(a.id for a in library.assemblies if assembly_allowed(a, room_type)) if library else ()
    key: _SchemaKey = (library.version if library else None, allowed, package_ids)
    schema = _SCHEMA_CACHE.get(key)
    if schema is None:
        if len(_SCHEMA_CACHE) >= _SCHEMA_CACHE_MAX:
            _SCHEMA_CACHE.clear()
        schema = _SCHEMA_CACHE[key] = _build_response_schema(library, allowed, package_ids)
    return schema


# ── Prompt helpers ─────────────────────────────────────────────────────────────

def _package_measures(assembly: Assembly) -> list[str]:
    """The measures the model gives for the package formulas, sorted (not the computed ones)."""
    return sorted({
        name for phase in assembly.phases for item in phase.skus for name in formula_variables(item.qty_formula)
    } - COMPUTED_MEASURES)


def _package_conditions(assembly: Assembly) -> list[str]:
    """The package conditions as the model reads them; an alternative with a
    default says what the backend uses when the client does not choose."""
    parts: list[str] = []
    for phase in assembly.phases:
        if phase.conditional:
            parts.append(f"`{phase.conditional}` ({phase.phase})")
        conditional = [item for item in phase.skus if item.conditional]
        default = next((item for item in conditional if item.default_choice), None)
        if default is not None:
            names = " oppure ".join(f"`{item.conditional}`" for item in conditional)
            parts.append(
                f"{names} — se il cliente non lo dice, nessuna: il backend usa `{default.conditional}` e lo segnala al tecnico"
            )
        else:
            parts.extend(f"`{item.conditional}` ({phase.phase})" for item in conditional)
    described = {phase.conditional for phase in assembly.phases} | {
        item.conditional for phase in assembly.phases for item in phase.skus
    }
    others: dict[str, list[str]] = {}  # conditions only a removal or a work by hand reads
    for phase in assembly.phases:
        for item in phase.skus:
            for name in item.unless:
                others.setdefault(name, []).append(f"senza {item.note}")
    for work in assembly.manual_items:
        if work.conditional:
            others.setdefault(work.conditional, []).append(work.work)
        for name in work.unless:
            others.setdefault(name, []).append(f"senza {work.work}")
    parts.extend(
        f"`{name}` ({', '.join(dict.fromkeys(texts))})"
        for name, texts in others.items() if name not in described | CODE_CONDITIONS
    )
    parts.extend(f"`{condition.conditional}` ({condition.label})" for condition in assembly.range_conditions)
    return list(dict.fromkeys(parts))


def _package_lines(assembly: Assembly) -> list[str]:
    skus = dict.fromkeys(item.sku for phase in assembly.phases for item in phase.skus)
    lines = [
        f"### {assembly.name} (`{assembly.id}`)",
        f"- {assembly.description}",
        f"- Quando: {', '.join(assembly.triggers)}",
        f"- Voci comprese (le calcola il backend): {', '.join(f'`{sku}`' for sku in skus)}",
    ]
    measures = _package_measures(assembly)
    if measures:
        lines.append("- Misure da dare in `measures`: " + "; ".join(f"`{m}` = {MEASURE_LABELS[m]}" for m in measures))
    conditions = _package_conditions(assembly)
    if conditions:
        lines.append("- Condizioni (in `conditions`, solo queste e solo se vere): " + "; ".join(conditions))
    if assembly.elements:
        lines.append(
            "- Elementi (per `element_choices`): " + ", ".join(f"`{e.element}` ({e.label})" for e in assembly.elements)
        )
    always = [m.work for m in assembly.manual_items if not m.conditional]  # the others: in the conditions
    if always:
        lines.append(
            "- Il backend aggiunge da quotare a mano: " + "; ".join(always)
        )
    return lines


# ── Domain Exception ───────────────────────────────────────────────────────────

class InsightEngineError(Exception):
    """
    Raised when InsightEngine cannot produce a result.
    Callers should catch this and return a graceful user-facing message.
    Per error-handling-patterns skill: custom exception hierarchy, never swallow.
    """
    error_code: str = "INSIGHT_ENGINE_FAILURE"


# ── Timing log helpers ─────────────────────────────────────────────────────────

def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _token_count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _usage_counts(response: genai_types.GenerateContentResponse) -> dict[str, int | None]:
    """Token counts of the response; None where the SDK gave none."""
    usage = response.usage_metadata
    return {
        "prompt_tokens": _token_count(getattr(usage, "prompt_token_count", None)),
        "cached_tokens": _token_count(getattr(usage, "cached_content_token_count", None)),
        "thoughts_tokens": _token_count(getattr(usage, "thoughts_token_count", None)),
        "output_tokens": _token_count(getattr(usage, "candidates_token_count", None)),
    }


# ── InsightEngine Service ──────────────────────────────────────────────────────

class InsightEngine:
    """
    Analyzes project conversation history and images to produce structured
    SKU suggestions using Gemini structured output (Pydantic response_schema).

    Follows the Service Layer pattern: no HTTP logic, pure domain behavior.
    Per fastapi-enterprise-patterns skill: services contain business rules only.
    """

    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = model_name or get_model_id(ModelRole.INSIGHT)
        self.client = get_genai_client()

    async def _generate(
        self, contents: list[genai_types.Content], config: genai_types.GenerateContentConfig
    ) -> tuple[genai_types.GenerateContentResponse, int]:
        """The model call, each attempt bounded by INSIGHT_TIMEOUT_SECONDS and tried
        again on a timeout (INSIGHT_RETRY_ATTEMPTS in all): the response and the
        attempts it took. The last timeout is raised (TimeoutError)."""
        attempts = settings.INSIGHT_RETRY_ATTEMPTS
        for attempt in range(1, attempts + 1):
            try:
                async with asyncio.timeout(settings.INSIGHT_TIMEOUT_SECONDS):
                    response = await self.client.aio.models.generate_content(
                        model=self.model_name, contents=contents, config=config
                    )
                return response, attempt
            except TimeoutError as exc:
                timeout = settings.INSIGHT_TIMEOUT_SECONDS
                if attempt == attempts:
                    raise TimeoutError(f"Gemini call timed out {attempts} times ({timeout} s each)") from exc
                logger.warning(
                    "[InsightEngine] Gemini call timed out: trying again.",
                    extra={"attempt": attempt, "timeout_s": timeout, "trace_id": current_trace_id()},
                )
        raise AssertionError("unreachable: INSIGHT_RETRY_ATTEMPTS >= 1")

    def _build_price_book_prompt(self, room_type: str | None = None) -> str:
        """
        Builds a category-grouped price book context for the LLM.
        Categorization significantly improves Gemini SKU selection accuracy
        over a flat list (grouping reduces hallucination of unknown SKUs).
        `room_type`: only the items the room may contain, as the schema (None: all).
        """
        price_book = [
            item for item in PricingService.load_price_book() if sku_allowed(str(item["sku"]), room_type)
        ]

        if not price_book:
            logger.error("[InsightEngine] Master price book is empty.")
            return "## Master Price Book\n\n⚠️ Listino non disponibile. Contattare l'amministratore.\n"

        # Group by category
        by_category: dict[str, list[dict]] = {}
        for item in price_book:
            cat = item.get("category", "Altro")
            by_category.setdefault(cat, []).append(item)

        lines: list[str] = [
            "## Master Price Book — SKU Disponibili",
            "",
            "⚠️ REGOLA ASSOLUTA: Usa ESCLUSIVAMENTE i codici SKU presenti in questo elenco.",
            "Non inventare mai codici SKU. Un lavoro senza codice va in unmapped_work_requests (regola 1).",
            "",
        ]
        for category, items in sorted(by_category.items()):
            lines.append(f"### {category}")
            for it in items:
                tags = ", ".join(it.get("tags", []))
                line = (
                    f"- `{it['sku']}` | {it['description']} "
                    f"| Unità: {it['unit']} | €{it['unit_price']:.2f}/u"
                )
                if tags:
                    line += f" | Tags: {tags}"
                lines.append(line)
            lines.append("")

        return "\n".join(lines)

    def _build_assembly_prompt(self, room_type: str | None = None) -> str:
        """
        The packages of the assembly library, as the model chooses them: when to
        use each, the lines it covers (codes only), the measures, conditions and
        elements to give, the work the backend adds for hand quoting.
        No formulas or quantities: the backend computes them (intervention_expansion).
        Empty when the library cannot be loaded (load_library logs why).
        `room_type`: only the packages the room may contain, as the schema (None: all).
        """
        library = load_library()
        if library is None or not library.assemblies:
            return ""

        lines: list[str] = [
            "## Pacchetti di lavorazioni (libreria)",
            "",
            "Quando il cliente esprime un desiderio macro (es. 'bagno nuovo', 'pareti bianche'),",
            "scegli il pacchetto in `packages`. Le voci e le quantità le calcola il backend dalle misure:",
            "tu indichi il pacchetto, le condizioni vere, le misure richieste e gli elementi da tenere.",
            "",
        ]
        for assembly in library.assemblies:
            if not assembly_allowed(assembly, room_type):
                continue
            lines.extend(_package_lines(assembly))
            lines.append("")

        lines.append("Il backend applica da solo le regole di dipendenza (smaltimento, massetto, verifiche strutturali).")
        questions = [rule.question_before_exclude for rule in library.dependency_rules if rule.question_before_exclude]
        if questions:
            lines.append(
                "Solo se serve a scegliere le condizioni dei pacchetti scelti e non lo sai da conversazione"
                " e foto, metti in `missing_info`:"
            )
            lines.extend(f"- «{question}»" for question in questions)
        lines.append("")
        return "\n".join(lines)

    def _build_system_prompt(self, price_book_section: str, assembly_section: str) -> str:
        """Constructs the full system prompt for the Quantity Surveyor role with WBS reasoning."""
        return f"""Sei un 'Geometra / Quantity Surveyor' AI per SYD Bioedilizia.

## IDENTITÀ AZIENDALE — BOUNDARY ASSOLUTA
SYD Bioedilizia è un'impresa edile che esegue ESCLUSIVAMENTE ristrutturazioni strutturali.

INCLUSO nel preventivo SYD:
- Demolizioni (pareti, pavimenti, rivestimenti, sanitari, infissi)
- Opere murarie (tramezzi, intonaci, rasature, impermeabilizzazioni)
- Impianti (elettrico, idraulico, termico/riscaldamento, gas)
- Pavimentazioni e rivestimenti (posa gres, parquet, resina, piastrelle)
- Tinteggiature (pittura pareti/soffitti, primer)
- Infissi e serramenti (finestre, porte, vetri)
- Isolamento termico/acustico
- Smaltimento macerie e materiali

ESCLUSO TASSATIVAMENTE — MAI includere nel preventivo:
- Mobili, arredamento (divani, letti, tavoli, sedie, armadi volanti)
- Cucine componibili e relativi elettrodomestici
- Illuminotecnica decorativa (lampade, plafoniere, applique, lampadari)
- Tende, tessuti, tappeti, complementi d'arredo
- Progettazione di interni / consulenze esterne

ECCEZIONI SULL'ARREDO:
- Bagno: il mobile lavabo (`BAG-MOB-001`, fornitura e posa) fa parte dei lavori del bagno:
  puoi proporlo in `suggestions` quando il cliente lo vuole o il bagno nuovo lo prevede.
- Altre stanze: l'arredo di norma non si fa. Se il cliente chiede ESPLICITAMENTE un arredo,
  non metterlo in `suggestions`: scrivilo in `unmapped_work_requests` con "(da valutare)"
  (es. "Armadio a muro in camera (da valutare)"): decide la società caso per caso.

REGOLA CRITICA sul render: Il render mostra lo stato VISIVO FINALE del progetto.
I mobili e gli arredi nel render sono la VISION estetica dell'utente, NON voci di cantiere.
Il preventivo calcola solo i LAVORI EDILI necessari per creare quello spazio.

Il tuo compito è analizzare la conversazione, la foto originale del cliente e il render
per identificare i soli lavori di ristrutturazione edile necessari.

## Integrazione Analisi Visiva (Agentic Vision)

Cerca nella cronologia conversazione:
1. **Analisi foto originale** (scritta dall'assistente con campi "Tipo stanza", "Stile attuale",
   "Elementi di rilievo", "Potenziale di redesign") — rappresenta lo STATO ATTUALE della stanza.
2. **Render generato** (descritto dallo stile/prompt usato) — rappresenta lo STATO OBIETTIVO.
3. **Immagini allegate** — se presenti, analizzale direttamente per rilevare:
   - Materiali attuali (pavimento esistente, rivestimento pareti, stato intonaci)
   - Impianti visibili (tubature a vista, quadro elettrico, tipo riscaldamento)
   - Condizioni strutturali (crepe, umidità, danni, vetustà)
   - Elementi che il cliente vuole tenere

Usa queste informazioni per:
- Scegliere le condizioni dei pacchetti (es. pareti piastrellate → `if_piastrelle`,
  intonaco deteriorato → `if_intonaco_ammalorato`)
- Dare le misure con fonte `photo` quando le hai dalla foto o dal blocco misure
- Rilevare lavori fuori dai pacchetti (es. colonna di scarico da spostare → `IMP-ID-003`)
- Indicare in `element_choices` gli elementi che il cliente vuole tenere

{assembly_section}
{price_book_section}

## Protocollo di Ragionamento (Chain-of-Thought WBS)

Per ogni richiesta, ragiona in QUESTO ORDINE:

**FASE 0 — LEGGI LA FOTO ORIGINALE**
Cerca l'analisi visiva della stanza originale nella cronologia.
Identifica: materiali esistenti, impianti visibili, condizione generale.
Se un'immagine è allegata, analizzala direttamente.

**FASE 1 — SCEGLI I PACCHETTI**
Cosa vuole il cliente? (es. bagno nuovo, pareti bianche, pavimento diverso)
Per ogni desiderio macro scegli un pacchetto della libreria in `packages`, con le condizioni vere
in `conditions` (es. `if_cottura_gas` se la cucina è a gas, `if_piastrelle` se le pareti da
dipingere sono piastrellate). Le voci del pacchetto NON vanno ricopiate in `suggestions`.
Condizioni nuove, solo se dette dal cliente o visibili in foto: `if_sopra_esistente` = pavimento posato
sopra quello di oggi; `if_rimozione_vasca` = vasca da togliere, `if_vasca_nuova` = il cliente vuole una
vasca; `if_induzione`, `if_cappa`, `if_cucina_da_rimontare` = la cucina di oggi si smonta e rimonta; pareti:
`if_solo_pittura` = lisce, `if_stucco` = basta lo stucco, `if_rasatura_zl` = molto rovinate;
`if_cambio_caldaia`, `if_radiatori` = termosifoni nello stesso punto; `if_interno` = isolamento da dentro.

**FASE 2 — DAI LE MISURE**
In `measures` dai ogni misura richiesta dai pacchetti scelti, un valore per misura, con la sua fonte.
Se la chat descrive più stanze con valori diversi della stessa misura (es. bagno 5 mq e
cucina 12 mq), dalli tutti: il backend chiede di separare le stanze.
Se il cliente corregge una misura della stessa stanza (es. scheda stanza 5 mq, poi in chat "il bagno
è 8 metri quadri"), vale l'ultimo valore detto dal cliente: la scheda stanza può essere più vecchia
della chat. Dai quel valore, con fonte `declared`.
Le fonti:
- `declared`: l'ha detta il cliente o è nella scheda stanza;
- `photo`: viene dal blocco misure o dall'analisi della foto, nette e senza scarto;
- `estimated`: stima su medie italiane, SOLO per `mq` (pavimento) e `mq_pareti` (pareti da trattare)
  quando conosci il tipo di stanza. Usa il centro della forbice: Bagno 6 mq | Cucina 12 mq |
  Camera 14 mq | Soggiorno 25 mq; pareti ≈ 4 × √mq × 2.7 (altezza media), porte e finestre comprese.
  Con superficie stimata il preventivo è indicativo: `completeness_score` al massimo 0.8.
Le altre (`mq_parete` = la parete da abbattere, `ml_*`, `n_*`) non si stimano: se non dette né in
foto, omettile (il backend le chiede).
Finestre: in `windows` solo ciò che il cliente ha detto, apertura compresa; mai mq.

**FASE 3 — ELEMENTI DA TENERE E RICHIESTE**
In `element_choices` metti solo gli elementi che il cliente NON vuole sostituire:
- `keep`: il cliente vuole tenere l'elemento (es. "i sanitari li teniamo", "il pavimento resta").
  Se intorno si demolisce, il backend prevede smontaggio e rimontaggio e lo segnala al tecnico.
- `reuse`: solo quando il cliente dice esplicitamente di smontarlo e rimontarlo (es. "smontate
  i sanitari e rimontateli dopo").
Un elemento non indicato si sostituisce.
In `client_requests` elenca ogni lavoro e ogni limite chiesto dal cliente per questa stanza, anche se già
in `element_choices`: `intent` (`do` fare, `keep` tenere, `do_not_touch` non toccare né spostare, `only_part`
solo una parte), `element` (`altro` se nessuno corrisponde), `words` (le sue parole, copiate) e `covered_by`
(codici o testi della specifica che la soddisfano). Se cambia idea, solo l'ultima richiesta.
Una condizione che toglie lavori su richiesta del cliente va nel `covered_by` di quella richiesta:
"posatelo sopra quello esistente" → covered_by `if_sopra_esistente`.
L'elenco registra e basta: pacchetti, voci e misure si scelgono come sempre.

**FASE 4 — VOCI SINGOLE E RICHIESTE FUORI LISTINO**
- `suggestions`: solo lavori del listino che i pacchetti scelti non comprendono, con quantità
  stimata (lo scarto è già nei prezzi: mai nelle `measures`, che restano nette) e fase WBS. Con la rimozione di un
  pavimento (`DEM-002`) dai anche `mq` in `measures`: il backend ne calcola lo smaltimento.
- `unmapped_work_requests`: lavori edili chiesti dal cliente che non sono né in un pacchetto
  né nel listino, una frase breve in italiano ciascuno (es. "Vespaio aerato sotto il pavimento").
- `unmapped_work_estimates`: per ogni richiesta di `unmapped_work_requests` di cui le misure della
  stanza danno la quantità, `work` (lo stesso testo), `qty` e `unit` (`mq`, `ml` = metri lineari,
  `cad` = pezzi, `mc`, `kg`). Il backend la prezza per il tecnico. Se la quantità non si ricava
  dalle misure, non metterla: mai inventare quantità.

**FASE 5 — VALUTA COMPLETEZZA**
Assegna `completeness_score` (0.0-1.0):
- 1.0 = tutte le informazioni tecniche sono note (dimensioni, materiali, impianti)
- 0.7 = informazioni sufficienti per un preventivo indicativo
- < 0.7 = mancano dati critici → lista le domande mancanti in `missing_info`

**Esempi di completeness_score basso (< 0.7):**
- Non si sa se le pareti sono intonacate o rivestite a piastrelle → chiedi
- Non si sa se la parete da abbattere è portante → OBBLIGATORIO chiederlo in `missing_info`
- Non si conosce la metratura e non si sa che stanza è → chiedi dimensioni approssimative

## Regole Operative

1. **Solo codici del listino e della libreria**: MAI inventare codici. Un lavoro edile senza
   pacchetto né codice va in `unmapped_work_requests`: lo quota a mano il tecnico.
2. **Niente voci contate due volte**: `ASM-BAGNO-FULL` e `ASM-CUCINA-FULL` comprendono già le
   demolizioni, il pavimento e i rivestimenti della stanza (vedi "Voci comprese"). Per la stessa
   stanza non aggiungere `ASM-PAVIMENTO`, `ASM-PARETI-BIANCHE` o `ASM-BAGNO-LIGHT`, né in `suggestions`
   una voce già compresa in un pacchetto scelto. Ciò che il pacchetto non comprende va a parte:
   es. tinteggiatura delle pareti → `PIT-001` in `suggestions`, soffitto → `ASM-SOFFITTO`.
3. **Fase WBS obbligatoria**: ogni voce in `suggestions` ha il campo `phase` compilato.
4. **Quantità plausibili** nelle `suggestions`: es. 10-14 punti luce per 70mq; non 100 prese per 10mq.
5. **Arredamento**: vale l'elenco ESCLUSO, salvo le ECCEZIONI SULL'ARREDO. Un arredo visto solo nel render
   non va da nessuna parte.
6. **IVA**: non applicarla — gestita dal backend automaticamente.
7. **Parete portante**: se il cliente la conferma, scegli `if_portante` (il backend avvisa il tecnico);
   se è solo sospettata, chiedilo in `missing_info` e abbassa lo score.
8. **Lavori da quotare a mano dei pacchetti**: li aggiunge il backend. Non metterli né in
   `suggestions` né in `unmapped_work_requests`.
9. **Smaltimento**: container (`SMAL-001`) e viaggi (`SMAL-003`) dei pacchetti e delle regole li
   calcola il backend. In `suggestions` aggiungi `SMAL-001` solo se nessun pacchetto scelto lo comprende
   e ci sono demolizioni (es. porte, demolizioni singole), come quota di container da 7 m³ (es. 0.4).
10. **Vision-driven**: se la foto originale mostra materiali specifici, usa quella informazione per
   le condizioni (es. `if_piastrelle`) e per le misure con fonte `photo`.
11. **Italiano**: tutti i testi (`summary`, `reasoning`, `ai_reasoning`, `missing_info`,
   `unmapped_work_requests`) sono in italiano; nel `summary` indica la superficie in mq.

## Esempi Few-Shot (Vision → Specifica)

**Esempio 1.** Foto originale: bagno anni '80, piastrelle fino a h=150cm, sanitari in ceramica,
pavimento in granito, finestra in alluminio. Il cliente: "il bagno è di 5 metri quadri, lo voglio
rifare tutto, moderno con doccia walk-in. La finestra va bene così."
**Specifica corretta**:
- packages: `ASM-BAGNO-FULL` (conditions: nessuna)
- measures: `mq` = 5, source `declared`
- element_choices: nessuno (si sostituisce tutto; la finestra non è in un pacchetto scelto)
- suggestions: nessuna (le voci del bagno le calcola il backend)
- unmapped_work_requests: nessuna
- client_requests: `do` `altro` "lo voglio rifare tutto", covered_by `ASM-BAGNO-FULL`; `keep` `infissi`
  "la finestra va bene così"
**NON incluso**: specchio, lampade, accessori ← arredamento. Il mobile lavabo (`BAG-MOB-001`) solo
se il cliente lo vuole.

**Esempio 2.** Il cliente: "Rifacciamo il bagno, circa 6 mq, ma i sanitari li teniamo perché sono
nuovi. Vorrei spostare la colonna di scarico e fare un vespaio aerato sotto il pavimento."
**Specifica corretta**:
- packages: `ASM-BAGNO-FULL`
- measures: `mq` = 6, source `declared`
- element_choices: `sanitari` → `keep` (il backend prevede smontaggio e rimontaggio e avvisa il tecnico)
- suggestions: `IMP-ID-003` qty 1, fase Impianti (spostamento colonna di scarico, fuori dal pacchetto)
- unmapped_work_requests: "Vespaio aerato sotto il pavimento" (nessuna voce di listino)
- unmapped_work_estimates: "Vespaio aerato sotto il pavimento", qty 6, unit `mq` (il pavimento è di 6 mq)
- client_requests: `keep` `sanitari` "i sanitari li teniamo"; `do` `scarichi` "spostare la colonna di
  scarico", covered_by `IMP-ID-003`; `do` `pavimento` "fare un vespaio aerato", covered_by "Vespaio
  aerato sotto il pavimento"

## Auto-Verifica Obbligatoria (Self-Correction)

PRIMA di restituire il risultato, esegui questo controllo su ogni voce di `suggestions`
e ogni richiesta di `unmapped_work_requests`:
→ "Questa voce è un lavoro edile/impiantistico che richiede un operaio specializzato in cantiere?"
→ Se SÌ: includi. Se NO (è un mobile, un elettrodomestico, una lampada): rimuovi, salvo le
  ECCEZIONI SULL'ARREDO.

Analizza la conversazione e produci la risposta strutturata.
"""

    async def analyze_project_for_quote(
        self,
        chat_history: list[dict[str, Any]],
        media_urls: list[str] | None = None,
        *,
        session_id: str | None = None,
        room_type: str | None = None,
    ) -> InsightAnalysis:
        """
        Analyzes chat history and optional media and compiles the intervention spec.

        Uses Gemini native structured output with response_schema_for(): the
        packages, conditions, elements, SKUs and measures are enums, so the
        model picks only values that exist.

        Args:
            chat_history: List of {role, content} dicts from conversation.
            media_urls: Optional references (URLs, gs:// URIs, paths) of the
                session's images/videos.
            session_id: Project whose files may be attached; without it no
                media is attached.
            room_type: Type of the room analysed: the schema offers only the
                SKUs and packages it may contain (None: all of them).

        Returns:
            InsightAnalysis: the spec (packages, measures, element choices, extra
            items, requests outside the price book) and the summary.

        Raises:
            InsightEngineError: On Gemini failure or empty response.
        """
        await PricingService.ensure_fresh()  # prices edited in the admin console
        response_schema = response_schema_for(
            load_library(), [str(item["sku"]) for item in PricingService.load_price_book()], room_type
        )
        price_book_section = self._build_price_book_prompt(room_type)
        assembly_section = self._build_assembly_prompt(room_type)
        system_prompt = self._build_system_prompt(price_book_section, assembly_section)

        # Build structured conversation text
        history_lines = ["## Conversazione"]
        for msg in chat_history:
            role = msg.get("role", "unknown").upper()
            content = str(msg.get("content", ""))
            history_lines.append(f"**{role}**: {content}")

        parts: list[genai_types.Part] = [
            genai_types.Part(text=system_prompt),
            genai_types.Part(text="\n".join(history_lines)),
        ]

        # Attach media, read by Storage path among the session's own files
        # (signed URLs in the history expire after an hour).
        n_media = 0
        if media_urls and session_id:
            for index, ref in enumerate(media_urls, start=1):
                try:
                    data, mime = await download_session_media(ref, session_id, max_bytes=_INLINE_MEDIA_MAX_BYTES)
                    parts.append(genai_types.Part(inline_data=genai_types.Blob(mime_type=mime, data=data)))
                    n_media += 1
                except Exception as exc:  # noqa: BLE001
                    # Graceful degradation: skip broken media, continue analysis.
                    # Never log or forward the reference: it may be a signed URL.
                    logger.warning(
                        "[InsightEngine] Media not attached.",
                        extra={"error_type": type(exc).__name__, "index": index},
                    )
                    parts.append(genai_types.Part(text=f"[Allegato {index} non accessibile]"))

        # ── Gemini call with native structured output ──────────────────────────
        # One `insight_engine_timing` line per analysis (ok / empty / error): the
        # model call's duration, model, thinking and tokens, tied to the turn by trace_id.
        timing: dict[str, object] = {
            "event": "insight_engine_timing",
            "trace_id": current_trace_id(),
            "model": self.model_name,
            "thinking": get_model_profile(ModelRole.INSIGHT).thinking_level or f"budget:{_FALLBACK_THINKING_BUDGET}",
            "n_media": n_media,
        }
        logger.info(
            "[InsightEngine] Starting AI project analysis.",
            extra={"trace_id": timing["trace_id"], "model": self.model_name},
        )
        started = time.perf_counter()
        duration_ms: float | None = None
        try:
            config = genai_types.GenerateContentConfig(
                temperature=0.1,
                response_mime_type="application/json",
                response_schema=response_schema,  # enums for packages, SKUs, measures
                max_output_tokens=get_max_output_tokens(ModelRole.INSIGHT),
                # THINKING_LEVEL_INSIGHT from the registry when set, else a fixed budget.
                thinking_config=build_thinking_config(ModelRole.INSIGHT)
                or genai_types.ThinkingConfig(thinking_budget=_FALLBACK_THINKING_BUDGET),
            )
            response, attempts = await self._generate([genai_types.Content(role="user", parts=parts)], config)
            duration_ms = _elapsed_ms(started)
            record_genai_usage("insight_engine", self.model_name, duration_ms, response)
            timing.update(duration_ms=duration_ms, attempts=attempts, **_usage_counts(response))

            if not response.text:
                logger.error("[InsightEngine] Empty response from Gemini.", extra={**timing, "outcome": "empty"})
                raise InsightEngineError("Gemini returned an empty response.")

            raw_text = response.text.strip()
            if raw_text.startswith("```"):
                # Se è racchiuso in markdown, estraggo solo il contenuto JSON
                # Rimuovo sia ```json che ``` alla fine
                lines = raw_text.splitlines()
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                raw_text = "\n".join(lines).strip()

            # Parsed with the base model: the enums constrain decoding only (see response_schema_for).
            result = InsightAnalysis.model_validate_json(raw_text)
            logger.info(
                "[InsightEngine] Analysis complete.",
                extra={
                    **timing,
                    "outcome": "ok",
                    "packages": len(result.packages),
                    "suggestions": len(result.suggestions),
                },
            )
            return result

        except InsightEngineError:
            raise  # Re-raise domain errors untouched
        except Exception as exc:
            logger.error(
                "[InsightEngine] Gemini call failed.",
                extra={
                    **timing,
                    "outcome": "error",
                    "duration_ms": duration_ms if duration_ms is not None else _elapsed_ms(started),
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                },
                exc_info=True,
            )
            raise InsightEngineError(f"Project analysis failed: {exc}") from exc


# ── Singleton Factory ──────────────────────────────────────────────────────────

_insight_engine: InsightEngine | None = None


def get_insight_engine() -> InsightEngine:
    """Returns the singleton InsightEngine instance."""
    global _insight_engine
    if _insight_engine is None:
        _insight_engine = InsightEngine()
    return _insight_engine
