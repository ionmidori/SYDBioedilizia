import asyncio
import base64
import logging
import time
from typing import Any, cast

from google import genai
from google.api_core import exceptions as google_exceptions
from google.genai import errors as genai_errors
from google.genai import types
from src.core.chat_timing import record_genai_usage
from src.core.config import settings
from src.core.models import ModelRole, get_genai_client, get_max_output_tokens, get_model_id

logger = logging.getLogger(__name__)

# A render from text must not hang the chat turn (audit F-04); I2I has its own 90 s.
T2I_TIMEOUT_SECONDS = 60.0
RENDER_IMAGE_SIZE = "1K"
RENDER_JPEG_QUALITY = 88

def _get_client() -> genai.Client:
    """Shared GenAI client (backend chosen by settings, see src/core/models.py)."""
    try:
        return get_genai_client()
    except ValueError as e:
        raise Exception(f"Configuration Error: {e}") from e


def _image_config(aspect_ratio: str, *, jpeg: bool) -> types.ImageConfig:
    if not jpeg:
        return types.ImageConfig(aspect_ratio=aspect_ratio, image_size=RENDER_IMAGE_SIZE)
    return types.ImageConfig(
        aspect_ratio=aspect_ratio,
        image_size=RENDER_IMAGE_SIZE,
        output_mime_type="image/jpeg",
        output_compression_quality=RENDER_JPEG_QUALITY,
    )


async def _generate_image(
    client: genai.Client, *, model: str, contents: types.ContentListUnion | str, aspect_ratio: str
) -> types.GenerateContentResponse:
    """One render call, asked as JPEG where the SDK allows it (Vertex only: it
    raises in API-key mode). A model that refuses the format is asked once more
    without it; the caller's timeout covers both."""

    async def ask(*, jpeg: bool) -> types.GenerateContentResponse:
        return await client.aio.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                response_modalities=["IMAGE", "TEXT"],
                temperature=0.4,
                max_output_tokens=get_max_output_tokens(ModelRole.IMAGE),
                image_config=_image_config(aspect_ratio, jpeg=jpeg),
            ),
        )

    if not settings.GOOGLE_GENAI_USE_VERTEXAI:
        return await ask(jpeg=False)
    try:
        return await ask(jpeg=True)
    except genai_errors.ClientError as e:
        if e.code != 400:
            raise
        logger.warning(f"[Gemini] render refused (400: {e.message}), asking again without an output format")
        return await ask(jpeg=False)


async def generate_image_t2i(
    prompt: str,
    negative_prompt: str | None = None,
    model: str | None = None,
    aspect_ratio: str = "9:16",
) -> dict[str, Any]:
    """
    Generate an interior design image from text using Gemini 2.0 Flash.

    Args:
        prompt: Detailed description of the desired interior design
        negative_prompt: Optional constraints (what to avoid)

    Returns:
        Dictionary with base64 encoded image and metadata

    Raises:
        Exception: If API call fails or no API key configured
    """
    model = model or get_model_id(ModelRole.IMAGE)
    client = _get_client()

    try:
        # Build full prompt
        safety_instruction = (
            "Generate a photorealistic interior design image. "
            "Focus on architectural accuracy, lighting quality, and material realism."
        )

        full_prompt = f"{safety_instruction}\n\n{prompt}"
        if negative_prompt:
            full_prompt += f"\n\n[AVOID]: {negative_prompt}"

        logger.info(f"Generating T2I image with prompt length: {len(full_prompt)} chars")

        # Generate content with new SDK (Async)
        started = time.perf_counter()
        try:
            response = await asyncio.wait_for(
                _generate_image(client, model=model, contents=full_prompt, aspect_ratio=aspect_ratio),
                timeout=T2I_TIMEOUT_SECONDS,
            )
        except TimeoutError as e:
            logger.error(f"[Gemini] ❌ T2I Request timed out after {T2I_TIMEOUT_SECONDS}s")
            raise Exception("La generazione dell'immagine ha impiegato troppo tempo. Riprova.") from e

        record_genai_usage("render_t2i", model, (time.perf_counter() - started) * 1000, response)

        # Extract image from response
        content = response.candidates[0].content if response.candidates else None
        parts = content.parts if content else None
        if not parts:
            raise Exception("No content returned from Gemini API")

        image_data: bytes | None = None
        image_mime: str | None = None
        for part in parts:
            inline = part.inline_data
            if inline and inline.mime_type and inline.mime_type.startswith('image/'):
                image_data = inline.data
                image_mime = inline.mime_type
                break

        if image_data is None:
            raise Exception("No image found in API response")

        # Get base64 image data
        image_base64 = base64.b64encode(image_data).decode('utf-8')

        image_size_kb = len(image_base64) * 0.75 / 1024
        logger.info(f"T2I generation complete! Image size: ~{image_size_kb:.2f} KB")

        return {
            "success": True,
            "image_base64": image_base64,
            "mime_type": image_mime,
            "metadata": {
                "model": model,
                "mode": "text-to-image"
            }
        }

    except google_exceptions.InvalidArgument as e:
        logger.error(f"[Gemini] ❌ Invalid Argument (400): {e}")
        raise Exception("Errore nell'immagine o nel prompt. Riprova con parametri diversi.") from e
    except google_exceptions.ResourceExhausted as e:
        logger.error(f"[Gemini] ❌ Quota Exceeded (429): {e}")
        raise Exception("Il sistema è molto carico. Riprova tra qualcche minuto.") from e
    except Exception as e:
        logger.error(f"[Gemini] ❌ T2I generation failed: {str(e)}", exc_info=True)
        raise Exception(f"Errore di sistema nella generazione immagine: {str(e)}") from e


