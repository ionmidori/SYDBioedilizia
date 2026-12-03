"""
RAG Service using Pinecone and Serverless Integrated Inference.
Provides semantic search capabilities over renovation knowledge base without needing local embedding.

Namespaces:
    - 'prezzario': Structured price-list articles (Tariffa Regionale Lazio 2023)
    - 'normative': Regulatory knowledge, building codes, bonus fiscali
"""
import asyncio
import hashlib
import time
import uuid
from typing import Any, Optional

from pinecone import AwsRegion, CloudProvider, EmbedModel, IndexEmbed, Pinecone, SearchQuery

from src.core.config import settings
from src.core.logger import get_logger

logger = get_logger(__name__)

# Default namespaces for SYD knowledge base
NAMESPACE_PREZZARIO = "prezzario"
NAMESPACE_NORMATIVE = "normative"

INDEX_NAME = "syd-knowledge"

# After a failed start the service tries again on a later search, waiting
# longer each time (15 s, 30 s, 60 s ... at most 5 minutes).
_RETRY_INITIAL_SECONDS = 15.0
_RETRY_MAX_SECONDS = 300.0


class RAGUnavailableError(Exception):
    """The knowledge base cannot be searched right now: Pinecone not configured,
    index missing, or the search failed or timed out. Distinct from an empty
    result, which means the search ran and found nothing.

    Internal to the RAG tools, which turn it into a message for the agent: it is
    never an HTTP error, so it is not an AppException."""


