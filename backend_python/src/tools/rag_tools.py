"""
RAG tool for ADK consumption: `retrieve_knowledge`, a semantic search over the
regulatory knowledge base (normative, tax bonuses, building rules).

Prices never reach the client (user decision, 3 Dec 2026): the tool searches
only the normative namespace (which holds no price list) and prints no price
fields. The no-figures rule of every agent (OUTPUT_RULES) covers the rest.
"""
import re

from src.core.logger import get_logger
from src.services.rag_service import NAMESPACE_NORMATIVE, RAGUnavailableError, get_rag_service
from src.utils.data_sanitizer import sanitize_input

logger = get_logger(__name__)

# F-08: conservative PII scrub applied to retrieved document text before it is
# handed to the LLM, so any custom-ingested document (e.g. a project spec) can't
# leak personal data through the RAG context. Only high-precision patterns are
# used (email, Italian codice fiscale) to avoid false positives on the corpus.
# The email domain is optional, so a run of characters without one is read once and
# not again from each of its characters: a match is an email only when it has group 1.
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]++(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})?")
_FISCAL_CODE_PATTERN = re.compile(r"\b[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]\b", re.IGNORECASE)


def _redact_pii(text: str) -> str:
    """Redact high-precision PII (email, codice fiscale) from RAG content."""
    if not text:
        return text
    text = _EMAIL_PATTERN.sub(lambda m: "[EMAIL_REDACTED]" if m[1] else m[0], text)
    return _FISCAL_CODE_PATTERN.sub("[CF_REDACTED]", text)


# Returned to the agent when the knowledge base is unreachable. Phrased as an
# instruction so the agent surfaces the degradation to the user instead of
# silently answering without official data.
_RAG_UNAVAILABLE = (
    "SERVIZIO_NORMATIVE_TEMPORANEAMENTE_NON_DISPONIBILE. "
    "ATTENZIONE: la knowledge base ufficiale sulle normative non è raggiungibile "
    "in questo momento. Informa l'utente che ora non puoi consultarla e NON inventare "
    "norme, requisiti o importi: invita a riprovare più tardi."
)


async def retrieve_knowledge(query: str) -> str:
    """Searches the SYD regulatory knowledge base (normative, tax bonuses,
    building rules). It reads no price list.

    Args:
        query: Natural language query about regulations, bonuses or
               construction techniques.

    Returns:
        Formatted string with relevant findings: source, relevance score, text.
    """
    rag_service = get_rag_service()

    try:
        results = await rag_service.search(query=query, top_k=8, namespace=NAMESPACE_NORMATIVE)

        if not results:
            return "Nessuna informazione pertinente trovata nella knowledge base."

        formatted_output = "Relevant findings from knowledge base:\n\n"
        for idx, result in enumerate(results, 1):
            metadata = result.get("metadata", {})
            score = result.get("score", 0.0)
            content = sanitize_input(_redact_pii(metadata.get("chunk_text", "No content text")))
            source = metadata.get("source", "Unknown Source")
            formatted_output += f"--- Result {idx} (Score: {score:.2f}, Source: {source}) ---\n{content}\n\n"

        return formatted_output
    except RAGUnavailableError:
        logger.error("[RAG] knowledge base unavailable", extra={"tool": "retrieve_knowledge"})
        return _RAG_UNAVAILABLE
    except Exception:
        logger.error("[RAG] tool error", extra={"tool": "retrieve_knowledge"}, exc_info=True)
        return _RAG_UNAVAILABLE
