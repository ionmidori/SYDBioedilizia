"""
Tests for the RAG tool (src/tools/rag_tools.py).

retrieve_knowledge reads only the regulatory namespace and never prints a
price: the client gets no figures from the chat (user decision, 3 Dec 2026).
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from src.services.rag_service import NAMESPACE_NORMATIVE, RAGUnavailableError
from src.tools import rag_tools


def _service(results=None, side_effect=None) -> MagicMock:
    svc = MagicMock()
    svc.search = AsyncMock(return_value=results, side_effect=side_effect)
    svc.search_multi_namespace = AsyncMock(side_effect=AssertionError("must not search every namespace"))
    return svc


def _hit_with_price_metadata() -> dict:
    """A hit carrying price fields, as a prezzario chunk would: none may be printed."""
    return {
        "id": "abc",
        "score": 0.91,
        "metadata": {
            "chunk_text": "Il bonus ristrutturazioni vale per la manutenzione straordinaria.",
            "source": "guida_bonus.pdf",
            "codice": "A 3.01.15.f.",
            "prezzo_euro": 25.62,
            "unita_misura": "mq",
            "categoria": "Demolizioni e Rimozioni",
        },
    }


async def test_searches_only_the_normative_namespace():
    svc = _service(results=[_hit_with_price_metadata()])
    with patch.object(rag_tools, "get_rag_service", return_value=svc):
        out = await rag_tools.retrieve_knowledge("bonus ristrutturazioni")

    svc.search.assert_awaited_once()
    assert svc.search.call_args.kwargs["namespace"] == NAMESPACE_NORMATIVE
    assert "bonus ristrutturazioni" in out


async def test_prints_no_price_fields():
    svc = _service(results=[_hit_with_price_metadata()])
    with patch.object(rag_tools, "get_rag_service", return_value=svc):
        out = await rag_tools.retrieve_knowledge("bonus")

    for leaked in ("€", "25.62", "Prezzo", "A 3.01.15.f.", "Demolizioni"):
        assert leaked not in out


async def test_outage_is_reported_not_read_as_no_results():
    """An unreachable knowledge base tells the agent so, instead of 'nothing found'."""
    svc = _service(side_effect=RAGUnavailableError("down"))
    with patch.object(rag_tools, "get_rag_service", return_value=svc):
        out = await rag_tools.retrieve_knowledge("norma")
    assert out.startswith("SERVIZIO_NORMATIVE_TEMPORANEAMENTE_NON_DISPONIBILE")
    assert "nessun" not in out.lower()


async def test_no_results_message_is_italian():
    svc = _service(results=[])
    with patch.object(rag_tools, "get_rag_service", return_value=svc):
        out = await rag_tools.retrieve_knowledge("norma")
    assert out.startswith("Nessuna informazione")


def test_the_module_exposes_no_price_lookup():
    for name in ("search_prezzario", "retrieve_price_by_code"):
        assert not hasattr(rag_tools, name)


@pytest.mark.parametrize("unused", [None])
def test_pii_is_still_redacted(unused):
    assert rag_tools._redact_pii("scrivi a mario@example.com") == "scrivi a [EMAIL_REDACTED]"
