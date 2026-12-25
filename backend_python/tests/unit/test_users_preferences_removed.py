"""/api/users/preferences — removed with the notifications switch of the profile."""
import pytest
from main import app


@pytest.mark.parametrize("method", ["get", "patch"])
def test_preferences_are_neither_read_nor_saved(method):
    """No email and no page took them into account. The ones saved before stay in
    `users/{uid}/preferences` until the account erasure (test_user_erasure.py)."""
    assert method not in app.openapi()["paths"].get("/api/users/preferences", {})
