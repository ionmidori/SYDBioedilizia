import asyncio
import logging
import re
from typing import Any

from src.api.gemini_imagen import generate_image_i2i, generate_image_t2i
from src.core.exceptions import ImageTooLargeError
from src.db.projects.constants import FILE_ROOM_FIELD
from src.repositories.conversation_repository import get_conversation_repository
from src.repositories.room_repository import get_room_repository
from src.storage.upload import upload_base64_image as _upload_base64_image_sync
from src.utils.data_sanitizer import sanitize_line
from src.utils.download import download_image_smart, session_media_path, storage_path_from_url
from src.utils.render_image import prepare_render_source
from src.vision.architect import generate_architectural_prompt

logger = logging.getLogger(__name__)

# Set (True) on an error result when the image model had already produced the
# image: the render was paid for, so its quota use is kept (SYD-SEC-07).
IMAGE_GENERATED_KEY = "image_generated"


_REDACTION_MARK = re.compile(r"\[REDACTED(?:_TAG)?\]")


def _render_text(text: str) -> str:
    """A text for the image prompt: cleaned, on one line, with a comma in place of
    each redaction mark (an image model could write it on a wall). Repeated until
    nothing changes: the words around a removed mark could make a new pattern."""
    while (cleaned := _REDACTION_MARK.sub(",", sanitize_line(text)).strip(" ,")) != text:
        text = cleaned
    return text


