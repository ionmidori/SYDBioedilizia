"""Fedeltà del render 3D (audit F-04, F-12): elementi da conservare, proporzioni
della foto, metadati salvati, timeout del render da testo."""

import asyncio
import io
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image
from src.api import gemini_imagen
from src.tools.generate_render import generate_render_wrapper
from src.vision.architect import ArchitectOutput

SESSION = "s1"
PHOTO_URL = "https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/uploads/s1/a.jpg"
KEEP = ["travi in legno", "pavimento in cotto"]


def _jpeg(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (200, 180, 150)).save(buf, format="JPEG")
    return buf.getvalue()


@dataclass
class _WrapperMocks:
    architect: AsyncMock
    i2i: AsyncMock
    t2i: AsyncMock
    save_file_metadata: AsyncMock


@contextmanager
def _wrapper_mocks(photo: bytes, mime_type: str | None = "image/png") -> Iterator[_WrapperMocks]:
    arch = ArchitectOutput(
        structural_skeleton="Pareti",
        material_plan="Legno",
        furnishing_strategy="Divano",
        technical_notes="24mm",
    )
    image = {"success": True, "image_base64": "AAAA", "mime_type": mime_type}
    mocks = _WrapperMocks(
        architect=AsyncMock(return_value=arch),
        i2i=AsyncMock(return_value=image),
        t2i=AsyncMock(return_value=image),
        save_file_metadata=AsyncMock(return_value=None),
    )
    with (
        patch("src.tools.generate_render.download_image_smart", AsyncMock(return_value=(photo, "image/jpeg"))),
        patch("src.tools.generate_render.generate_architectural_prompt", mocks.architect),
        patch("src.tools.generate_render.generate_image_i2i", mocks.i2i),
        patch("src.tools.generate_render.generate_image_t2i", mocks.t2i),
        patch("src.tools.generate_render._upload_base64_image_sync", return_value="https://storage.googleapis.com/b/renders/x.png"),
        patch("src.tools.generate_render.get_room_repository") as room_repo,
        patch("src.tools.generate_render.get_conversation_repository") as conv_repo,
    ):
        room_repo.return_value.find_file_by_storage_path = AsyncMock(return_value=None)
        conv_repo.return_value.save_file_metadata = mocks.save_file_metadata
        yield mocks


async def _modify(**kwargs) -> dict:
    return await generate_render_wrapper(
        prompt="stile contemporaneo",
        room_type="living room",
        style="contemporary",
        mode="modification",
        source_image_url=PHOTO_URL,
        session_id=SESSION,
        **kwargs,
    )


async def test_keep_elements_reach_architect_and_i2i() -> None:
    with _wrapper_mocks(_jpeg(800, 600)) as mocks:
        out = await _modify(keep_elements=KEEP)

    assert out["status"] == "success"
    assert mocks.architect.await_args.kwargs["keep_elements"] == KEEP
    assert mocks.i2i.await_args.kwargs["keep_elements"] == KEEP


async def test_landscape_photo_renders_4_3() -> None:
    photo = _jpeg(1600, 1200)
    with _wrapper_mocks(photo) as mocks:
        await _modify()

    i2i_kwargs = mocks.i2i.await_args.kwargs
    assert i2i_kwargs["aspect_ratio"] == "4:3"
    # La foto da 1600 px è ridotta: Architect e I2I ricevono gli stessi byte preparati.
    sent = i2i_kwargs["source_image_bytes"]
    assert sent != photo
    with Image.open(io.BytesIO(sent)) as img:
        assert max(img.size) == 1536
    assert mocks.architect.await_args.kwargs["image_bytes"] == sent
    assert mocks.architect.await_args.kwargs["mime_type"] == i2i_kwargs["mime_type"] == "image/jpeg"


@pytest.mark.parametrize("returned_mime", ["image/png", None])
async def test_saved_mime_type_is_image_png(returned_mime: str | None) -> None:
    with _wrapper_mocks(_jpeg(800, 600), mime_type=returned_mime) as mocks:
        await _modify()

    file_meta = mocks.save_file_metadata.await_args.args[1]
    assert file_meta["mimeType"] == "image/png"


async def test_t2i_times_out() -> None:
    async def _never_answers(**_kwargs: object) -> None:
        await asyncio.sleep(10)

    client = MagicMock()
    client.aio.models.generate_content = _never_answers
    with (
        patch.object(gemini_imagen, "_get_client", return_value=client),
        patch.object(gemini_imagen, "get_model_id", return_value="image-model"),
        patch.object(gemini_imagen, "T2I_TIMEOUT_SECONDS", 0.01),
        pytest.raises(Exception, match="La generazione dell'immagine ha impiegato troppo tempo. Riprova."),
    ):
        await gemini_imagen.generate_image_t2i(prompt="cucina moderna")
