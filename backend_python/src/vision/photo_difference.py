"""What another photo of a room adds to its reference photo (one call per photo).

Used when the client picks a room (`services/room_photo_vision.py`): the
reference photo is measured, every other photo is compared with it, so the
measures come from one photo and the other photos only add what it misses.
"""
import asyncio
import time

from google.genai import types
from src.core.chat_timing import is_max_tokens, record_genai_usage
from src.core.models import (
    ModelRole,
    build_thinking_config,
    get_genai_client,
    get_max_output_tokens,
    get_model_id,
)
from src.prompts.components.photo_difference import NOTHING_NEW, PHOTO_DIFFERENCE_PROMPT
from src.utils.vision_image import prepare_vision_image

# One note per photo, short enough for the room's estimate (`PhotoEstimate.notes`).
_NOTE_MAX_CHARS = 300
# Enough to tell what is in a photo: no size is read from these.
_PHOTO_MAX_SIDE = 768


async def photo_difference(reference: bytes, reference_mime: str, other: bytes, other_mime: str) -> str:
    """What `other` shows of the room that `reference` does not ("" when nothing).
    Model errors are raised (google.genai errors, httpx errors), and
    ImageTooLargeError for a photo over the pixel limit."""
    (reference, reference_mime), (other, other_mime) = await asyncio.gather(
        prepare_vision_image(reference, reference_mime, max_side=_PHOTO_MAX_SIDE),
        prepare_vision_image(other, other_mime, max_side=_PHOTO_MAX_SIDE),
    )
    # The process-wide client (`get_genai_client` is cached): never closed here.
    model = get_model_id(ModelRole.VISION)
    started = time.perf_counter()
    response = await get_genai_client().aio.models.generate_content(
        model=model,
        contents=types.Content(role="user", parts=[
            types.Part(text=PHOTO_DIFFERENCE_PROMPT),
            types.Part(inline_data=types.Blob(mime_type=reference_mime, data=reference)),
            types.Part(inline_data=types.Blob(mime_type=other_mime, data=other)),
        ]),
        config=types.GenerateContentConfig(
            temperature=0.1,
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_MEDIUM,
            max_output_tokens=get_max_output_tokens(ModelRole.VISION),
            thinking_config=build_thinking_config(ModelRole.VISION),
        ),
    )
    record_genai_usage("photo_difference", model, (time.perf_counter() - started) * 1000, response)
    if is_max_tokens(response):
        return ""
    text = " ".join((response.text or "").split())
    if not text or text.strip(" .").upper() == NOTHING_NEW:
        return ""
    return text[:_NOTE_MAX_CHARS]
