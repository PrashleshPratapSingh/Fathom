"""Look at runs in Fathom that were recorded with OpenTelemetry or Langfuse.

    import_trace(client, json.load(open("trace.json")))        # a file from either of them
    import_langfuse(client, "7f3c...")                          # straight from Langfuse

or in a terminal: `fathom import trace.json` and `fathom import --langfuse 7f3c...`.

Every trace becomes a run with its model and tool calls as steps. Importing the same trace again updates it. A log can
be shown and checked, but not replayed: it says what the agent did, and holds no agent. To find the step that decided
a failure, record the agent itself with `record`.

Of OpenTelemetry this reads the GenAI conventions, OpenInference (Arize Phoenix) and OpenLLMetry (Traceloop), as
OTLP/JSON. Spans that have nothing to do with the agent, such as database calls, are left out.
"""

import json
import os
import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx

from fathom_sdk.client import FathomClient
from fathom_sdk.serialize import scrub_text, to_jsonable
from fathom_sdk.types import SpanData

_KINDS = {
    # OpenTelemetry: gen_ai.operation.name
    "chat": "llm_call", "text_completion": "llm_call", "generate_content": "llm_call", "execute_tool": "tool_call",
    "retrieval": "retrieval", "embeddings": "retrieval", "invoke_agent": "processing", "create_agent": "processing",
    "invoke_workflow": "processing",
    # OpenInference, OpenLLMetry and Langfuse, in lower case
    "llm": "llm_call", "generation": "llm_call", "tool": "tool_call", "retriever": "retrieval", "reranker": "retrieval",
    "embedding": "retrieval", "agent": "processing", "chain": "processing", "workflow": "processing", "task": "processing",
    "span": "processing", "event": "processing", "guardrail": "processing", "evaluator": "processing",
}  # fmt: skip


def import_trace(client: FathomClient, data) -> list[UUID]:
    """Send traces to Fathom. Returns the ids of the runs.

    Args:
        data: Parsed JSON. OTLP (`resourceSpans`), a list of such parts, a Langfuse trace, or its observations.
    """
    traces: dict[str, list[dict]] = defaultdict(list)
    names: dict[str, str] = {}
    for step in _read(data, names):
        traces[step["trace"]].append(step)
    if not traces:
        raise ValueError("no traces found: expected OTLP JSON with `resourceSpans`, or a Langfuse trace or its observations")
    runs = [_send(client, trace, steps, names.get(trace)) for trace, steps in traces.items()]
    if not any(runs):
        raise ValueError("these traces hold no model, tool or agent calls")
    return [run for run in runs if run]


def import_langfuse(
    client: FathomClient,
    trace_id: str,
    *,
    host: str | None = None,
    public_key: str | None = None,
    secret_key: str | None = None,
) -> UUID:
    """Fetch one trace from Langfuse and send it to Fathom. Returns the id of the run.

    The address and the keys are read from LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY when left out.
    """
    host = host or os.environ.get("LANGFUSE_HOST") or os.environ.get("LANGFUSE_BASE_URL") or "https://cloud.langfuse.com"
    keys = public_key or os.environ.get("LANGFUSE_PUBLIC_KEY"), secret_key or os.environ.get("LANGFUSE_SECRET_KEY")
    if not all(keys):
        raise ValueError("Langfuse needs LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY")
    with httpx.Client(base_url=host.rstrip("/") + "/api/public", auth=keys, timeout=30) as langfuse:
        query = {"traceId": trace_id, "fields": "core,basic,io,metadata,model,usage,trace_context", "limit": 1000}
        observations = []
        while True:
            page = langfuse.get("/v2/observations", params=query)
            if page.status_code == 404:  # a server from before this interface
                page = langfuse.get(f"/traces/{trace_id}")
                page.raise_for_status()
                observations = page.json()
                break
            page.raise_for_status()
            observations += page.json()["data"]
            query["cursor"] = page.json().get("meta", {}).get("cursor")
            if not query["cursor"]:
                break
    if not observations:
        raise ValueError(f"Langfuse has no trace {trace_id}")
    return import_trace(client, observations)[0]


# ── Reading: every format becomes a list of dicts with the same keys ──


