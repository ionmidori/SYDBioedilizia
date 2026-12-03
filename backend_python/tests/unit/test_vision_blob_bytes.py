"""Regression test for the base64-vs-raw-bytes vision bug.

Passing a base64 *string* to ``genai_types.Blob(data=...)`` double-encodes
the image payload on the wire because the genai SDK expects **raw bytes**.
This test drives ``triage.analyze_image_triage`` with a mocked genai client and
asserts ``Blob.data`` is raw ``bytes``, not a base64 string.
"""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.vision import triage


@pytest.mark.asyncio
async def test_triage_sends_raw_bytes_to_blob():
    image_bytes = b"\x89PNG\r\n\x1a\n raw-image-bytes-not-base64"

    fake_response = MagicMock()
    fake_response.text = json.dumps({
        "roomType": "kitchen",
        "currentStyle": "modern",
        "keyFeatures": ["tiles"],
        "condition": "good",
        "renovationNotes": "ok",
    })
    generate_content = AsyncMock(return_value=fake_response)
    fake_client = MagicMock()
    fake_client.aio.models.generate_content = generate_content

    with patch.object(triage, "get_genai_client", return_value=fake_client):
        await triage.analyze_image_triage(image_bytes, mime_type="image/png")

    contents = generate_content.call_args.kwargs["contents"]
    blob = contents[0].parts[1].inline_data
    # The exact raw bytes must reach the Blob — NOT base64.b64encode(...).decode().
    assert isinstance(blob.data, bytes)
    assert blob.data == image_bytes
    assert blob.mime_type == "image/png"
