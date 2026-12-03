"""
Tests for RAGService.search (src/services/rag_service.py).

Focus: the result parsing (SDK to_dict emits score_/id_), min_score
filtering, and rerank request shaping (over-fetch + rerank payload).
"""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from src.core import config
from src.services import rag_service as rag_module
from src.services.rag_service import INDEX_NAME, RAGService, RAGUnavailableError


class _FakeResp:
    """Mimics the Pinecone search response object with .to_dict()."""
    def __init__(self, hits):
        self._hits = hits

    def to_dict(self):
        return {"result": {"hits": self._hits}}


def _hit(codice, score, text="Codice articolo: X. Demolizione."):
    # SDK to_dict() uses the trailing-underscore keys.
    return {"id_": f"id-{codice}", "score_": score, "fields": {"codice": codice, "chunk_text": text}}


def _service_with_hits(hits):
    """RAGService bypassing __init__ (no live Pinecone), index.search → hits."""
    svc = RAGService.__new__(RAGService)
    svc.pc = object()
    svc.index = MagicMock()
    svc.index.search.return_value = _FakeResp(hits)
    return svc


@pytest.mark.asyncio
async def test_search_parses_score_and_id_underscore_keys():
    """Regression: previously score was read as 'score' (always 0.0)."""
    svc = _service_with_hits([_hit("A 1.", 0.91), _hit("A 2.", 0.80)])
    with patch.object(config.settings, "RAG_RERANK_ENABLED", False), \
         patch.object(config.settings, "RAG_MIN_SCORE", 0.0):
        res = await svc.search("demolizione", top_k=2)
    assert [r["score"] for r in res] == [0.91, 0.80]
    assert res[0]["id"] == "id-A 1."
    assert res[0]["metadata"]["codice"] == "A 1."


@pytest.mark.asyncio
async def test_search_min_score_filters_low_hits():
    svc = _service_with_hits([_hit("A 1.", 0.91), _hit("A 2.", 0.40)])
    with patch.object(config.settings, "RAG_RERANK_ENABLED", False):
        res = await svc.search("demolizione", top_k=5, min_score=0.5)
    assert [r["metadata"]["codice"] for r in res] == ["A 1."]


@pytest.mark.asyncio
async def test_search_rerank_overfetches_and_sends_rerank_payload():
    svc = _service_with_hits([_hit("A 1.", 0.99)])
    with patch.object(config.settings, "RAG_RERANK_ENABLED", True), \
         patch.object(config.settings, "RAG_RERANK_OVERFETCH", 4), \
         patch.object(config.settings, "RAG_RERANK_MODEL", "bge-reranker-v2-m3"), \
         patch.object(config.settings, "RAG_MIN_SCORE", 0.0):
        await svc.search("demolizione", top_k=5)

    _, kwargs = svc.index.search.call_args
    # Over-fetch: query top_k must be 5 × 4 = 20
    assert kwargs["query"].top_k == 20
    assert kwargs["rerank"] == {
        "model": "bge-reranker-v2-m3",
        "rank_fields": ["chunk_text"],
        "top_n": 5,
    }


@pytest.mark.asyncio
async def test_search_no_rerank_fetches_exact_top_k_and_omits_rerank():
    svc = _service_with_hits([_hit("A 1.", 0.9)])
    with patch.object(config.settings, "RAG_RERANK_ENABLED", True), \
         patch.object(config.settings, "RAG_MIN_SCORE", 0.0):
        await svc.search("demolizione", top_k=3, rerank=False)

    _, kwargs = svc.index.search.call_args
    assert kwargs["query"].top_k == 3
    assert "rerank" not in kwargs


@pytest.mark.asyncio
async def test_search_no_hits_returns_empty_list():
    """[] means the search ran and found nothing, never an outage."""
    svc = _service_with_hits([])
    with patch.object(config.settings, "RAG_RERANK_ENABLED", False):
        assert await svc.search("x") == []


@pytest.mark.asyncio
async def test_search_raises_when_not_configured():
    svc = RAGService.__new__(RAGService)
    with patch.object(config.settings, "PINECONE_API_KEY", None), pytest.raises(RAGUnavailableError):
        await svc.search("x")


@pytest.mark.asyncio
async def test_search_raises_on_api_error():
    svc = _service_with_hits([])
    svc.index.search.side_effect = RuntimeError("503 from Pinecone")
    with patch.object(config.settings, "RAG_RERANK_ENABLED", False), pytest.raises(RAGUnavailableError):
        await svc.search("x")


@pytest.mark.asyncio
async def test_search_raises_on_timeout():
    svc = _service_with_hits([])

    async def _timeout(awaitable, *_args, **_kwargs):
        awaitable.close()
        raise TimeoutError

    with patch.object(config.settings, "RAG_RERANK_ENABLED", False), \
         patch.object(rag_module.asyncio, "wait_for", _timeout), \
         pytest.raises(RAGUnavailableError):
        await svc.search("x")