def _read(data, names: dict[str, str]) -> Iterable[dict]:
    if isinstance(data, list):
        for item in data:
            yield from _read(item, names)
    elif not isinstance(data, dict):
        return
    elif "resourceSpans" in data:
        for resource in data["resourceSpans"]:
            for scope in resource.get("scopeSpans", []):
                yield from map(_from_otlp, scope.get("spans", []))
    elif isinstance(data.get("observations"), list):  # a Langfuse trace, as its API and its download button give it
        trace = data.get("trace") if isinstance(data.get("trace"), dict) else data
        names[trace.get("id")] = trace.get("name")
        for observation in data["observations"]:
            yield _from_langfuse({"traceId": trace.get("id"), **observation})
    elif isinstance(data.get("data"), list):
        yield from _read(data["data"], names)
    elif "traceId" in data and "type" in data:
        if data.get("traceName"):
            names[data["traceId"]] = data["traceName"]
        yield _from_langfuse(data)


def _from_langfuse(one: dict) -> dict:
    usage = one.get("usageDetails") or one.get("usage") or {}
    total = usage.get("total") or sum(n for n in (usage.get("input"), usage.get("output")) if isinstance(n, (int, float)))
    failed = one.get("level") == "ERROR"
    return {
        "trace": one["traceId"],
        "id": one["id"],
        "parent": one.get("parentObservationId"),
        "name": one.get("name") or one["type"].lower(),
        "kind": _KINDS.get(one["type"].lower(), "processing"),
        "input": _parsed(one.get("input")),
        "output": _parsed(one.get("output")),
        "error": one.get("statusMessage") or "Failed" if failed else None,
        "start": _moment(one.get("startTime")),
        "end": _moment(one.get("endTime")),
        "tokens": int(total or 0),
        "model": one.get("model") or one.get("providedModelName"),
        "cost": one.get("totalCost") or one.get("calculatedTotalCost"),
    }


def _from_otlp(span: dict) -> dict:
    at = {item["key"]: _value(item.get("value")) for item in span.get("attributes", [])}
    for event in span.get("events", []):
        details = {item["key"]: _value(item.get("value")) for item in event.get("attributes", [])}
        if event.get("name") == "exception":
            at.setdefault("exception", f"{details.get('exception.type', 'Error')}: {details.get('exception.message', '')}")
        elif str(event.get("name", "")).startswith("gen_ai."):
            at = {**details, **at}

    def first(*keys):
        return next((at[key] for key in keys if at.get(key) not in (None, "")), None)

    said = str(first("gen_ai.operation.name", "openinference.span.kind", "traceloop.span.kind", "llm.request.type") or "").lower()
    kind = _KINDS.get(said) or ("llm_call" if first("gen_ai.request.model", "llm.model_name") else None)
    if kind == "tool_call":
        asked = first("gen_ai.tool.call.arguments", "traceloop.entity.input", "input.value")
        answer = first("gen_ai.tool.call.result", "traceloop.entity.output", "output.value")
        name = first("gen_ai.tool.name", "tool.name", "traceloop.entity.name")
    else:
        asked = first("gen_ai.input.messages") or _numbered(at, "gen_ai.prompt", "llm.input_messages") or first("traceloop.entity.input", "input.value")
        answer = first("gen_ai.output.messages") or _numbered(at, "gen_ai.completion", "llm.output_messages") or first("traceloop.entity.output", "output.value")
        name = first("gen_ai.agent.name", "traceloop.entity.name") if kind == "processing" else None
    asked = _parsed(asked)
    if kind == "llm_call" and (rules := first("gen_ai.system_instructions")):
        asked = {"instructions": _text(_parsed(rules)), "messages": asked}
    counts = [
        first("gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens", "llm.token_count.prompt"),
        first("gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens", "llm.token_count.completion"),
    ]
    status = span.get("status") or {}
    failed = status.get("code") in (2, "STATUS_CODE_ERROR", "ERROR")
    return {
        "trace": span["traceId"],
        "id": span["spanId"],
        "parent": span.get("parentSpanId") or None,
        "name": name or span.get("name") or "step",
        "kind": kind,
        "input": asked,
        "output": _parsed(answer),
        "error": at.get("exception") or status.get("message") or first("error.type") or "Failed" if failed else None,
        "start": _moment(span.get("startTimeUnixNano")),
        "end": _moment(span.get("endTimeUnixNano")),
        "tokens": sum(int(n) for n in counts if n),
        "model": first("gen_ai.response.model", "gen_ai.request.model", "llm.model_name"),
        "cost": first("gen_ai.usage.cost"),
    }


