"""What media the app accepts — one definition shared by the upload endpoints
(what may be stored) and the chat orchestrator (what may be sent to the model)."""

MAX_IMAGE_SIZE = 10 * 1024 * 1024   # 10MB
MAX_VIDEO_SIZE = 100 * 1024 * 1024  # 100MB
MAX_AUDIO_SIZE = 5 * 1024 * 1024    # 5MB (voice dictation, max 60s Opus/AAC)
# PDFs up to 15 MB (owner 20 Dec 2026). Model Armor scans at most 4 MB (decimal,
# the smaller reading of its limit) with at most 5 embedded images: a PDF beyond
# either is split by page and every part is scanned (SYD-SEC-08,
# src/services/model_armor/pdf_splitter.py).
MAX_DOCUMENT_SIZE = 15 * 1000 * 1000
MAX_SCANNED_DOCUMENT_SIZE = 4 * 1000 * 1000
MAX_SCANNED_IMAGES = 5

# Video MIME type (as detected from magic bytes and stored on the object) -> file extension
VIDEO_MIME_EXTENSIONS = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}
VIDEO_EXTENSION_MIMES = {ext: mime for mime, ext in VIDEO_MIME_EXTENSIONS.items()}