async def generate_render_wrapper(
    prompt: str,
    room_type: str,
    style: str,
    session_id: str,
    mode: str = "creation",
    source_image_url: str | None = None,
    keep_elements: list[str] | None = None,
    room_id: str | None = None,
) -> dict[str, Any]:
    """
    Generate a photorealistic interior design rendering.
    Supports both creation (T2I) and modification (I2I) modes.

    The render is filed in `room_id` (the room it shows); without one, in the
    room of its source photo.

    An error result after the image was generated (upload failed) carries
    `IMAGE_GENERATED_KEY`: True.
    """
    generated = False
    prompt, style, room_type = _render_text(prompt), _render_text(style), _render_text(room_type)
    keep_elements = [text for element in keep_elements or [] if (text := _render_text(element))]
    try:
        negative_prompt = "low quality, blurry, distorted, cartoon"

        # MODE: MODIFICATION (I2I)
        if mode == "modification" and source_image_url:
            # Download source image (Smart Download)
            source_bytes, source_mime_type = await download_image_smart(
                source_image_url, owner_session_id=session_id
            )

            # VALIDATION: Check if we got an actual image (not error XML/HTML)
            if not source_mime_type.startswith("image/"):
                logger.error(f"[Render] ❌ Downloaded content is NOT an image! MIME: {source_mime_type}")
                logger.error(f"[Render] ❌ First 200 bytes: {source_bytes[:200]}")
                # Return an error dict (not a bare str): the ADK tool wrapper reads
                # result.get(...) / result["imageUrl"], so a str would crash it.
                return {
                    "status": "error",
                    "message": f"Errore: L'immagine non è accessibile. Il server ha restituito: {source_mime_type}",
                }

            logger.info(f"[Render] ✅ Image downloaded: {len(source_bytes)} bytes, MIME: {source_mime_type}")

            # Upright, at most 1536 px, with the photo's own aspect ratio (audit F-04).
            source = await asyncio.to_thread(prepare_render_source, source_bytes, source_mime_type)

            # 🎨 USE ARCHITECT FOR ENHANCED PROMPT GENERATION (directly inspects source_bytes)
            try:
                arch_output = await generate_architectural_prompt(
                    image_bytes=source.data,
                    target_style=style,
                    keep_elements=keep_elements or [],
                    mime_type=source.mime_type,
                    user_instructions=prompt
                )

                # Combine structured fields into final prompt
                full_prompt = f"{arch_output.structural_skeleton} {arch_output.material_plan} {arch_output.furnishing_strategy} {arch_output.technical_notes}"

                # ✍️ DEBUG LOG: Log full prompt for verification
                logger.info(f"[Render] 📝 FULL PROMPT (I2I):\n{'-'*40}\n{full_prompt}\n{'-'*40}")

            except Exception as arch_error:  # noqa: BLE001
                # Fallback to simple prompt if Architect fails
                logger.warning(f"[Render] Architect failed, using fallback: {arch_error}")
                full_prompt = f"Transform this {room_type} to {style} style. {prompt}"

            # Generate I2I
            result = await generate_image_i2i(
                source_image_bytes=source.data,
                prompt=full_prompt,
                keep_elements=keep_elements or [],
                negative_prompt=negative_prompt,
                mime_type=source.mime_type,
                aspect_ratio=source.aspect_ratio,
            )

        # MODE: CREATION (T2I)
        else:
            # Enhanced T2I prompt matching legacy quality
            full_prompt = (
                f"Photorealistic interior design rendering of a {room_type}, {style} style. "
                f"{prompt}. "
                "Professional architectural visualization quality with natural lighting, "
                "realistic materials and textures, proper perspective, modern high-end interior design, "
                "clean composition, 4K quality."
            )

            result = await generate_image_t2i(
                prompt=full_prompt,
                negative_prompt=negative_prompt
            )

        if not result["success"]:
            return {"status": "error", "message": "Failed to generate image. Please try again."}
        generated = True

        # Upload to Firebase Storage (sync SDK — offload to thread to avoid blocking event loop)
        image_url = await asyncio.to_thread(
            _upload_base64_image_sync,
            base64_data=f"data:{result['mime_type']};base64,{result['image_base64']}",
            session_id=session_id,
            prefix="renders",
        )

        mode_label = "transformed" if mode == "modification" else "generated"

        # 🚀 AUTOMATIC SLIDER UPDATE
        # 🚀 REGISTER FILE & SYNC COVER
        # Instead of manually updating, we save the file metadata.
        # The repository's save_file_metadata triggers sync_project_cover.
        try:
            # The render points at the photo's `files` document (a stable id, not
            # its expiring signed URL) and belongs to the room rendered (else the photo's).
            source_file = None
            source_path = session_media_path(source_image_url, session_id) if mode == "modification" else None
            if source_path:
                source_file = await get_room_repository().find_file_by_storage_path(session_id, source_path)
            file_meta = {
                "url": image_url,
                "type": "render",
                "name": f"Render {mode_label}",
                # Gemini already returns a full MIME type ("image/png").
                "mimeType": result.get("mime_type") or "image/png",
                "uploadedBy": "assistant",
                "metadata": {
                    "source_file_id": source_file["id"] if source_file else None,
                    # Photo with no `files` document (older uploads): keep the
                    # legacy link, read by the cover sync and the admin dossier.
                    "source_image_id": source_image_url if mode == "modification" and not source_file else None,
                    "prompt": prompt,
                    "style": style,
                    # The signed URL above expires in 7 days; the path lets the
                    # gallery and the admin dossier mint fresh URLs forever.
                    "storage_path": storage_path_from_url(image_url),
                }
            }

            await get_conversation_repository().save_file_metadata(
                session_id, file_meta, room_id=room_id or (source_file or {}).get(FILE_ROOM_FIELD)
            )
            logger.info("[Render] 📂 Registered render file")

        except Exception as file_error:  # noqa: BLE001
             logger.warning(f"[Render] Failed to register file metadata: {file_error}")

        # Return structured object for Frontend (ToolStatus.tsx)
        return {
            "imageUrl": image_url,
            "description": f"Rendering {mode_label} successfully!",
            "status": "success",
            "mode": mode_label,
            "sourceImageId": source_image_url, # Using URL as ID mapping for now
        }

    except ImageTooLargeError as e:
        logger.warning("[Render] Source photo over the size limit: render stopped")
        return {"status": "error", "error": e.message}

    except Exception as e:
        logger.error(f"[Render] ❌ generate_render_wrapper EXCEPTION: {e}", exc_info=True)
        # The exception text reaches the user through the tool result: keep it in the logs only.
        return {
            "error": "Non sono riuscito a generare il render. Riprova tra poco.",
            "status": "error",
            IMAGE_GENERATED_KEY: generated,
        }

generate_render = generate_render_wrapper
