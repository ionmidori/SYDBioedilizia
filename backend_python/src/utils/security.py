"""
Security utilities for file validation and sanitization.

This module provides security-critical functions for validating uploaded files
beyond simple MIME type checks, including Magic Bytes validation.
"""

import logging

from fastapi import HTTPException, UploadFile
from src.core.exceptions import AudioEmptyError, AudioValidationError
from src.core.media_policy import ALLOWED_AUDIO_MIMES, CANONICAL_AUDIO_MIME, MIN_AUDIO_BYTES

logger = logging.getLogger(__name__)

# Allowed ISO BMFF `ftyp` major brands for MP4 video containers.
# Explicitly excludes non-video ISO BMFF brands such as HEIC/HEIF (`heic`, `mif1`, `msf1`)
# and audio-only M4A/M4B (`M4A `, `M4B `).
_ALLOWED_MP4_MAJOR_BRANDS: frozenset[bytes] = frozenset({
    b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6",
    b"mp41", b"mp42", b"avc1",
    b"M4V ", b"M4VH", b"M4VP",
    b"dash", b"msdh", b"msix",
    b"3gp4", b"3gp5", b"3gp6", b"3g2a", b"f4v ",
})
_QUICKTIME_MAJOR_BRAND = b"qt  "
_EBML_MAGIC = bytes.fromhex("1A 45 DF A3")
_MIN_FTYP_BOX_SIZE = 16
_MAX_FTYP_BOX_SIZE = 256

# Magic Bytes signatures for allowed image formats
IMAGE_SIGNATURES = {
    "image/jpeg": [
        # Every JPEG starts with SOI (FF D8) followed by a marker (FF ..): JFIF E0, EXIF E1,
        # ICC/MPF E2, Photoshop/IPTC ED, Adobe EE, raw DB, SPIFF E8, ... Listing markers one by one
        # rejected valid phone/editor exports; the decoder still has to accept the whole file.
        bytes.fromhex("FF D8 FF"),
    ],
    "image/png": [
        bytes.fromhex("89 50 4E 47 0D 0A 1A 0A"),  # PNG
    ],
    "image/gif": [
        bytes.fromhex("47 49 46 38 37 61"),  # GIF87a
        bytes.fromhex("47 49 46 38 39 61"),  # GIF89a
    ],
    "image/webp": [
        # WebP starts with RIFF....WEBP (bytes 0-3: RIFF, bytes 8-11: WEBP)
        # We check first 4 bytes for RIFF
        bytes.fromhex("52 49 46 46"),  # RIFF (WebP container)
    ],
}

# PDF document magic bytes (ISO 32000-1 header)
DOCUMENT_SIGNATURES: dict[str, list[bytes]] = {
    "application/pdf": [b"%PDF-"],
}

_ISO_BMFF_VIDEO_MIMES: frozenset[str] = frozenset({"video/mp4", "video/quicktime"})


def normalize_mime_type(raw: str | None) -> str:
    """Strip MIME parameters (e.g. ``';codecs=opus'``) and normalize to lowercase."""
    if not raw:
        return ""
    return raw.split(";", 1)[0].strip().lower()


def detect_video_type(header: bytes) -> str | None:
    """Detect canonical video MIME type from the first bytes (>= 12 for MP4/MOV), else None.

    Supports WebM (EBML) and ISO BMFF video containers (``ftyp`` box with a
    valid video major brand), while rejecting non-video ISO BMFF formats
    (HEIC/HEIF images, M4A/M4B audio).
    """
    if len(header) < 4:
        return None
    if header.startswith(_EBML_MAGIC):
        return "video/webm"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        box_size = int.from_bytes(header[:4], "big")
        if _MIN_FTYP_BOX_SIZE <= box_size <= _MAX_FTYP_BOX_SIZE:
            major_brand = header[8:12]
            if major_brand == _QUICKTIME_MAJOR_BRAND:
                return "video/quicktime"
            if major_brand in _ALLOWED_MP4_MAJOR_BRANDS:
                return "video/mp4"
    return None


def validate_video_header_bytes(header: bytes, declared_content_type: str | None) -> str:
    """Validate video container magic bytes and declared Content-Type from raw header bytes."""
    if len(header) < 8:
        raise HTTPException(
            status_code=400,
            detail="File too small or corrupted. Minimum 8 bytes required.",
        )

    detected_type = detect_video_type(header)
    declared_type = normalize_mime_type(declared_content_type)

    if not detected_type:
        logger.warning(
            "Security Alert: Rejected video with unknown signature",
            extra={"declared_mime": declared_type or "missing", "header_hex": header[:16].hex()},
        )
        raise HTTPException(
            status_code=400,
            detail="Security validation failed. File signature not recognized as a valid video format.",
        )

    if not declared_type:
        raise HTTPException(
            status_code=400,
            detail="Missing Content-Type header for video upload",
        )

    declared_canonical = "video/mp4" if declared_type == "video/x-m4v" else declared_type
    iso_bmff_pair = declared_canonical in _ISO_BMFF_VIDEO_MIMES and detected_type in _ISO_BMFF_VIDEO_MIMES
    if declared_canonical != detected_type and not iso_bmff_pair:
        raise HTTPException(
            status_code=400,
            detail=f"Security Alert: File claims to be {declared_type} but detected as {detected_type}",
        )

    logger.info("Video Magic Bytes validation passed", extra={"detected_mime": detected_type})
    return detected_type


