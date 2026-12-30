"""
Room measurement from a photo.

One Gemini call (`ModelRole.VISION`) reads a room photo and gives structured
measurements (floor_mq, walls_mq, perimeter_ml, etc.) for
direct use in BOQ (Bill of Quantities) generation.

No code execution: it doubled the time and the cost of the call for a few simple
products (24 Dec 2026, two photos), and most measurements in production timed out.
CRITICAL: Output feeds directly into InsightEngine SKU quantity estimation.
"""
import logging
import time

from google.genai import types
from pydantic import BaseModel, Field, ValidationError, field_validator
from src.core.chat_timing import record_genai_usage
from src.core.models import (
    ModelRole,
    build_thinking_config,
    get_genai_client,
    get_max_output_tokens,
    get_model_id,
)
from src.schemas.windows import WindowKind
from src.utils.data_sanitizer import sanitize_line
from src.utils.json_parser import extract_json_response
from src.utils.vision_image import prepare_vision_image

logger = logging.getLogger(__name__)


# ── Domain Exception ───────────────────────────────────────────────────────────

class MeasurementError(Exception):
    """Raised when room measurement analysis cannot produce a result."""


# ── Domain Models ─────────────────────────────────────────────────────────────

class SurfaceWork(BaseModel):
    """Measurements and renovation scope for a single surface."""
    model_config = {"extra": "forbid"}
    surface: str = Field(..., description="floor | walls | ceiling | single_wall_N/S/E/W")
    estimated_mq: float = Field(..., ge=0.0, description="Estimated area in square meters")
    material_current: str = Field(..., description="Current material (ceramica, intonaco, parquet...)")
    condition: str = Field(..., description="excellent | good | fair | poor")
    needs_demolition: bool = Field(False, description="True if existing material must be removed")
    work_description: str = Field(..., description="Concise Italian description of the work needed")


class PhotoWindow(BaseModel):
    """Equal windows seen in the photo. A None side: not measured."""
    # A word the model adds on its own does not lose the window.
    model_config = {"extra": "ignore"}
    kind: WindowKind
    count: int = Field(..., ge=1, le=50)
    width_m: float | None = Field(default=None, ge=0.0)
    height_m: float | None = Field(default=None, ge=0.0)
    partly_hidden: bool = Field(default=False, description="Cut by the frame or covered: its size is not reliable")


class RoomMeasurements(BaseModel):
    """
    Structured output from RoomMeasurementAgent.
    Misure geometriche NETTE, senza scarto: lo scarto di posa è già compreso nei prezzi.
    """
    model_config = {"extra": "forbid"}
    room_type: str = Field(..., description="bagno | cucina | soggiorno | camera | altro")
    estimated_floor_mq: float = Field(..., ge=0.0, description="Floor area in mq")
    estimated_walls_mq: float = Field(..., ge=0.0, description="Total wall area minus openings, in mq")
    estimated_ceiling_mq: float = Field(..., ge=0.0, description="Ceiling area in mq (≈ floor_mq)")
    estimated_perimeter_ml: float = Field(..., ge=0.0, description="Room perimeter in linear meters")
    estimated_height_m: float = Field(default=2.7, ge=2.0, le=5.0, description="Estimated ceiling height")
    surfaces: list[SurfaceWork] = Field(default_factory=list)
    scale_reference: str = Field(
        default="",
        description="Object used as scale reference (e.g. 'porta standard 210cm', 'piastrella 30x30cm')"
    )
    confidence_score: float = Field(
        default=0.5, ge=0.0, le=1.0,
        description="0.0-1.0 — 1.0 = reference object found; 0.5 = estimated from standard proportions"
    )
    measurement_notes: str = Field(
        default="",
        description="How measurements were derived (perspective geometry, reference objects, defaults)"
    )
    # None: windows were never looked for (left out of a dump); []: none seen.
    windows: list[PhotoWindow] | None = Field(default=None, exclude_if=lambda windows: windows is None)

    @field_validator("windows", mode="before")
    @classmethod
    def _readable_windows(cls, value: object) -> object:
        """A window the model wrote badly is left out; the room's measures stay."""
        if value is None:
            return None
        kept: list[PhotoWindow] = []
        for entry in value if isinstance(value, list) else [value]:
            try:
                kept.append(PhotoWindow.model_validate(entry))
            except ValidationError:
                logger.warning("[MeasureRoom] Window entry not readable: left out.")
        return kept


