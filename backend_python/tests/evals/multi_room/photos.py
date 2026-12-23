"""Real photos for the evals whose agent must look at them.

An eval case names a photo with its label, as the orchestrator does in production
(`[Foto <id> · <stanza>]`); `AttachedPhotos` puts the image right after the label.
The images are the public examples of the website: no copy in the eval sets.
"""
import re
from pathlib import Path

from google.adk.agents.invocation_context import InvocationContext
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

LIVING_PHOTO = "f_eval_soggiorno"
BATHROOM_PHOTO = "f_eval_bagno"
BEDROOM_PHOTO = "f_eval_camera"

_EXAMPLES = Path(__file__).parents[4] / "web_client" / "public" / "editorial" / "examples"
EVAL_PHOTOS: dict[str, Path] = {
    LIVING_PHOTO: _EXAMPLES / "example-01.webp",
    BATHROOM_PHOTO: _EXAMPLES / "example-03.webp",
    BEDROOM_PHOTO: _EXAMPLES / "example-05.webp",
}
_LABEL = re.compile(r"\[Foto (\w+) · [^\]]+\]")


def with_photo(part: types.Part) -> list[types.Part]:
    label = _LABEL.fullmatch((part.text or "").strip())
    path = EVAL_PHOTOS.get(label[1]) if label else None
    if path is None:
        return [part]
    return [part, types.Part(inline_data=types.Blob(mime_type="image/webp", data=path.read_bytes()))]


class AttachedPhotos(BasePlugin):
    """Adds the image after each label part of a photo in `EVAL_PHOTOS`."""

    def __init__(self) -> None:
        super().__init__(name="eval_attached_photos")

    async def on_user_message_callback(
        self, *, invocation_context: InvocationContext, user_message: types.Content
    ) -> types.Content | None:
        parts = [new for part in user_message.parts or [] for new in with_photo(part)]
        if len(parts) == len(user_message.parts or []):
            return None
        return types.Content(role=user_message.role, parts=parts)