async def validate_video_magic_bytes(file: UploadFile, max_header_size: int = 2048) -> str:
    """
    Validate video file using Magic Bytes inspection.

    This is a critical security function that prevents attackers from uploading
    malicious files disguised as videos by renaming them (e.g., exploit.exe -> video.mp4).

    Args:
        file: The uploaded file object
        max_header_size: Number of bytes to read for signature detection

    Returns:
        Detected MIME type

    Raises:
        HTTPException(400): If file signature doesn't match declared type
    """
    try:
        header = await file.read(max_header_size)
        await file.seek(0)
        return validate_video_header_bytes(header, file.content_type)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error during magic bytes validation: {type(e).__name__}")
        raise HTTPException(
            status_code=500,
            detail="File validation failed. Please try again.",
        ) from e


def detect_image_type(header: bytes) -> str | None:
    """MIME type of an allowed image format from its first bytes (>= 12 for WebP), else None.

    The same allowlist as the upload routes, usable on bytes already in memory
    (e.g. scripts/add_portfolio_project.py).
    """
    for mime_type, signatures in IMAGE_SIGNATURES.items():
        for signature in signatures:
            if header.startswith(signature):
                # Extra check for WebP: bytes 8-11 must be "WEBP"
                if mime_type != "image/webp" or header[8:12] == b"WEBP":
                    return mime_type
                break
    return None


def validate_image_header_bytes(header: bytes, declared_content_type: str | None) -> str:
    """Validate image magic bytes and declared Content-Type from raw header bytes."""
    if len(header) < 4:
        raise HTTPException(
            status_code=400,
            detail="File too small or corrupted. Minimum 4 bytes required.",
        )

    detected_type = detect_image_type(header)
    declared_type = normalize_mime_type(declared_content_type)

    if not detected_type:
        logger.warning(
            "Security Alert: Rejected file with unknown image signature",
            extra={"declared_mime": declared_type or "missing", "header_hex": header[:16].hex()},
        )
        raise HTTPException(
            status_code=400,
            detail="Security validation failed. File signature not recognized as a valid image format.",
        )

    if not declared_type:
        raise HTTPException(
            status_code=400,
            detail="Missing Content-Type header for image upload",
        )

    is_jpeg_alias = declared_type == "image/jpg" and detected_type == "image/jpeg"
    if declared_type != detected_type and not is_jpeg_alias:
        logger.warning(
            "MIME Type Mismatch on image upload",
            extra={"declared_mime": declared_type, "detected_mime": detected_type},
        )
        raise HTTPException(
            status_code=400,
            detail=f"Security Alert: File claims to be {declared_type} but detected as {detected_type}",
        )

    logger.info("Image Magic Bytes validation passed", extra={"detected_mime": detected_type})
    return detected_type


async def validate_image_magic_bytes(file: UploadFile, max_header_size: int = 16) -> str:
    """
    Validate image file using Magic Bytes inspection.

    Prevents attackers from uploading malicious files disguised as images
    by renaming them (e.g., exploit.exe -> image.jpg).
    """
    try:
        header = await file.read(max_header_size)
        await file.seek(0)
        return validate_image_header_bytes(header, file.content_type)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error during image magic bytes validation: {type(e).__name__}")
        raise HTTPException(
            status_code=500,
            detail="Image validation failed. Please try again.",
        ) from e


def validate_document_header_bytes(header: bytes, declared_content_type: str | None) -> str:
    """Validate PDF magic bytes and declared Content-Type from raw header bytes."""
    if len(header) < 5:
        raise HTTPException(
            status_code=400,
            detail="File too small or corrupted. Minimum 5 bytes required.",
        )

    detected_type = next(
        (
            mime
            for mime, signatures in DOCUMENT_SIGNATURES.items()
            if any(header.startswith(sig) for sig in signatures)
        ),
        None,
    )
    declared_type = normalize_mime_type(declared_content_type)

    if not detected_type:
        logger.warning(
            "Security Alert: Rejected document with unknown signature",
            extra={"declared_mime": declared_type or "missing", "header_hex": header[:16].hex()},
        )
        raise HTTPException(
            status_code=400,
            detail="Security validation failed. File signature not recognized as a valid PDF document.",
        )

    if not declared_type:
        raise HTTPException(
            status_code=400,
            detail="Missing Content-Type header for document upload",
        )

    if declared_type != detected_type:
        logger.warning(
            "MIME Type Mismatch on document upload",
            extra={"declared_mime": declared_type, "detected_mime": detected_type},
        )
        raise HTTPException(
            status_code=400,
            detail=f"Security Alert: File claims to be {declared_type} but detected as {detected_type}",
        )

    logger.info("Document Magic Bytes validation passed", extra={"detected_mime": detected_type})
    return detected_type


