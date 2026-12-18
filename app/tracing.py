"""OpenTelemetry end-to-end tracing with native Langfuse & OTLP/HTTP export.

Every diagnosis creates a real W3C OpenTelemetry trace covering:
  diagnosis.run -> LangGraph nodes -> LLM generations & read-only tool calls.

- Always captures per-request spans in memory so the API response and Web UI
  display a live trace_id and span waterfall even without external collectors.
- Automatically exports OTLP/HTTP traces to Langfuse v3 when
  LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY are configured, and/or to any
  standard OTLP collector (Jaeger, Grafana Tempo, etc.) when
  OTEL_EXPORTER_OTLP_ENDPOINT is configured.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
import logging
import os
import threading
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode

logger = logging.getLogger(__name__)


def _format_trace_id(trace_id: int) -> str:
    """Format a 128-bit OpenTelemetry trace ID as a 32-char lowercase hex string (W3C standard)."""
    return f"{trace_id:032x}"


def _format_span_id(span_id: int) -> str:
    """Format a 64-bit OpenTelemetry span ID as a 16-char lowercase hex string."""
    return f"{span_id:016x}"


def _parse_otlp_headers(raw: str) -> dict[str, str]:
    """Parse comma-separated 'Key=Value' OTLP header pairs from OTEL_EXPORTER_OTLP_HEADERS."""
    headers: dict[str, str] = {}
    for pair in raw.split(","):
        if "=" not in pair:
            continue
        key, value = pair.split("=", 1)
        key, value = key.strip(), value.strip()
        if key:
            headers[key] = value
    return headers


def langfuse_otlp_config() -> tuple[str, dict[str, str]] | None:
    """Return (endpoint, headers) for Langfuse v3 native OTLP ingestion if configured."""
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
    secret_key = os.getenv("LANGFUSE_SECRET_KEY", "").strip()
    if not public_key or not secret_key:
        return None
    host = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com").strip().rstrip("/")
    token = base64.b64encode(f"{public_key}:{secret_key}".encode("utf-8")).decode("ascii")
    return f"{host}/api/public/otel/v1/traces", {"Authorization": f"Basic {token}"}


def generic_otlp_config() -> tuple[str, dict[str, str]] | None:
    """Return (endpoint, headers) for a generic OTLP/HTTP collector if configured."""
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        return None
    normalized = endpoint.rstrip("/")
    if not normalized.endswith("/v1/traces"):
        normalized = f"{normalized}/v1/traces"
    headers = _parse_otlp_headers(os.getenv("OTEL_EXPORTER_OTLP_HEADERS", ""))
    return normalized, headers


class _InMemoryTraceCapture(SpanProcessor):
    """Collects completed spans only for explicitly registered active trace_ids."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buffers: dict[str, list[ReadableSpan]] = {}

    def register(self, trace_id: str) -> None:
        """Start buffering finished spans for a specific active trace_id."""
        with self._lock:
            self._buffers[trace_id] = []

    def on_end(self, span: ReadableSpan) -> None:
        """OTel SpanProcessor hook called whenever any span finishes; appends to its trace bucket."""
        tid = _format_trace_id(span.context.trace_id)
        with self._lock:
            bucket = self._buffers.get(tid)
            if bucket is not None:
                bucket.append(span)

    def snapshot(self, trace_id: str) -> list[ReadableSpan]:
        """Return a shallow copy of spans captured so far without removing the buffer."""
        with self._lock:
            return list(self._buffers.get(trace_id, []))

    def release(self, trace_id: str) -> list[ReadableSpan]:
        """Pop and return all captured spans for trace_id so completed traces do not leak memory."""
        with self._lock:
            return self._buffers.pop(trace_id, [])


_LOCK = threading.Lock()
_PROVIDER: TracerProvider | None = None
_CAPTURE = _InMemoryTraceCapture()


def _init_provider() -> TracerProvider:
    """Lazily initialize the process-wide OpenTelemetry TracerProvider with in-memory & OTLP processors."""
    global _PROVIDER
    if _PROVIDER is not None:
        return _PROVIDER
    with _LOCK:
        if _PROVIDER is not None:
            return _PROVIDER
        service_name = os.getenv("OTEL_SERVICE_NAME", "devops-diagnostic-agent").strip() or "devops-diagnostic-agent"
        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        provider.add_span_processor(_CAPTURE)

        exporters: list[tuple[str, str, dict[str, str]]] = []
        lf = langfuse_otlp_config()
        if lf:
            exporters.append(("langfuse", lf[0], lf[1]))
        otlp = generic_otlp_config()
        if otlp:
            exporters.append(("otlp", otlp[0], otlp[1]))

        if exporters:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            for label, endpoint, headers in exporters:
                try:
                    exporter = OTLPSpanExporter(endpoint=endpoint, headers=headers, timeout=5)
                    provider.add_span_processor(BatchSpanProcessor(exporter))
                    logger.info("otel_exporter_enabled target=%s endpoint=%s", label, endpoint)
                except Exception as exc:
                    logger.warning("otel_exporter_init_failed target=%s error=%s", label, exc)

        trace.set_tracer_provider(provider)
        _PROVIDER = provider
        return provider


def get_tracer():
    """Return the shared OpenTelemetry Tracer instance."""
    return _init_provider().get_tracer("devops-diagnostic-agent")