# ── Reply schema ──────────────────────────────────────────────────────────────
# Sent to Gemini as `response_schema`, never used to read the reply: the models
# above read it, and keep the room when a window is badly written. No
# extra="forbid" (400 INVALID_ARGUMENT, see insight_engine.py), only ge/le, every
# field required. Names as above.

class _SurfaceReading(BaseModel):
    surface: str = Field(description="floor | walls | ceiling | single_wall_N/S/E/W")
    estimated_mq: float = Field(ge=0.0)
    material_current: str = Field(description="Materiale attuale")
    condition: str = Field(description="excellent | good | fair | poor")
    needs_demolition: bool
    work_description: str = Field(description="Lavoro necessario, in breve, in italiano")


class _WindowReading(BaseModel):
    kind: WindowKind
    count: int = Field(ge=1, le=50)
    width_m: float | None = Field(ge=0.0)
    height_m: float | None = Field(ge=0.0)
    partly_hidden: bool


class _RoomReading(BaseModel):
    # The model writes the fields in this order, with no reasoning before the JSON:
    # the scale and how the sizes come from it are written before the sizes.
    scale_reference: str = Field(description="Oggetto di riferimento usato per la scala")
    measurement_notes: str = Field(description="Il calcolo delle misure, in una o due frasi")
    room_type: str = Field(description="bagno | cucina | soggiorno | camera | altro")
    estimated_height_m: float = Field(ge=2.0, le=5.0)
    estimated_perimeter_ml: float = Field(ge=0.0)
    estimated_floor_mq: float = Field(ge=0.0)
    estimated_ceiling_mq: float = Field(ge=0.0)
    estimated_walls_mq: float = Field(ge=0.0)
    surfaces: list[_SurfaceReading]
    windows: list[_WindowReading]
    confidence_score: float = Field(ge=0.0, le=1.0)


# ── Prompt ────────────────────────────────────────────────────────────────────