async def validate_document_magic_bytes(file: UploadFile, max_header_size: int = 16) -> str:
    """Validate document upload using Magic Bytes inspection (PDF only)."""
    try:
        header = await file.read(max_header_size)
        await file.seek(0)
        return validate_document_header_bytes(header, file.content_type)
    except HTTPException:
        raise
    except (OSError, ValueError) as e:
        logger.error(f"Error during document magic bytes validation: {type(e).__name__}: {e}")
        raise HTTPException(
            status_code=500,
            detail="Document validation failed. Please try again.",
        ) from e


def detect_audio_type(header: bytes) -> str | None:
    """Detect canonical audio MIME type from the first bytes of a container, else None.

    Supports WebM/Matroska (EBML), OGG (Opus/Vorbis), WAV (RIFF..WAVE, excluding
    WebP/AVI), MP4/M4A (ISO BMFF ``ftyp`` box), and AAC ADTS frames.
    """
    if len(header) < MIN_AUDIO_BYTES:
        return None

    # WebM / Matroska (EBML header)
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"

    # OGG container (Opus / Vorbis)
    if header.startswith(b"OggS"):
        return "audio/ogg"

    # WAV (RIFF....WAVE — explicitly excludes RIFF....WEBP and RIFF....AVI )
    if header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return "audio/wav"

    # MP4 / M4A (ISO BMFF `ftyp` box at bytes 4..8, box size >= 16 bytes)
    if header[4:8] == b"ftyp" and int.from_bytes(header[:4], "big") >= 16:
        return "audio/mp4"

    # AAC ADTS frame sync (12-bit 0xFFF, 2-bit layer == 00 -> excludes JPEG 0xFFD8 & MP3 0xFFFB)
    # and valid sampling frequency index (bits 5..2 of byte 2 != reserved 0b1111).
    if header[0] == 0xFF and (header[1] & 0xF6) == 0xF0 and (header[2] & 0x3C) != 0x3C:
        return "audio/aac"

    return None


async def validate_audio_magic_bytes(file: UploadFile, max_header_size: int = 32) -> str:
    """Validate an uploaded audio file via Content-Type allowlist + Magic Bytes inspection.

    Strips MIME codec parameters (e.g. ``audio/webm;codecs=opus`` -> ``audio/webm``)
    and normalizes aliases (e.g. ``audio/x-m4a`` -> ``audio/mp4``). Always resets
    the upload stream position to ``0`` after reading the header.

    Returns:
        Canonical validated MIME type suitable for Vertex AI.

    Raises:
        AudioEmptyError: If payload is shorter than ``MIN_AUDIO_BYTES``.
        AudioValidationError: If Content-Type is missing/disallowed, signature is
            unrecognized, or declared and detected container types do not match.
    """
    header = await file.read(max_header_size)
    await file.seek(0)

    if len(header) < MIN_AUDIO_BYTES:
        raise AudioEmptyError()

    declared_raw = normalize_mime_type(file.content_type)
    if not declared_raw or declared_raw not in ALLOWED_AUDIO_MIMES:
        logger.warning(
            "[Security] Rejected audio with unsupported Content-Type",
            extra={"event": "audio_invalid_mime", "declared_mime": declared_raw or "missing"},
        )
        raise AudioValidationError()

    declared_canonical = CANONICAL_AUDIO_MIME[declared_raw]
    detected_type = detect_audio_type(header)
    if not detected_type:
        logger.warning(
            "[Security] Rejected audio with unrecognized magic bytes",
            extra={
                "event": "audio_unknown_signature",
                "declared_mime": declared_canonical,
                "header_hex": header[:16].hex(),
            },
        )
        raise AudioValidationError()

    if detected_type != declared_canonical:
        logger.warning(
            "[Security] Rejected audio with MIME/signature mismatch",
            extra={
                "event": "audio_mime_mismatch",
                "declared_mime": declared_canonical,
                "detected_mime": detected_type,
            },
        )
        raise AudioValidationError()

    return detected_type


async def sanitize_filename(filename: str, max_length: int = 255) -> str:
    """
    Sanitize uploaded filename to prevent path traversal attacks.

    Removes or replaces dangerous characters that could be used in attacks like:
    - ../../../etc/passwd
    - file<script>.mp4

    Args:
        filename: Original filename
        max_length: Maximum allowed filename length

    Returns:
        Sanitized filename safe for storage
    """
    import re

    # Remove path components (e.g., ../../)
    safe_name = filename.split("/")[-1].split("\\")[-1]

    # Remove non-alphanumeric characters except dots, dashes, underscores
    safe_name = re.sub(r'[^a-zA-Z0-9._-]', '_', safe_name)

    # Limit length
    if len(safe_name) > max_length:
        # Keep extension
        parts = safe_name.rsplit('.', 1)
        if len(parts) == 2:
            name, ext = parts
            max_name_len = max_length - len(ext) - 1
            safe_name = name[:max_name_len] + '.' + ext
        else:
            safe_name = safe_name[:max_length]

    return safe_name or "unnamed_file"
