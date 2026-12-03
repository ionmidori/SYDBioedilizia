"""
RAG Tools wrappers for ADK consumption.

Provides:
    - retrieve_knowledge: Semantic search across all namespaces (normative + prezzario)
    - retrieve_price_by_code: Exact lookup of a price-list article by its code
    - search_prezzario: Semantic search specifically in the price list
"""
import re

from src.core.logger import get_logger
from src.services.rag_service import NAMESPACE_PREZZARIO, RAGUnavailableError, get_rag_service
from src.utils.data_sanitizer import sanitize_input

logger = get_logger(__name__)

# F-08: conservative PII scrub applied to retrieved document text before it is
# handed to the LLM, so any custom-ingested document (e.g. a project spec) can't
# leak personal data through the RAG context. Only high-precision patterns are
# used (email, Italian codice fiscale) to avoid false positives on the numeric
# prezzario/normative corpus (prices, article codes must survive intact).
_PII_PATTERNS = [
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL_REDACTED]"),
    (re.compile(r"\b[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]\b", re.IGNORECASE), "[CF_REDACTED]"),
]


def _redact_pii(text: str) -> str:
    """Redact high-precision PII (email, codice fiscale) from RAG content."""
    if not text:
        return text
    for pattern, replacement in _PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text

# Returned to the agent when the knowledge base is unreachable. Phrased as an
# instruction so the agent surfaces the degradation to the user instead of
# silently answering without official data.
_RAG_UNAVAILABLE = (
    "SERVIZIO_PREZZARIO_TEMPORANEAMENTE_NON_DISPONIBILE. "
    "ATTENZIONE: la knowledge base ufficiale (prezzario/normative) non è "
    "raggiungibile in questo momento. Informa l'utente che i prezzi ufficiali "
    "non sono disponibili ora e NON inventare importi: invita a riprovare più tardi."
)


async def retrieve_knowledge(query: str) -> str:
    """Searches the SYD knowledge base for renovation-related information.

    Searches across both regulatory/normative knowledge and the regional
    price list (Tariffa Regionale Lazio 2023).

    Args:
        query: Natural language query about renovation topics, building
               regulations, pricing, or construction techniques.

    Returns:
        Formatted string with relevant findings, including source,
        relevance score, and any pricing information.
    """
    rag_service = get_rag_service()

    try:
        results = await rag_service.search_multi_namespace(
            query=query,
            top_k=8,
        )

        if not results:
            return "Nessuna informazione pertinente trovata nella knowledge base."

        formatted_output = "Relevant findings from knowledge base:\n\n"
        for idx, result in enumerate(results, 1):
            metadata = result.get("metadata", {})
            score = result.get("score", 0.0)
            namespace = result.get("namespace", "unknown")
            content = sanitize_input(_redact_pii(metadata.get("chunk_text", "No content text")))
            source = metadata.get("source", "Unknown Source")

            # Prezzario-specific formatting
            codice = metadata.get("codice", "")
            prezzo = metadata.get("prezzo_euro")
            unita = metadata.get("unita_misura", "")
            categoria = metadata.get("categoria", "")

            formatted_output += f"--- Result {idx} (Score: {score:.2f}, Source: {source}, NS: {namespace}) ---\n"

            if codice:
                formatted_output += f"Codice: {codice}\n"
            if categoria:
                formatted_output += f"Categoria: {categoria}\n"
            if prezzo is not None and prezzo > 0:
                formatted_output += f"Prezzo: €{prezzo:.2f}/{unita}\n"

            formatted_output += f"{content}\n\n"

        return formatted_output
    except RAGUnavailableError:
        logger.error("[RAG] knowledge base unavailable", extra={"tool": "retrieve_knowledge"})
        return _RAG_UNAVAILABLE
    except Exception:
        logger.error("[RAG] tool error", extra={"tool": "retrieve_knowledge"}, exc_info=True)
        return _RAG_UNAVAILABLE


