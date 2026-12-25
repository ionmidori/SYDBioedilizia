"""
The media a client sends with a chat message: how they are saved with it, and which
photos the quote reads while the turn runs (the message is saved after the stream).
"""
from __future__ import annotations

from typing import Any

from src.utils.download import session_media_path


def chat_attachments(body: Any) -> dict[str, list[str]] | None:
    """Partition user-turn media attachments (`body`: the ChatRequest) into Firestore-storable buckets."""
    media_urls: list[str] = getattr(body, "media_urls", None) or []
    video_file_uris: list[str] = getattr(body, "video_file_uris", None) or []
    if not media_urls and not video_file_uris:
        return None

    media_types: list[str] = getattr(body, "media_types", None) or []
    raw_metadata = getattr(body, "media_metadata", None)
    media_metadata: dict[str, dict[str, str]] = raw_metadata if isinstance(raw_metadata, dict) else {}

    image_urls: list[str] = []
    document_urls: list[str] = []
    for idx, url in enumerate(media_urls):
        hinted = media_types[idx] if idx < len(media_types) else None
        meta_entry = media_metadata.get(url)
        meta_mime = meta_entry.get("mimeType") if isinstance(meta_entry, dict) else None
        mime = hinted or meta_mime
        if mime == "application/pdf" or (
            mime is None and isinstance(url, str) and url.split("?", 1)[0].lower().endswith(".pdf")
        ):
            document_urls.append(url)
        else:
            image_urls.append(url)

    attachments: dict[str, list[str]] = {
        "images": image_urls,
        "videos": list(video_file_uris),
    }
    if document_urls:
        attachments["documents"] = document_urls
    return attachments


def turn_photos(body: Any, session_id: str) -> list[str]:
    """The photos and videos of the turn's message by Storage path. A file that is none of
    this session's still counts, without its query: a signature never reaches the state."""
    attachments = chat_attachments(body) or {}
    refs = [*attachments.get("images", []), *attachments.get("videos", [])]
    return [session_media_path(ref, session_id) or ref.split("?", 1)[0] for ref in refs]