class RAGService:
    """Service to handle retrieval and indexing operations using Pinecone
    Integrated Inference with multilingual-e5-large."""

    # Class defaults: tests build the service with __new__ (no live Pinecone).
    pc: Pinecone | None = None
    index: Any = None
    _next_retry_at: float = 0.0
    _retry_delay: float = _RETRY_INITIAL_SECONDS
    _init_lock: asyncio.Lock | None = None

    def __init__(self, connect: bool = True):
        """``connect=False`` (the chat singleton) defers the Pinecone round-trip
        to the first search, which runs it off the event loop with a timeout."""
        self.pc = None
        self.index = None
        if connect:
            self._initialize()
            if self.index is None:
                self._schedule_retry()

    def _initialize(self) -> None:
        """Connect to the existing index. Never creates it at runtime: the index
        is provisioned by the ingest scripts (`create_index_if_missing`)."""
        if not settings.PINECONE_API_KEY:
            return
        try:
            self.pc = Pinecone(api_key=settings.PINECONE_API_KEY)
            if INDEX_NAME in [idx.name for idx in self.pc.list_indexes()]:
                self.index = self.pc.Index(INDEX_NAME)
                logger.info("Connected to Pinecone index", extra={"index": INDEX_NAME})
            else:
                logger.warning(
                    "Pinecone index not found: an ingest script creates it",
                    extra={"index": INDEX_NAME},
                )
        except Exception:
            logger.error("Failed to initialize RAGService", exc_info=True)
            self.pc = None
            self.index = None

    def create_index_if_missing(self) -> bool:
        """Provisioning only (ingest scripts): create the Integrated Inference
        index when it does not exist. Returns whether an index is connected."""
        if self.index is not None:
            return True
        if self.pc is None:
            logger.error(
                "No Pinecone client: PINECONE_API_KEY missing or the connection failed (see the log above)"
            )
            return False
        try:
            logger.info("Creating Pinecone index with Integrated Inference", extra={"index": INDEX_NAME})
            index_config = self.pc.create_index_for_model(
                name=INDEX_NAME,
                cloud=CloudProvider.AWS,
                region=AwsRegion.US_EAST_1,
                embed=IndexEmbed(
                    model=EmbedModel.Multilingual_E5_Large,
                    metric="cosine",
                    field_map={"text": "chunk_text"}
                )
            )
            if not index_config.host:
                raise RuntimeError(f"Pinecone index '{INDEX_NAME}' created without a host")
            self.index = self.pc.Index(host=index_config.host)
            logger.info("Created and connected to Pinecone index", extra={"index": INDEX_NAME})
            return True
        except Exception:
            logger.error("Failed to create Pinecone index", exc_info=True)
            return False

    def _schedule_retry(self) -> None:
        self._next_retry_at = time.monotonic() + self._retry_delay
        self._retry_delay = min(self._retry_delay * 2, _RETRY_MAX_SECONDS)

    async def _ensure_index(self) -> Any:
        """The connected index, retrying a failed start once its wait is over.

        Raises:
            RAGUnavailableError: Pinecone not configured or the index still missing.
        """
        if self.index is not None:
            return self.index
        if not settings.PINECONE_API_KEY:
            raise RAGUnavailableError("Pinecone not configured")
        if self._init_lock is None:
            self._init_lock = asyncio.Lock()
        async with self._init_lock:
            if self.index is None and time.monotonic() >= self._next_retry_at:
                logger.info("Connecting RAGService to Pinecone")
                try:
                    # Bounded like a search: a hanging control plane must not
                    # stall the chat turn (the thread may finish later).
                    await asyncio.wait_for(
                        asyncio.to_thread(self._initialize), timeout=settings.RAG_TIMEOUT_SECONDS
                    )
                except TimeoutError:
                    logger.warning("Pinecone connection timed out")
                finally:
                    # Also on cancellation: the next search waits its turn.
                    if self.index is None:
                        self._schedule_retry()
                    else:
                        self._retry_delay = _RETRY_INITIAL_SECONDS
        if self.index is None:
            raise RAGUnavailableError("Pinecone index not available")
        return self.index

    # ── Search ────────────────────────────────────────────────────────────────

    async def search(
        self,
        query: str,
        top_k: int = 5,
        filter_dict: dict[str, Any] | None = None,
        namespace: str = NAMESPACE_NORMATIVE,
        rerank: bool | None = None,
        min_score: float | None = None,
    ) -> list[dict[str, Any]]:
        """
        Searches the Pinecone database using Integrated Inference.

        Args:
            query: Natural language query.
            top_k: Maximum number of results to return.
            filter_dict: Optional metadata filter (e.g. {"categoria": {"$eq": "Demolizioni"}}).
            namespace: Pinecone namespace to search.
            rerank: Override RAG_RERANK_ENABLED. When on, over-fetch
                top_k×RAG_RERANK_OVERFETCH candidates and rerank down to top_k
                with a cross-encoder — better precision on near-duplicate articles.
            min_score: Override RAG_MIN_SCORE. Drop hits below this relevance
                score (0.0 disables). Note rerank scores run higher than cosine.

        Returns:
            List of result dicts with 'id', 'score', and 'metadata' keys; empty
            when the search ran and nothing passed the threshold.

        Raises:
            RAGUnavailableError: the index is unavailable, or the search failed
                or timed out.
        """
        index = await self._ensure_index()

        use_rerank = settings.RAG_RERANK_ENABLED if rerank is None else rerank
        threshold = settings.RAG_MIN_SCORE if min_score is None else min_score

        try:
            # Over-fetch candidates when reranking so the cross-encoder has a
            # meaningful pool to re-order; otherwise fetch exactly top_k.
            fetch_k = top_k * max(1, settings.RAG_RERANK_OVERFETCH) if use_rerank else top_k
            query_kwargs: dict[str, Any] = {
                "inputs": {"text": query},
                "top_k": fetch_k,
            }
            if filter_dict:
                query_kwargs["filter"] = filter_dict

            search_kwargs: dict[str, Any] = {
                "namespace": namespace,
                "query": SearchQuery(**query_kwargs),
            }
            if use_rerank:
                # Pinecone hosted reranker expects a plain dict (the SearchRerank
                # object is not JSON-serializable by the data-plane client).
                search_kwargs["rerank"] = {
                    "model": settings.RAG_RERANK_MODEL,
                    "rank_fields": ["chunk_text"],
                    "top_n": top_k,
                }

            # Pinecone SDK call is synchronous → offload to a thread so it
            # never blocks the asyncio event loop (e.g. concurrent chat streams).
            # Bounded: the search runs inside a chat turn; a timeout raises
            # RAGUnavailableError (the tool tells the agent) instead of stalling.
            response = await asyncio.wait_for(
                asyncio.to_thread(lambda: index.search(**search_kwargs)),
                timeout=settings.RAG_TIMEOUT_SECONDS,
            )

            dict_resp = response.to_dict() if hasattr(response, 'to_dict') else (response or {})
            hits = dict_resp.get("result", {}).get("hits", []) or dict_resp.get("matches", [])

            results = []
            for match in hits:
                record = match.get("fields", match.get("metadata", {})) or {}
                # SDK to_dict() emits 'score_'/'id_'; raw/MCP forms use '_score'/'_id'.
                score = (
                    match.get("score_")
                    or match.get("_score")
                    or match.get("score")
                    or 0.0
                )
                rec_id = (
                    match.get("id_")
                    or match.get("_id")
                    or match.get("id")
                    or record.get("_id")
                )
                if threshold and score < threshold:
                    continue
                results.append({
                    "id": rec_id,
                    "score": score,
                    "metadata": record,
                })
            return results
        except Exception as e:
            logger.error("Pinecone search failed", extra={"namespace": namespace}, exc_info=True)
            raise RAGUnavailableError("Pinecone search failed") from e

    async def search_multi_namespace(
        self,
        query: str,
        namespaces: list[str] | None = None,
        top_k: int = 5,
        filter_dict: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Search across multiple namespaces and merge results by score.
        Useful when the agent needs both pricing and regulatory info.

        Args:
            query: Natural language query.
            namespaces: List of namespaces to search. Defaults to all.
            top_k: Results per namespace.
            filter_dict: Optional metadata filter.

        Returns:
            Merged results sorted by score (descending).

        Raises:
            RAGUnavailableError: no namespace could be searched.
        """
        if namespaces is None:
            namespaces = [NAMESPACE_PREZZARIO, NAMESPACE_NORMATIVE]

        # Namespaces are queried concurrently (one round trip instead of N).
        # One failing namespace does not hide the hits of the others.
        per_namespace = await asyncio.gather(*(
            self.search(query=query, top_k=top_k, filter_dict=filter_dict, namespace=ns)
            for ns in namespaces
        ), return_exceptions=True)
        for result in per_namespace:
            if isinstance(result, BaseException) and not isinstance(result, RAGUnavailableError):
                raise result  # e.g. cancellation: not an outage
        failed = [r for r in per_namespace if isinstance(r, RAGUnavailableError)]
        if failed and len(failed) == len(per_namespace):
            raise RAGUnavailableError("No namespace could be searched") from failed[0]
        all_results: list[dict[str, Any]] = []
        for ns, ns_results in zip(namespaces, per_namespace, strict=True):
            if isinstance(ns_results, BaseException):
                logger.warning("Namespace skipped: search failed", extra={"namespace": ns})
                continue
            # Tag each result with its namespace for traceability
            for r in ns_results:
                r["namespace"] = ns
            all_results.extend(ns_results)

        # Sort by relevance score (descending) and take top_k
        all_results.sort(key=lambda x: x.get("score", 0.0), reverse=True)
        return all_results[:top_k]

    # ── Upsert ────────────────────────────────────────────────────────────────

    async def upsert_documents(
        self,
        chunks: list[dict[str, Any]],
        namespace: str = NAMESPACE_NORMATIVE,
    ) -> bool:
        """
        Takes a list of document chunks and upserts them using Integrated Inference.

        Each chunk dict should contain at minimum:
            - 'text': The text content (will be mapped to 'chunk_text' for Pinecone field_map)

        Optional fields are stored as metadata alongside the embedding.
        """
        if not self.index:
            logger.error("RAGService not fully initialized. Cannot upsert.")
            return False

        records = []
        for chunk in chunks:
            record = chunk.copy()
            # Use deterministic ID if 'codice' is present (idempotent for prezzario)
            if "codice" in record:
                record["_id"] = self._deterministic_id(record["codice"])
            else:
                record["_id"] = str(uuid.uuid4())

            # Map 'text' → 'chunk_text' for Pinecone Integrated Inference field_map
            record["chunk_text"] = chunk.get("text", "")
            if "text" in record:
                del record["text"]
            records.append(record)

        try:
            batch_size = 50
            total_batches = (len(records) + batch_size - 1) // batch_size
            for i in range(0, len(records), batch_size):
                batch = records[i:i + batch_size]
                batch_num = i // batch_size + 1
                logger.info(f"Upserting batch {batch_num}/{total_batches} ({len(batch)} records)...")
                # Sync SDK call → offload to a thread to avoid blocking the event loop.
                await asyncio.to_thread(
                    self.index.upsert_records, namespace=namespace, records=batch
                )
                if i + batch_size < len(records):
                    # Async sleep: respects the 250k TPM rate limit for
                    # multilingual-e5-large WITHOUT freezing the event loop.
                    await asyncio.sleep(8)
            logger.info(f"Successfully upserted {len(records)} chunks to Pinecone in namespace '{namespace}'.")
            return True
        except Exception as e:
            logger.error(f"Failed to upsert to Pinecone: {e}", exc_info=True)
            return False

    # ── Namespace Management ──────────────────────────────────────────────────

    async def delete_namespace(self, namespace: str) -> bool:
        """Completely wipe a namespace in Pinecone. Use with caution."""
        if not self.index:
            logger.error("RAGService: Pinecone index not initialized. Cannot delete namespace.")
            return False
        try:
            logger.warning(f"Wiping namespace '{namespace}'. This action is irreversible.")
            await asyncio.to_thread(self.index.delete, delete_all=True, namespace=namespace)
            logger.info(f"Successfully wiped namespace '{namespace}'.")
            return True
        except Exception as e:  # noqa: BLE001
            # Swallow 404 Namespace not found, it just means it's already empty
            if 'Namespace not found' in str(e) or '(404)' in str(e):
                logger.info(f"Namespace '{namespace}' already empty or not found.")
                return True
            logger.error(f"Failed to wipe namespace {namespace}: {e}")
            return False

    def get_stats(self) -> dict[str, Any] | None:
        """Returns index statistics (namespaces, vector counts)."""
        if not self.index:
            return None
        try:
            stats = self.index.describe_index_stats()
            return {
                "total_vectors": stats.total_vector_count,
                "dimension": stats.dimension,
                "namespaces": {
                    ns_name: ns_info.vector_count
                    for ns_name, ns_info in stats.namespaces.items()
                },
            }
        except Exception as e:
            logger.error(f"Failed to get index stats: {e}", exc_info=True)
            return None

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _deterministic_id(codice: str) -> str:
        """Generate a deterministic ID from article code for idempotent upserts."""
        return hashlib.sha256(codice.strip().encode("utf-8")).hexdigest()[:32]


# ── Singleton factory ────────────────────────────────────────────────────────
# Constructing RAGService() opens a Pinecone client and performs a list_indexes()
# network round-trip in _initialize(). This module-level singleton reuses one
# initialized client across the process; a failed start is retried by search()
# (_ensure_index), so one network error at boot does not last the whole process.
_rag_service_singleton: Optional["RAGService"] = None


def get_rag_service() -> "RAGService":
    """Return the process-wide RAGService singleton (lazy-initialized)."""
    global _rag_service_singleton
    if _rag_service_singleton is None:
        # No network here (callers are async tools): the first search connects.
        _rag_service_singleton = RAGService(connect=False)
    return _rag_service_singleton