async def search_prezzario(query: str, categoria: str = "") -> str:
    """Searches the regional price list (Tariffa Regionale Lazio 2023) for construction work items and prices.

    Use this tool when the user asks about costs, prices, or unit rates
    for specific construction work items (demolitions, flooring, painting, etc.).

    Args:
        query: Description of the work item to search for, e.g.
               'demolizione pavimento in marmo', 'tinteggiatura pareti al mq'.
        categoria: Optional category filter to narrow results, e.g.
                   'Demolizioni e Rimozioni', 'Tinteggiature e Verniciature'.

    Returns:
        Formatted string with matching price-list articles including
        code, description, unit of measure, and unit price.
    """
    rag_service = get_rag_service()

    try:
        filter_dict = None
        if categoria:
            filter_dict = {"categoria": {"$eq": categoria}}

        results = await rag_service.search(
            query=query,
            top_k=10,
            filter_dict=filter_dict,
            namespace=NAMESPACE_PREZZARIO,
        )

        if not results:
            return f"Nessun articolo trovato nel prezzario per: '{query}'."

        formatted_output = f"Articoli dal Prezzario Regionale Lazio 2023 per '{query}':\n\n"
        for idx, result in enumerate(results, 1):
            metadata = result.get("metadata", {})
            score = result.get("score", 0.0)
            codice = metadata.get("codice", "N/D")
            descrizione = sanitize_input(_redact_pii(metadata.get("chunk_text", metadata.get("descrizione", ""))))
            prezzo = metadata.get("prezzo_euro", 0.0)
            unita = metadata.get("unita_misura", "")
            categoria_art = metadata.get("categoria", "")

            formatted_output += f"{idx}. [{codice}] {descrizione}\n"
            if prezzo and prezzo > 0:
                formatted_output += f"   Prezzo: €{prezzo:.2f}/{unita}"
            else:
                formatted_output += "   Prezzo: a corpo/N.D."
            formatted_output += f" | Categoria: {categoria_art} | Score: {score:.2f}\n\n"

        return formatted_output
    except RAGUnavailableError:
        logger.error("[RAG] knowledge base unavailable", extra={"tool": "search_prezzario"})
        return _RAG_UNAVAILABLE
    except Exception:
        logger.error("[RAG] tool error", extra={"tool": "search_prezzario"}, exc_info=True)
        return _RAG_UNAVAILABLE


def _codice_variants(codice: str) -> list[str]:
    """Build exact-match candidates for a price-list code.

    Prezzario codes are stored with a trailing dot (e.g. 'A 3.01.15.f.'), but
    users (and the LLM) often omit it. Return both forms so an exact metadata
    filter matches regardless of the trailing-dot convention.
    """
    base = codice.strip()
    variants = [base]
    other = base[:-1] if base.endswith(".") else base + "."
    if other:
        variants.append(other)
    return variants


async def retrieve_price_by_code(codice_articolo: str) -> str:
    """Looks up a specific price-list article by its exact code.

    Use this tool when the user references a specific article code like
    'A 3.02.14.a.' or 'A 14.01.15.b.' and wants the full details.

    Args:
        codice_articolo: The exact article code from the regional price list,
                         e.g. 'A 3.02.14.a.' or 'A 20.01.1.'

    Returns:
        Full details of the matching article, or a message if not found.
    """
    rag_service = get_rag_service()

    if not codice_articolo or not codice_articolo.strip():
        return "Codice articolo non valido o vuoto."

    try:
        # Exact lookup via metadata filter on the indexed `codice` field.
        # This is deterministic: a code like 'A 3.02.14.a.' resolves to that
        # exact article, never a semantically-similar (wrong) one.
        exact_results = await rag_service.search(
            query=codice_articolo,
            top_k=1,
            filter_dict={"codice": {"$in": _codice_variants(codice_articolo)}},
            namespace=NAMESPACE_PREZZARIO,
            # Deterministic lookup: the filter already pins the article, so skip
            # reranking and never let a global min_score drop the exact match
            # (its semantic score vs the bare code string can be low).
            rerank=False,
            min_score=0.0,
        )

        exact_match = exact_results[0] if exact_results else None

        if exact_match is None:
            # Fallback: semantic search so a typo / partial code still surfaces
            # the closest article, clearly flagged as approximate below.
            results = await rag_service.search(
                query=codice_articolo,
                top_k=3,
                namespace=NAMESPACE_PREZZARIO,
            )
            if not results:
                return f"Articolo '{codice_articolo}' non trovato nel prezzario."
            for r in results:
                r_codice = r.get("metadata", {}).get("codice", "")
                if r_codice.strip().lower() == codice_articolo.strip().lower():
                    exact_match = r
                    break
            results_fallback = results
        else:
            results_fallback = exact_results

        target = exact_match or results_fallback[0]
        metadata = target.get("metadata", {})
        codice = metadata.get("codice", codice_articolo)
        descrizione = sanitize_input(_redact_pii(metadata.get("chunk_text", metadata.get("descrizione", "N/D"))))
        prezzo = metadata.get("prezzo_euro", 0.0)
        unita = metadata.get("unita_misura", "")
        categoria = metadata.get("categoria", "")

        output = f"📋 Articolo {codice}\n"
        output += f"Categoria: {categoria}\n"
        output += f"Descrizione: {descrizione}\n"
        if prezzo and prezzo > 0:
            output += f"Prezzo unitario: €{prezzo:.2f}/{unita}\n"
        else:
            output += "Prezzo: a corpo / da definire\n"

        if not exact_match:
            output += "\n⚠️ Nota: corrispondenza approssimativa (codice esatto non trovato)."

        return output
    except RAGUnavailableError:
        logger.error("[RAG] knowledge base unavailable", extra={"tool": "retrieve_price_by_code"})
        return _RAG_UNAVAILABLE
    except Exception:
        logger.error("[RAG] tool error", extra={"tool": "retrieve_price_by_code"}, exc_info=True)
        return _RAG_UNAVAILABLE
