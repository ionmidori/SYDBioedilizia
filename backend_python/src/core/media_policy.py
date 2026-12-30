"""What media the app accepts — one definition shared by the upload endpoints
(what may be stored) and the chat orchestrator (what may be sent to the model)."""

MAX_IMAGE_SIZE = 10 * 1024 * 1024   # 10MB
# Largest photo decoded in memory (width x height, read from its header). The web client reduces
# photos to about 2000 px, but sends the original when that fails: a phone's 48-50 megapixel
# photo (up to 8192x6144) must pass.
MAX_IMAGE_PIXELS = 51_000_000
MAX_VIDEO_SIZE = 100 * 1024 * 1024  # 100MB
# Seconds of one chat video the model watches (owner, 23 Dec 2026): its cost follows them, not
# the file size. Golden Sync: MAX_VIDEO_SECONDS in web_client/lib/chat/video-clip.ts.
MAX_VIDEO_SECONDS = 60
MIN_VIDEO_SECONDS = 1
# Frames per second the model samples from a chat video (default 1): a room walk-through
# does not change within two seconds, and video is billed per frame.
VIDEO_FPS = 0.5
MAX_AUDIO_SIZE = 5 * 1024 * 1024    # 5MB (voice dictation, max 60s Opus/AAC)
MIN_AUDIO_BYTES = 12                # Minimum bytes required to inspect container headers
# PDFs up to 15 MB (owner 20 Dec 2026). Model Armor scans at most 4 MB (decimal,
# the smaller reading of its limit) with at most 5 embedded images: a PDF beyond
# either is split by page and every part is scanned (SYD-SEC-08,
# src/services/model_armor/pdf_splitter.py).
MAX_DOCUMENT_SIZE = 15 * 1000 * 1000
MAX_SCANNED_DOCUMENT_SIZE = 4 * 1000 * 1000
MAX_SCANNED_IMAGES = 5
# Media of one chat turn. Images and PDFs are held in memory, so their number and
# their total size are bounded.
MAX_TURN_MEDIA = 10
MAX_TURN_MEDIA_BYTES = 50 * 1024 * 1024  # 50MB
# Images and PDFs the chat sessions of an instance keep after their turn, all together.
MAX_HELD_MEDIA_BYTES = 2 * MAX_TURN_MEDIA_BYTES

# Video MIME type (as detected from magic bytes and stored on the object) -> file extension
VIDEO_MIME_EXTENSIONS = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}
VIDEO_EXTENSION_MIMES = {ext: mime for mime, ext in VIDEO_MIME_EXTENSIONS.items()}

# Canonical image and document MIME -> file extension (never trust client filename extension)
IMAGE_MIME_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}
DOCUMENT_MIME_EXTENSIONS = {"application/pdf": "pdf"}

# Direct-to-GCS resumable upload (D1-B): files above this threshold (and all videos)
# bypass the Vercel/Cloud Run proxy body cap via a quarantined staging session.
# Golden Sync: SIGNED_UPLOAD_THRESHOLD_BYTES in web_client/lib/compression-utils.ts.
SIGNED_UPLOAD_THRESHOLD_BYTES = 4 * 1024 * 1024  # 4 MiB
SIGNED_UPLOAD_TTL_SECONDS = 900                  # 15 minutes

# Canonical audio MIME mapping for voice dictation (MediaRecorder Chrome/Firefox/iOS Safari -> Vertex AI)
CANONICAL_AUDIO_MIME: dict[str, str] = {
    "audio/webm": "audio/webm",
    "audio/ogg": "audio/ogg",
    "audio/mp4": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/x-m4a": "audio/mp4",
    "audio/aac": "audio/aac",
    "audio/wav": "audio/wav",
    "audio/x-wav": "audio/wav",
}
ALLOWED_AUDIO_MIMES: frozenset[str] = frozenset(CANONICAL_AUDIO_MIME.keys())
