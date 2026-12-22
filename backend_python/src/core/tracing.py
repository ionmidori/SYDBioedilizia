"""
OpenTelemetry tracing initialization for SYD Brain API.

Production: exports traces to Google Cloud Trace via CloudTraceSpanExporter.
Development: prints spans to console via ConsoleSpanExporter.

Cloud Run automatically injects the `X-Cloud-Trace-Context` header.
The W3C TraceContext propagator (default) plus GCP propagator ensures
end-to-end trace correlation from the load balancer through to Firestore.

Usage:
    # In main.py lifespan:
    from src.core.tracing import init_tracing, shutdown_tracing
    init_tracing()        # once at startup
    shutdown_tracing()    # once at shutdown (flushes pending spans)

    # In any module:
    from src.core.tracing import get_tracer
    tracer = get_tracer(__name__)
    with tracer.start_as_current_span("my_operation") as span:
        span.set_attribute("user.id", uid)

Failed export batches are logged at WARNING as `otel_export` (spans, result,
duration), so delivery problems surface in Cloud Logging without flooding on
every successful batch.
"""
import logging
import time
from collections.abc import Sequence

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SpanExporter,
    SpanExportResult,
)

from src.core.version import APP_VERSION

logger = logging.getLogger(__name__)

_SERVICE_NAME = "syd-brain-api"
_provider: TracerProvider | None = None


class LoggingSpanExporter(SpanExporter):
    """Delegating exporter that logs a WARNING `otel_export` line on export failure.

    Keeps Cloud Logging free of per-batch noise while surfacing delivery
    failures (count, result, duration).
    """

    def __init__(self, delegate: SpanExporter) -> None:
        self._delegate = delegate

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        started = time.perf_counter()
        result = self._delegate.export(spans)
        if result != SpanExportResult.SUCCESS:
            logger.warning(
                "otel_export",
                extra={
                    "event": "otel_export",
                    "spans": len(spans),
                    "result": result.name,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
        return result

    def shutdown(self) -> None:
        self._delegate.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._delegate.force_flush(timeout_millis)


def init_tracing() -> None:
    """
    Initialize OpenTelemetry tracing.

    - Production: CloudTraceSpanExporter → Google Cloud Trace
    - Development: ConsoleSpanExporter → stdout (human-readable)

    Safe to call multiple times (idempotent).
    """
    global _provider
    if _provider is not None:
        return

    from src.core.config import settings

    resource = Resource.create({
        "service.name": _SERVICE_NAME,
        "service.version": APP_VERSION,
        "deployment.environment": settings.ENV,
        "cloud.provider": "gcp",
        "cloud.region": settings.ADK_LOCATION,
    })

    _provider = TracerProvider(resource=resource)

    if settings.ENV == "production":
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            exporter = CloudTraceSpanExporter(
                project_id=settings.GOOGLE_CLOUD_PROJECT,
            )
            _provider.add_span_processor(BatchSpanProcessor(LoggingSpanExporter(exporter)))
            logger.info(
                "[Tracing] Cloud Trace exporter initialized",
                extra={
                    "region": settings.ADK_LOCATION,
                },
            )
        except Exception as e:  # noqa: BLE001
            # Non-fatal: fall back to console if Cloud Trace exporter fails
            logger.warning(f"[Tracing] Cloud Trace exporter failed, falling back to console: {e}")
            _provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    else:
        _provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        logger.info("[Tracing] Console exporter initialized (development mode)")

    trace.set_tracer_provider(_provider)
    logger.info("[Tracing] OpenTelemetry initialized", extra={"service": _SERVICE_NAME})


def shutdown_tracing() -> None:
    """Flush pending spans and shut down the tracer provider."""
    global _provider
    if _provider is not None:
        started = time.perf_counter()
        _provider.shutdown()
        logger.info(
            "[Tracing] OpenTelemetry shut down — spans flushed",
            extra={"duration_ms": round((time.perf_counter() - started) * 1000, 1)},
        )
        _provider = None


def get_tracer(name: str) -> trace.Tracer:
    """Get a tracer instance. Falls back to no-op if tracing is not initialized."""
    return trace.get_tracer(name)