def _serialize_spans(spans: list[ReadableSpan]) -> list[dict[str, Any]]:
    """Convert raw OpenTelemetry ReadableSpans into timeline-ordered JSON records for API/UI waterfall."""
    if not spans:
        return []
    ordered = sorted(spans, key=lambda s: (s.start_time or 0, s.end_time or 0))
    origin_ns = min((s.start_time or 0) for s in ordered)
    records: list[dict[str, Any]] = []
    for span in ordered:
        start_ns = span.start_time or origin_ns
        end_ns = span.end_time or start_ns
        attrs = dict(span.attributes or {})
        obs_type = str(attrs.get("langfuse.observation.type") or "span")
        status_code = span.status.status_code if span.status else StatusCode.UNSET
        status_label = "error" if status_code == StatusCode.ERROR else "ok"
        clean_attrs = {
            k: v for k, v in attrs.items()
            if isinstance(v, (str, int, float, bool)) and k != "langfuse.observation.type"
        }
        records.append({
            "span_id": _format_span_id(span.context.span_id),
            "parent_span_id": _format_span_id(span.parent.span_id) if span.parent else None,
            "name": span.name,
            "observation_type": obs_type,
            "start_offset_ms": round(max(0, start_ns - origin_ns) / 1_000_000, 2),
            "duration_ms": round(max(0, end_ns - start_ns) / 1_000_000, 2),
            "status": status_label,
            "attributes": clean_attrs,
        })
    return records


@dataclass
class TraceRun:
    trace_id: str
    root_span: Any
    _finalized_spans: list[dict[str, Any]] = field(default_factory=list)
    _ended: bool = False

    def current_spans(self) -> list[dict[str, Any]]:
        """Return all child spans ended so far (plus a live snapshot of root)."""
        return _serialize_spans(_CAPTURE.snapshot(self.trace_id))

    def end_root(self, exc: Exception | None = None) -> None:
        """Idempotently end the root span, recording error status if an exception occurred."""
        if self._ended:
            return
        self._ended = True
        if exc is not None:
            self.root_span.record_exception(exc)
            self.root_span.set_status(Status(StatusCode.ERROR, str(exc)))
        self.root_span.end()

    def finish_and_collect(self) -> list[dict[str, Any]]:
        """Release the in-memory span buffer once and return the finalized waterfall records."""
        if not self._finalized_spans:
            self._finalized_spans = _serialize_spans(_CAPTURE.release(self.trace_id))
        return self._finalized_spans


def open_root_trace(
    *,
    mode: str,
    cluster: str,
    namespace: str,
    pod_name: str | None,
    question: str,
) -> TraceRun:
    """Start a root span without binding ContextVar (safe across generator yields)."""
    tracer = get_tracer()
    root = tracer.start_span("diagnosis.run")
    trace_id = _format_trace_id(root.get_span_context().trace_id)
    _CAPTURE.register(trace_id)
    root.set_attribute("langfuse.observation.type", "span")
    root.set_attribute("diagnosis.mode", mode)
    root.set_attribute("k8s.cluster.name", cluster)
    root.set_attribute("k8s.namespace.name", namespace)
    if pod_name:
        root.set_attribute("k8s.pod.name", pod_name)
    root.set_attribute("diagnosis.question_preview", question[:200])
    return TraceRun(trace_id=trace_id, root_span=root)


@contextmanager
def use_parent_span(span: Any) -> Iterator[Any]:
    """Temporarily bind an existing span as current parent within a single synchronous step."""
    with trace.use_span(span, end_on_exit=False) as active:
        yield active


@contextmanager
def start_span(
    name: str,
    *,
    observation_type: str = "span",
    attributes: dict[str, Any] | None = None,
) -> Iterator[Any]:
    """Start a child OpenTelemetry span with GenAI / Langfuse semantic attributes."""
    tracer = get_tracer()
    with tracer.start_as_current_span(name) as span:
        span.set_attribute("langfuse.observation.type", observation_type)
        if attributes:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(key, value)
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise


@contextmanager
def trace_diagnosis(
    *,
    mode: str,
    cluster: str,
    namespace: str,
    pod_name: str | None,
    question: str,
) -> Iterator[TraceRun]:
    """Root span context for a single diagnosis request."""
    tracer = get_tracer()
    with tracer.start_as_current_span("diagnosis.run") as root:
        trace_id = _format_trace_id(root.get_span_context().trace_id)
        _CAPTURE.register(trace_id)
        root.set_attribute("langfuse.observation.type", "span")
        root.set_attribute("diagnosis.mode", mode)
        root.set_attribute("k8s.cluster.name", cluster)
        root.set_attribute("k8s.namespace.name", namespace)
        if pod_name:
            root.set_attribute("k8s.pod.name", pod_name)
        root.set_attribute("diagnosis.question_preview", question[:200])
        run = TraceRun(trace_id=trace_id, root_span=root)
        try:
            yield run
        except Exception as exc:
            root.record_exception(exc)
            root.set_status(Status(StatusCode.ERROR, str(exc)))
            raise
        finally:
            # Ensure buffer is always cleaned up after root ends (registered spans stay captured
            # if caller already called finish_and_collect; otherwise release here).
            pass
    # Root span has now ended and been recorded by _CAPTURE.on_end.
    run.finish_and_collect()