_MEASURE_PROMPT = """\
Sei un Geometra AI specializzato in analisi fotogrammetrica di ambienti residenziali.
Il tuo compito è analizzare la foto e MISURARE le superfici da ristrutturare.

## METODO DI ANALISI (passo per passo)

**STEP 1 — IDENTIFICAZIONE OGGETTI DI RIFERIMENTO**
Cerca nella foto oggetti con dimensioni standard italiane:
- Porta interna: larghezza 80–90 cm, altezza 210 cm
- Porta finestra: altezza 210–240 cm
- Piastrella 30x30 cm, 60x60 cm (conta le fughe visibili per verificare)
- Radiatore standard: altezza 60 cm
- Interruttore elettrico: 8x8 cm
- Sanitari (WC): larghezza ≈ 36 cm, profondità ≈ 65 cm
- Lavandino bagno: larghezza ≈ 50–60 cm

Scegli UN oggetto di riferimento visibile e misura la sua altezza/larghezza in pixel.

**STEP 2 — CALCOLO SCALA**
Calcola a mente, senza scrivere codice:
1. Stimare il rapporto pixel/cm dall'oggetto di riferimento
2. Applicare la geometria prospettica per stimare larghezza × profondità del pavimento
3. Calcolare il perimetro e le superfici murarie (h standard 2.7m se non misurabile)

Se non riesci a misurare con un riferimento, usa le medie italiane per tipo stanza:
- Bagno: 4–7 mq, altezza 2.4–2.7m
- Cucina: 10–14 mq, altezza 2.7m
- Camera: 12–16 mq, altezza 2.7m
- Soggiorno: 18–28 mq, altezza 2.7m
In questo caso imposta confidence_score = 0.4

**STEP 3 — ANALISI CONDIZIONI PER SUPERFICIE**
Per ogni superficie visibile, valuta:
- Materiale attuale (ceramica, parquet, intonaco, carta da parati, gres...)
- Condizione (excellent/good/fair/poor)
- Se servono demolizioni prima dei lavori

**STEP 4 — CALCOLO SUPERFICI NETTE**
- Pareti nette = perimetro × altezza − aperture (ogni porta ≈ 2.0mq, finestra ≈ 1.4mq)
- NON aggiungere scarti o maggiorazioni: restituisci le superfici nette; lo scarto di posa è già compreso nei prezzi.

**STEP 5 — FINESTRE E PORTE-FINESTRE**
In `windows` elenca le aperture verso l'esterno che si vedono (non le porte interne), una voce per gruppo di aperture uguali:
- `kind`: "finestra" oppure "porta_finestra"; `count`: quante
- `width_m` e `height_m`: il vano in metri, con la stessa scala; null se non riesci a stimarli
- `partly_hidden`: true se l'apertura è tagliata dal bordo della foto o coperta (tenda, mobile)
Se non si vede nessuna finestra, lascia `windows` vuoto.

## FEW-SHOT EXAMPLES

**Esempio 1 — Bagno**
Oggetto riferimento: WC standard larghezza 36cm visibile.
Stima: stanza 2.3m × 2.8m = 6.4mq pavimento, h=2.4m
→ floor_mq: 6.4, walls_mq: 20.5 (perimetro 10.2m × 2.4h − 2 porte ≈ 4.0mq)

**Esempio 2 — Soggiorno**
Oggetto riferimento: porta 80cm larghezza visibile.
Stima: stanza 4.5m × 5.0m = 22.5mq, h=2.7m
→ floor_mq: 22.5, walls_mq: 46.8 (perimetro 19.0m × 2.7h − 3 aperture ≈ 4.5mq)

## RISPOSTA

In `scale_reference` scrivi l'oggetto di riferimento scelto, in `measurement_notes` il calcolo in una o due frasi.
Poi compila le misure, coerenti con quel calcolo. Il soffitto è di norma pari al pavimento.

RICORDA: Misura SOLO superfici fisiche della stanza. NON includere mobili o arredi nelle misure.
"""


# ── Agent ─────────────────────────────────────────────────────────────────────

def _cap_walls(measured: RoomMeasurements) -> RoomMeasurements:
    """The net walls cannot exceed perimeter × height: the model does the product by
    itself, and a wrong one would raise the quantities of the quote."""
    gross = round(measured.estimated_perimeter_ml * measured.estimated_height_m, 1)
    if gross <= 0 or measured.estimated_walls_mq <= gross:
        return measured
    logger.warning(
        "[MeasureRoom] Walls larger than perimeter × height: capped.",
        extra={"walls_mq": measured.estimated_walls_mq, "gross_mq": gross},
    )
    return measured.model_copy(update={"estimated_walls_mq": gross})