@pytest.mark.asyncio
async def test_multi_namespace_keeps_the_hits_of_the_namespaces_that_answer():
    """One namespace down (e.g. normative) must not hide the prices found."""
    svc = _service_with_hits([])
    svc.index.search.side_effect = [_FakeResp([_hit("A 1.", 0.9)]), RuntimeError("down")]
    with patch.object(config.settings, "RAG_RERANK_ENABLED", False), \
         patch.object(config.settings, "RAG_MIN_SCORE", 0.0):
        res = await svc.search_multi_namespace("x")
    assert [r["metadata"]["codice"] for r in res] == ["A 1."]


@pytest.mark.asyncio
async def test_multi_namespace_raises_when_every_namespace_fails():
    svc = _service_with_hits([])
    svc.index.search.side_effect = RuntimeError("down")
    with patch.object(config.settings, "RAG_RERANK_ENABLED", False), pytest.raises(RAGUnavailableError):
        await svc.search_multi_namespace("x")


def test_the_chat_singleton_does_no_network_on_creation():
    """Built from async tools: the Pinecone round-trip waits for the first search."""
    with patch.object(rag_module, "_rag_service_singleton", None), \
         patch.object(config.settings, "PINECONE_API_KEY", "k"), \
         patch.object(rag_module, "Pinecone") as factory:
        rag_module.get_rag_service()
    factory.assert_not_called()


@pytest.mark.asyncio
async def test_a_hanging_connection_is_bounded_and_retried_later():
    clock = [1000.0]

    def _hang(*_args, **_kwargs):
        time.sleep(0.5)
        raise ConnectionError("too late")

    with patch.object(config.settings, "PINECONE_API_KEY", "k"), \
         patch.object(config.settings, "RAG_TIMEOUT_SECONDS", 0.05), \
         patch.object(rag_module, "time", SimpleNamespace(monotonic=lambda: clock[0])), \
         patch.object(rag_module, "Pinecone", side_effect=_hang):
        svc = RAGService(connect=False)
        started = time.perf_counter()
        with pytest.raises(RAGUnavailableError):
            await svc.search("x")
        assert time.perf_counter() - started < 0.4  # did not wait for the hanging thread
        assert svc._next_retry_at > clock[0]  # the next search waits its turn


def _pinecone(index_names: list[str]) -> MagicMock:
    pc = MagicMock()
    pc.list_indexes.return_value = [MagicMock(name=n) for n in index_names]
    for item, name in zip(pc.list_indexes.return_value, index_names, strict=True):
        item.name = name
    return pc


def test_initialize_never_creates_the_index():
    """A missing index is a provisioning error, not something to create at runtime."""
    pc = _pinecone([])
    with patch.object(config.settings, "PINECONE_API_KEY", "k"), \
         patch.object(rag_module, "Pinecone", return_value=pc):
        svc = RAGService()
    assert svc.index is None
    pc.create_index_for_model.assert_not_called()


def test_create_index_if_missing_is_explicit():
    pc = _pinecone([])
    pc.create_index_for_model.return_value = MagicMock(host="h")
    with patch.object(config.settings, "PINECONE_API_KEY", "k"), \
         patch.object(rag_module, "Pinecone", return_value=pc):
        svc = RAGService()
        assert svc.create_index_if_missing() is True
    pc.create_index_for_model.assert_called_once()
    pc.Index.assert_called_with(host="h")


@pytest.mark.asyncio
async def test_failed_start_is_retried_after_backoff():
    """One network error at boot must not leave the singleton broken for the process."""
    clock = [1000.0]
    healthy = _pinecone([INDEX_NAME])
    healthy.Index.return_value.search.return_value = _FakeResp([_hit("A 1.", 0.9)])
    with patch.object(config.settings, "PINECONE_API_KEY", "k"), \
         patch.object(config.settings, "RAG_RERANK_ENABLED", False), \
         patch.object(config.settings, "RAG_MIN_SCORE", 0.0), \
         patch.object(rag_module, "time", SimpleNamespace(monotonic=lambda: clock[0])), \
         patch.object(rag_module, "Pinecone", side_effect=[ConnectionError("boot"), healthy]) as factory:
        svc = RAGService()
        assert svc.index is None

        # Still inside the wait: no new attempt, the search reports the outage.
        with pytest.raises(RAGUnavailableError):
            await svc.search("x")
        assert factory.call_count == 1

        clock[0] += 16
        res = await svc.search("x")

    assert factory.call_count == 2
    assert [r["metadata"]["codice"] for r in res] == ["A 1."]


@pytest.mark.asyncio
async def test_concurrent_searches_retry_once():
    clock = [1000.0]
    with patch.object(config.settings, "PINECONE_API_KEY", "k"), \
         patch.object(rag_module, "time", SimpleNamespace(monotonic=lambda: clock[0])), \
         patch.object(rag_module, "Pinecone", side_effect=ConnectionError("down")) as factory:
        svc = RAGService()
        clock[0] += 16
        results = await asyncio.gather(svc.search("a"), svc.search("b"), return_exceptions=True)
    assert all(isinstance(r, RAGUnavailableError) for r in results)
    assert factory.call_count == 2  # boot + a single retry
