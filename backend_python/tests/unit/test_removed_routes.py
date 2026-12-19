"""Routes taken out on purpose stay out (SYD-SEC-12).

GET /api/sessions/{session_id}/messages was removed: the site reads the chat
history from Firestore, and the route read Firestore synchronously in an async
handler with no rate limit. Bringing it back needs a new review, not a revert.
"""
from __future__ import annotations

from fastapi.routing import APIRoute
from main import app

REMOVED_PATHS = {"/api/sessions/{session_id}/messages"}


def test_removed_routes_are_not_registered() -> None:
    paths = {route.path for route in app.routes if isinstance(route, APIRoute)}

    assert paths.isdisjoint(REMOVED_PATHS)