def _value(value):
    """OTLP wraps each value in its type."""
    if not isinstance(value, dict):
        return value
    if "arrayValue" in value:
        return [_value(item) for item in value["arrayValue"].get("values", [])]
    if "kvlistValue" in value:
        return {item["key"]: _value(item.get("value")) for item in value["kvlistValue"].get("values", [])}
    if "intValue" in value:
        return int(value["intValue"])
    return next(iter(value.values()), None)


def _numbered(at: dict, *prefixes) -> list | None:
    """Messages written as gen_ai.prompt.0.role, gen_ai.prompt.0.content and so on."""
    messages: dict[int, dict] = defaultdict(dict)
    for key, value in at.items():
        for prefix in prefixes:
            if found := re.fullmatch(re.escape(prefix) + r"\.(\d+)\.(?:message\.)?(.+)", key):
                messages[int(found[1])][found[2]] = value
    return [messages[i] for i in sorted(messages)] or None


def _parsed(value):
    """Many tools store JSON as text. Messages in parts are joined to what a person would read."""
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if isinstance(value, list):
        return [_message(item) for item in value]
    return value


def _message(message):
    if not (isinstance(message, dict) and isinstance(message.get("parts"), list)):
        return message
    plain = {"role": message.get("role"), "content": _text(message["parts"])}
    if calls := [part for part in message["parts"] if isinstance(part, dict) and part.get("type") == "tool_call"]:
        plain["tool_calls"] = [{"name": call.get("name"), "arguments": call.get("arguments")} for call in calls]
    return plain


def _text(parts):
    if not isinstance(parts, list):
        return parts
    texts = [part if isinstance(part, str) else part.get("content", part.get("response", part.get("result"))) for part in parts]
    texts = [text for text in texts if text is not None]
    return "\n".join(texts) if all(isinstance(text, str) for text in texts) else texts


def _moment(value) -> datetime | None:
    if value in (None, "", 0, "0"):
        return None
    if isinstance(value, str) and not value.isdigit():
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return datetime.fromtimestamp(int(value) / 1e9, timezone.utc)


# ── Sending ──


def _send(client: FathomClient, trace: str, steps: list[dict], name: str | None) -> UUID | None:
    by_id = {step["id"]: step for step in steps}
    kept = {step["id"] for step in steps if step["kind"]}
    if not kept:
        return None

    def parent_of(step):
        """The nearest step above that is kept."""
        seen = set()
        while (parent := by_id.get(step["parent"])) and parent["id"] not in seen:
            if parent["id"] in kept:
                return _id(trace, parent["id"])
            seen.add(parent["id"])
            step = parent
        return None

    run_id = _id(trace)
    steps = sorted((step for step in steps if step["id"] in kept), key=lambda step: (step["start"] is None, step["start"] or 0))
    top = [step for step in steps if parent_of(step) is None]
    title = name or top[0]["name"]
    client.post("/traces/runs", {"id": str(run_id), "name": str(title)[:255], "metadata": {"imported": True, "trace_id": trace}})
    for step in steps:
        took = (step["end"] - step["start"]).total_seconds() * 1000 if step["start"] and step["end"] else 0
        client.buffer_span(
            SpanData(
                id=_id(trace, step["id"]),
                run_id=run_id,
                parent_span_id=parent_of(step),
                name=str(step["name"])[:255],
                kind=step["kind"],
                status="failed" if step["error"] else "completed",
                input_data=_as_dict(step["input"], "messages" if step["kind"] == "llm_call" else "input"),
                output_data=_as_dict(step["output"], "result"),
                error_message=scrub_text(str(step["error"])) if step["error"] else None,
                latency_ms=max(0.0, took),
                token_count=max(0, step["tokens"]),
                model_name=str(step["model"])[:100] if step["model"] else None,
                metadata={"imported": True},
                started_at=step["start"],
                ended_at=step["end"],
                side_effects="none" if step["kind"] == "llm_call" else "unknown",
                cost_usd=float(step["cost"]) if step["cost"] else None,
            )
        )
    client.finish_run(run_id, "failed" if any(step["error"] for step in top) else "completed")
    return run_id


def _id(*parts: str) -> UUID:
    """The same trace always gets the same id, so importing it twice does not double it."""
    return uuid5(NAMESPACE_URL, "/".join(("fathom", *parts)))


def _as_dict(value, key: str) -> dict:
    if value is None:
        return {}
    value = to_jsonable(value)
    return value if isinstance(value, dict) else {key: value}
