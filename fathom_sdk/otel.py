"""Show what a program reports through OpenTelemetry in Fathom, while it runs.

    from fathom_sdk.otel import FathomExporter

    provider.add_span_processor(BatchSpanProcessor(FathomExporter(client)))

Use this next to the exporters you have. A trace is sent once its first span has ended, with the model, tool and agent
calls in it. See `fathom_sdk.importer` for what is read, and why such a run cannot be replayed.
"""

from collections import defaultdict

try:
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
except ImportError as error:
    raise ImportError("FathomExporter needs OpenTelemetry: pip install opentelemetry-sdk") from error

from fathom_sdk.client import FathomClient
from fathom_sdk.importer import import_trace

_MOST_WAITING = 1000  # traces whose first span never ends must not fill the memory


class FathomExporter(SpanExporter):
    def __init__(self, client: FathomClient):
        self.client = client
        self._waiting: dict[str, list[dict]] = defaultdict(list)

    def export(self, spans) -> SpanExportResult:
        for span in spans:
            plain = _plain(span)
            self._waiting[plain["traceId"]].append(plain)
            if span.parent is None or span.parent.is_remote:
                self._send(plain["traceId"])
        while len(self._waiting) > _MOST_WAITING:
            del self._waiting[next(iter(self._waiting))]
        return SpanExportResult.SUCCESS

    def _send(self, trace: str):
        spans = self._waiting.pop(trace)
        try:
            import_trace(self.client, {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]})
        except ValueError:
            pass  # nothing of an agent in it

    def shutdown(self):
        for trace in list(self._waiting):
            self._send(trace)
        self.client.flush()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self.client.flush()


def _plain(span) -> dict:
    """The parts of OTLP that are read."""

    def listed(attributes):
        return [{"key": key, "value": list(value) if isinstance(value, tuple) else value} for key, value in (attributes or {}).items()]

    return {
        "traceId": format(span.context.trace_id, "032x"),
        "spanId": format(span.context.span_id, "016x"),
        "parentSpanId": format(span.parent.span_id, "016x") if span.parent else None,
        "name": span.name,
        "startTimeUnixNano": span.start_time,
        "endTimeUnixNano": span.end_time,
        "attributes": listed(span.attributes),
        "events": [{"name": event.name, "attributes": listed(event.attributes)} for event in span.events],
        "status": {"code": span.status.status_code.name, "message": span.status.description},
    }