async def measure_room_from_photo(
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
) -> RoomMeasurements:
    """
    Estimates the surfaces of a room from its photo, for BOQ generation: the
    scale comes from an object of known size in the picture.

    Args:
        image_bytes: Raw image bytes (JPEG/PNG).
        mime_type: MIME type of the image.

    Returns:
        RoomMeasurements with floor_mq, walls_mq, per-surface conditions, and confidence score.

    Raises:
        Exception: If Gemini call fails. Callers should catch and fall back to defaults.
    """
    logger.info("[MeasureRoom] Starting agentic room measurement analysis...")

    image_bytes, mime_type = await prepare_vision_image(image_bytes, mime_type)
    client = get_genai_client()
    model = get_model_id(ModelRole.VISION)
    started = time.perf_counter()

    response = await client.aio.models.generate_content(
        model=model,
        contents=[
            types.Content(role="user", parts=[
                types.Part(text=_MEASURE_PROMPT),
                types.Part(inline_data=types.Blob(mime_type=mime_type, data=image_bytes)),
            ])
        ],
        config=types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=_RoomReading,
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            max_output_tokens=get_max_output_tokens(ModelRole.VISION),
            thinking_config=build_thinking_config(ModelRole.VISION),
        ),
    )
    record_genai_usage("measure_room", model, (time.perf_counter() - started) * 1000, response)

    text = response.text
    if not text:
        raise MeasurementError("Empty response from Gemini.")

    raw = extract_json_response(text)
    if not raw:
        raise MeasurementError("Could not extract JSON from Gemini response.")

    result = _cap_walls(RoomMeasurements.model_validate(raw))
    if result.windows is None:  # the prompt asks for them: none named is none seen
        result = result.model_copy(update={"windows": []})

    logger.info(
        "[MeasureRoom] Measurement complete.",
        extra={
            "room_type": result.room_type,
            "floor_mq": result.estimated_floor_mq,
            "walls_mq": result.estimated_walls_mq,
            "confidence": result.confidence_score,
            "scale_ref": result.scale_reference,
        },
    )
    return result


def format_measurements_for_insight(measurements: RoomMeasurements) -> str:
    """
    Formats RoomMeasurements as a structured text block for injection
    into the InsightEngine system prompt context.

    This replaces the Italian average defaults with vision-derived actuals,
    giving the InsightEngine precise quantities instead of estimates.

    The texts were read by a model in the photo, where a sign may hold
    instructions: each is cleaned and kept on one line.
    """
    lines = [
        "\n\n## Misure Stanza (stima dalla foto)",
        f"**Tipo stanza**: {sanitize_line(measurements.room_type)}",
        f"**Pavimento (netto)**: {measurements.estimated_floor_mq:.1f} mq",
        f"**Pareti totali nette**: {measurements.estimated_walls_mq:.1f} mq",
        f"**Soffitto**: {measurements.estimated_ceiling_mq:.1f} mq",
        f"**Perimetro**: {measurements.estimated_perimeter_ml:.1f} ml",
        f"**Altezza stimata**: {measurements.estimated_height_m:.1f} m",
        f"**Confidenza misura**: {measurements.confidence_score:.0%}"
        + (f" (ref: {sanitize_line(measurements.scale_reference)})" if measurements.scale_reference else ""),
        "",
        "**Condizioni per superficie**:",
    ]
    for s in measurements.surfaces:
        demo_flag = " [DEMOLIZIONE RICHIESTA]" if s.needs_demolition else ""
        lines.append(
            f"  • {sanitize_line(s.surface)}: {s.estimated_mq:.1f}mq | {sanitize_line(s.material_current)}"
            f" | condizione: {sanitize_line(s.condition)}{demo_flag}"
        )
        lines.append(f"    → {sanitize_line(s.work_description)}")

    lines += [
        "",
        "**Note misura**: " + (sanitize_line(measurements.measurement_notes) or "Medie italiane standard applicate."),
        "",
        "USA QUESTE MISURE come quantità base per gli SKU di pavimentazione, rivestimento e tinteggiatura.",
        "Misure nette, senza scarto, da usare come valori di partenza: `mq` = pavimento; "
        "`mq_pareti` solo se si trattano tutte le pareti, altrimenti la parte da trattare. "
        "Riportale con fonte `photo` senza aggiungere scarto: lo scarto di posa è già compreso nei prezzi.",
        "Non usare le medie italiane di default — hai dati reali dalla foto.",
    ]
    return "\n".join(lines)
