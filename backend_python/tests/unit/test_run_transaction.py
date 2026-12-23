"""`run_transaction` on the real client's transaction loop (its RPCs stubbed)."""
from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from google.api_core.exceptions import Aborted
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import AsyncClient, AsyncTransaction
from src.db.transactions import run_transaction


@pytest.fixture()
def commit() -> Iterator[AsyncMock]:
    with patch.object(AsyncTransaction, "_begin", AsyncMock()), \
         patch.object(AsyncTransaction, "_rollback", AsyncMock()), \
         patch.object(AsyncTransaction, "_commit", AsyncMock()) as stub:
        yield stub


def _db() -> AsyncClient:
    return AsyncClient(project="demo", credentials=AnonymousCredentials())


async def test_a_write_that_never_gets_through_is_a_google_api_error(commit: AsyncMock) -> None:
    """The callers handle GoogleAPIError; the client raises a bare ValueError."""
    commit.side_effect = Aborted("contention")
    with pytest.raises(Aborted):
        await run_transaction(_db(), AsyncMock())
    assert commit.await_count > 1


async def test_contention_is_retried(commit: AsyncMock) -> None:
    commit.side_effect = [Aborted("contention"), None]
    assert await run_transaction(_db(), AsyncMock(return_value="done")) == "done"


async def test_an_error_of_the_body_is_left_as_it_is(commit: AsyncMock) -> None:
    with pytest.raises(ValueError, match="bad value"):
        await run_transaction(_db(), AsyncMock(side_effect=ValueError("bad value")))
    commit.assert_not_awaited()
