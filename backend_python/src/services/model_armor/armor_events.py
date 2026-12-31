"""Structured events of the content checks (Model Armor).

One log line per event, read by the log-based metrics in `deploy/observability/`.
The fields come from the closed sets below, never from a text, an id or an error
message: a metric label must not grow with what users send.
"""
from __future__ import annotations

import logging
from typing import Literal

import requests
from google.api_core import exceptions as api_exceptions
from google.auth.exceptions import GoogleAuthError, TransportError

logger = logging.getLogger(__name__)

ArmorErrorClass = Literal[
    "quota", "permission", "not_found", "invalid_input", "timeout", "unavailable", "unexpected"
]
ArmorPhase = Literal["input", "output", "pdf", "warm_up"]
ArmorEvent = Literal[
    "model_armor_scan_failed",
    "model_armor_filter_skipped",
    "model_armor_blocked",
    "model_armor_off",
    "model_armor_unprotected_turn",
]

# First match wins. The HTTP classes (REST transport) also cover their gRPC subclasses.
_ERROR_CLASSES: tuple[tuple[type[BaseException] | tuple[type[BaseException], ...], ArmorErrorClass], ...] = (
    (api_exceptions.TooManyRequests, "quota"),
    ((api_exceptions.Unauthorized, api_exceptions.Forbidden), "permission"),
    (api_exceptions.NotFound, "not_found"),
    (api_exceptions.BadRequest, "invalid_input"),
    ((api_exceptions.GatewayTimeout, requests.Timeout, TimeoutError), "timeout"),
    ((api_exceptions.ServerError, TransportError, OSError), "unavailable"),
    (GoogleAuthError, "permission"),
)


def classify_error(exc: BaseException) -> ArmorErrorClass:
    """Class of a failed call; retries that ran out of time count as their last error."""
    if isinstance(exc, api_exceptions.RetryError):
        return classify_error(exc.cause) if exc.cause is not None else "timeout"
    for types, name in _ERROR_CLASSES:
        if isinstance(exc, types):
            return name
    return "unexpected"


def log_armor_event(
    event: ArmorEvent, *, phase: ArmorPhase, error_class: ArmorErrorClass | None = None
) -> None:
    """Write one event line."""
    fields: dict[str, str] = {"event": event, "phase": phase}
    if error_class is not None:
        fields["error_class"] = error_class
    logger.warning(event, extra=fields)