async def generate_image_i2i(
    source_image_bytes: bytes,
    prompt: str,
    keep_elements: list[str] | None = None,
    negative_prompt: str | None = None,
    mime_type: str = "image/jpeg",
    model: str | None = None,
    aspect_ratio: str = "9:16",
) -> dict[str, Any]:
    """
    Generate an interior design image from an existing image using Gemini (I2I mode).

    Args:
        source_image_bytes: Original room image as bytes
        prompt: Description of the desired renovation/transformation
        keep_elements: Optional list of elements to preserve
        negative_prompt: Optional constraints (what to avoid)
        mime_type: MIME type of the source image (default: image/jpeg)

    Returns:
        Dictionary with base64 encoded image and metadata

    Raises:
        Exception: If API call fails or no API key configured
    """
    model = model or get_model_id(ModelRole.IMAGE)
    client = _get_client()

    try:
        # Build I2I prompt with geometry preservation instructions
        preservation_note = ""
        if keep_elements:
            preservation_note = f"\n\nIMPORTANT: Preserve these elements: {', '.join(keep_elements)}"

        geometric_instruction = (
            "[INSTRUCTION: Use the attached image as the strict geometric base. "
            "Maintain all structural lines, room layout, and spatial relationships exactly. "
            "Transform ONLY the surfaces, materials, colors, lighting, and furnishings "
            "according to the description below.]"
        )

        full_prompt = f"{geometric_instruction}\n\n{prompt}{preservation_note}"
        if negative_prompt:
            full_prompt += f"\n\n[AVOID]: {negative_prompt}"

        logger.info(f"Generating I2I image with prompt length: {len(full_prompt)} chars")

        # Build multimodal content - Aligned with working triage.py
        contents = [
            types.Content(role="user",
                parts=[
                    types.Part(text=full_prompt),
                    types.Part(inline_data=types.Blob(mime_type=mime_type, data=source_image_bytes))
                ]
            )
        ]

        logger.info(f"[Gemini] ⏳ Sending I2I request line... model={model}")

        # Call API Async with explicit configuration and timeout
        started = time.perf_counter()
        try:
            response = await asyncio.wait_for(
                _generate_image(
                    client,
                    model=model,
                    # genai's contents union is invariant in the stub; our
                    # list[Content] is valid at runtime.
                    contents=cast("types.ContentListUnion", contents),
                    aspect_ratio=aspect_ratio,
                ),
                timeout=90.0  # Generative tasks can be slow, 90s is safe
            )
        except TimeoutError as e:
            logger.error("[Gemini] ❌ I2I Request timed out after 90s")
            raise Exception("La generazione dell'immagine ha impiegato troppo tempo. Riprova.") from e

        logger.info("[Gemini] ✅ API Response received!")
        record_genai_usage("render_i2i", model, (time.perf_counter() - started) * 1000, response)

        if not response.candidates:
             raise Exception("No candidates returned from API")

        content = response.candidates[0].content
        parts = content.parts if content else None
        if not parts:
             raise Exception("Candidate has no parts")

        image_base64 = None
        returned_mime_type = mime_type

        for part in parts:
            if part.text:
                logger.info(f"[Gemini] Received text part: {part.text[:100]}...")

            inline = part.inline_data
            if inline and inline.data and inline.mime_type and inline.mime_type.startswith('image/'):
                 logger.info(f"[Gemini] Found IMAGE part ({inline.mime_type})")
                 # SDK returns bytes in part.inline_data.data
                 image_base64 = base64.b64encode(inline.data).decode('utf-8')
                 returned_mime_type = inline.mime_type
                 break

        if not image_base64:
            raise Exception("No image found in API response parts")

        image_size_kb = len(image_base64) * 0.75 / 1024
        logger.info(f"I2I generation complete! Image size: ~{image_size_kb:.2f} KB")

        return {
            "success": True,
            "image_base64": image_base64,
            "mime_type": returned_mime_type,
            "metadata": {
                "model": model,
                "mode": "image-to-image"
            }
        }

    except google_exceptions.InvalidArgument as e:
        logger.error(f"[Gemini] ❌ Invalid Argument (400): {e}")
        raise Exception("L'immagine caricata non è valida o il prompt è incorretto.") from e
    except google_exceptions.ResourceExhausted as e:
        logger.error(f"[Gemini] ❌ Quota Exceeded (429): {e}")
        raise Exception("Server sovraccarico. Riprova tra poco.") from e
    except Exception as e:
        logger.error(f"[Gemini] ❌ I2I generation failed: {str(e)}", exc_info=True)
        raise Exception(f"Errore imprevisto durante la generazione: {str(e)}") from e
