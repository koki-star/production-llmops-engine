import threading
from collections import OrderedDict

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from src.config import settings


class WaterfallCollector(SpanProcessor):
    """Keeps the finished spans of recent traces so the web page can draw a waterfall."""

    def __init__(self, max_traces: int = 100):
        self.max_traces = max_traces
        self.traces: OrderedDict[str, list] = OrderedDict()
        self.lock = threading.Lock()

    def on_end(self, span):
        trace_id = format(span.context.trace_id, "032x")
        parent = format(span.parent.span_id, "016x") if span.parent else None
        row = {
            "name": span.name,
            "span_id": format(span.context.span_id, "016x"),
            "parent_id": parent,
            "start_ns": span.start_time,
            "end_ns": span.end_time,
            "status": span.status.status_code.name,
            "attributes": dict(span.attributes or {}),
        }
        with self.lock:
            self.traces.setdefault(trace_id, []).append(row)
            while len(self.traces) > self.max_traces:
                self.traces.popitem(last=False)

    def waterfall(self, trace_id: str) -> list[dict]:
        with self.lock:
            rows = list(self.traces.get(trace_id, []))
        if not rows:
            return []
        t0 = min(r["start_ns"] for r in rows)
        depth = {}
        rows.sort(key=lambda r: r["start_ns"])
        out = []
        for r in rows:
            depth[r["span_id"]] = depth.get(r["parent_id"], -1) + 1 if r["parent_id"] else 0
            out.append({
                "name": r["name"],
                "depth": depth[r["span_id"]],
                "offset_ms": round((r["start_ns"] - t0) / 1e6, 2),
                "duration_ms": round((r["end_ns"] - r["start_ns"]) / 1e6, 2),
                "status": r["status"],
                "parent_id": r["parent_id"],
                "attributes": {k: v for k, v in r["attributes"].items() if k not in ("input.value", "output.value")},
            })
        return out


collector = WaterfallCollector()
_provider = TracerProvider(resource=Resource.create({
    "service.name": "production-llmops-api",
    "openinference.project.name": settings.phoenix_project,
}))
_provider.add_span_processor(collector)
if settings.phoenix_collector_url:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.phoenix_collector_url)))

tracer = _provider.get_tracer("production-llmops")


def trace_url(trace_id: str) -> str:
    return f"{settings.phoenix_ui_url}/redirects/traces/{trace_id}"


def current_trace_id() -> str:
    return format(trace.get_current_span().get_span_context().trace_id, "032x")
