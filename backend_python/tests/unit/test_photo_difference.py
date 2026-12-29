"""The comparison of two photos of a room: small photos, on a light model."""

import io
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.genai import types
from PIL import Image
from src.core.models import ModelRole, get_model_id
from src.vision import photo_difference


def _jpeg(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height)).save(out, format="JPEG")
    return out.getvalue()


async def test_the_comparison_sends_small_photos(monkeypatch: pytest.MonkeyPatch) -> None:
    generate = AsyncMock(return_value=types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text="una nicchia")]))]
    ))
    client = MagicMock()
    client.aio.models.generate_content = generate
    monkeypatch.setattr(photo_difference, "get_genai_client", lambda: client)

    note = await photo_difference.photo_difference(_jpeg(3000, 2000), "image/jpeg", _jpeg(2000, 3000), "image/jpeg")

    assert note == "una nicchia"
    sent = generate.await_args.kwargs
    sizes = []
    for part in sent["contents"].parts[1:]:
        with Image.open(io.BytesIO(part.inline_data.data)) as image:
            sizes.append(image.size)
    assert sizes == [(768, 512), (512, 768)]
    assert sent["config"].media_resolution == types.MediaResolution.MEDIA_RESOLUTION_MEDIUM
    assert sent["model"] == get_model_id(ModelRole.PHOTO_DIFF)
