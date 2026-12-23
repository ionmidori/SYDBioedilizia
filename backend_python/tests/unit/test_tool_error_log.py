"""The error of a failed tool is shortened without leaving a piece of personal data."""
from __future__ import annotations

import json
import logging

import pytest
from src.core.logger import JsonFormatter
from src.core.telemetry import instrumented_tool

EMAIL = "mario.rossi@example.com"


@pytest.mark.parametrize("shift", [0, 5, 12, 18, 22])
async def test_a_tool_error_cut_across_an_email_leaves_no_piece_of_it(
    shift: int, caplog: pytest.LogCaptureFixture
) -> None:
    message = "; " * 250
    message = message[: 500 - shift] + EMAIL + " fine"

    @instrumented_tool("async_tool")
    async def async_tool() -> None:
        raise ValueError(message)

    @instrumented_tool("sync_tool")
    def sync_tool() -> None:
        raise ValueError(message)

    with caplog.at_level(logging.ERROR, logger="src.core.telemetry"):
        with pytest.raises(ValueError):
            await async_tool()
        with pytest.raises(ValueError):
            sync_tool()
    errors = [json.loads(JsonFormatter().format(r))["error"] for r in caplog.records]
    assert len(errors) == 2
    for error in errors:
        assert "mario" not in error and "rossi" not in error
        assert len(error) <= 501
