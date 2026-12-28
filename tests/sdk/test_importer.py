"""Traces from OpenTelemetry and Langfuse become runs that Fathom can show."""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from fathom_sdk import FathomClient
from fathom_sdk.cli import main
from fathom_sdk.importer import import_langfuse, import_trace


def otlp(*spans):
    return {"resourceSpans": [{"scopeSpans": [{"spans": list(spans)}]}]}


def wrap(value):
    if isinstance(value, list):
        return {"arrayValue": {"values": [wrap(item) for item in value]}}
    return {"intValue": str(value)} if isinstance(value, int) else {"stringValue": value}


def span(id, name, start, end, parent="", status=None, events=(), **attributes):
    return {
        "traceId": "t1", "spanId": id, "parentSpanId": parent, "name": name,
        "startTimeUnixNano": str(1_790_000_000_000_000_000 + start * 1_000_000),
        "endTimeUnixNano": str(1_790_000_000_000_000_000 + end * 1_000_000),
        "attributes": [{"key": key, "value": wrap(value)} for key, value in attributes.items()],
        "events": list(events), "status": status or {},
    }  # fmt: skip


SAID = json.dumps([{"role": "user", "parts": [{"type": "text", "content": "Book a hotel"}]}])
CALLS = json.dumps([{"role": "assistant", "parts": [{"type": "tool_call", "id": "c1", "name": "book", "arguments": {"name": "Ritz"}}]}])

GENAI = otlp(
    span("d", "execute_tool book", 700, 900, "http", {"code": 2, "message": "sold out"},
         **{"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "book", "gen_ai.tool.call.arguments": '{"name": "Ritz"}'}),
    span("root", "POST /ask", 0, 1000),
    span("a", "invoke_agent travel", 0, 1000, "root", {"code": 2},
         **{"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "travel"}),
    span("b", "chat big-model", 0, 500, "a",
         **{"gen_ai.operation.name": "chat", "gen_ai.request.model": "big-model", "gen_ai.input.messages": SAID,
            "gen_ai.output.messages": CALLS, "gen_ai.system_instructions": '[{"type": "text", "content": "Be careful."}]',
            "gen_ai.usage.input_tokens": 90, "gen_ai.usage.output_tokens": 10}),
    span("http", "GET /hotels", 600, 950, "a"),
)  # fmt: skip


def sent(client, backend):
    client.flush()
    return {span["name"]: span for span in backend.spans}


def test_opentelemetry_spans_become_steps(client, backend):
    (run,) = import_trace(client, GENAI)
    steps = sent(client, backend)
    assert list(steps) == ["travel", "chat big-model", "book"]  # in time order, without the web server's own spans
    ask, book = steps["chat big-model"], steps["book"]
    assert (ask["kind"], ask["model_name"], ask["token_count"], ask["latency_ms"]) == ("llm_call", "big-model", 100, 500)
    assert ask["input_data"] == {"instructions": "Be careful.", "messages": [{"role": "user", "content": "Book a hotel"}]}
    assert ask["output_data"]["result"][0]["tool_calls"] == [{"name": "book", "arguments": {"name": "Ritz"}}]
    assert (book["kind"], book["status"], book["error_message"]) == ("tool_call", "failed", "sold out")
    assert book["input_data"] == {"name": "Ritz"}
    assert book["parent_span_id"] == ask["parent_span_id"] == steps["travel"]["id"]  # the web request between them is left out
    assert steps["travel"]["parent_span_id"] is None
    (opened,) = backend.posts_to("/traces/runs")
    assert (opened["id"], opened["name"]) == (str(run), "travel")
    assert backend.posts_to(f"/traces/runs/{run}/finish") == [{"status": "failed"}]


def test_importing_again_updates_the_same_run(client):
    assert import_trace(client, GENAI) == import_trace(client, [GENAI])


def test_openinference_and_openllmetry_are_read_too(client, backend):
    failed = {"name": "exception", "attributes": [{"key": "exception.type", "value": wrap("KeyError")}, {"key": "exception.message", "value": wrap("x")}]}
    import_trace(
        client,
        otlp(
            span("a", "ChatOpenAI", 0, 5, **{"openinference.span.kind": "LLM", "llm.model_name": "m", "llm.token_count.prompt": 4,
                 "llm.input_messages.0.message.role": "user", "llm.input_messages.0.message.content": "hi", "output.value": "hello"}),
            span("b", "find.tool", 6, 9, "", {"code": "STATUS_CODE_ERROR"}, [failed],
                 **{"traceloop.span.kind": "tool", "traceloop.entity.name": "find", "traceloop.entity.input": '{"q": 1}'}),
            span("c", "openai.chat", 9, 12, **{"llm.request.type": "chat", "gen_ai.prompt.0.role": "user", "gen_ai.prompt.0.content": "hey",
                 "gen_ai.completion.0.content": "ho", "gen_ai.usage.prompt_tokens": 3, "gen_ai.usage.completion_tokens": 2}),
        ),
    )  # fmt: skip
    steps = sent(client, backend)
    assert steps["ChatOpenAI"]["input_data"] == {"messages": [{"role": "user", "content": "hi"}]}
    assert steps["ChatOpenAI"]["output_data"] == {"result": "hello"}
    assert (steps["find"]["kind"], steps["find"]["input_data"], steps["find"]["error_message"]) == ("tool_call", {"q": 1}, "KeyError: x")
    assert steps["openai.chat"]["kind"] == "llm_call" and steps["openai.chat"]["token_count"] == 5
    assert steps["openai.chat"]["output_data"] == {"result": [{"content": "ho"}]}


def observation(id, type, start, end, parent=None, **more):
    return {
        "id": id, "traceId": "lf1", "type": type, "name": id, "parentObservationId": parent, "level": "DEFAULT",
        "startTime": f"2026-12-01T10:00:{start:02d}.000Z", "endTime": f"2026-12-01T10:00:{end:02d}.500Z", **more,
    }  # fmt: skip


OBSERVATIONS = [
    observation("search", "TOOL", 2, 3, "agent", input='{"city": "Paris"}', output="Ritz", level="ERROR", statusMessage="timeout"),
    observation("agent", "AGENT", 0, 9, traceName="Travel desk"),
    observation("ask", "GENERATION", 0, 1, "agent", model="big-model", usageDetails={"input": 7, "output": 3, "total": 10},
                input='[{"role": "user", "content": "Go"}]', output="Searching", totalCost=0.01),
]  # fmt: skip


def check_langfuse(client, backend):
    steps = sent(client, backend)
    assert list(steps) == ["agent", "ask", "search"]
    assert steps["ask"]["input_data"] == {"messages": [{"role": "user", "content": "Go"}]}
    assert (steps["ask"]["token_count"], steps["ask"]["cost_usd"], steps["ask"]["latency_ms"]) == (10, 0.01, 1500)
    assert (steps["search"]["status"], steps["search"]["error_message"]) == ("failed", "timeout")
    assert steps["search"]["input_data"] == {"city": "Paris"}
    assert backend.posts_to("/traces/runs")[0]["name"] == "Travel desk"


def test_a_downloaded_langfuse_trace_is_read(client, backend):
    import_trace(client, {"id": "lf1", "name": "Travel desk", "observations": OBSERVATIONS})
    check_langfuse(client, backend)


@pytest.fixture
def langfuse():
    """Answers like Langfuse: two pages of observations, or the older interface if `new` is off."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            query = {key: values[0] for key, values in parse_qs(url.query).items()}
            body = None
            if self.headers["Authorization"] != "Basic " + base64.b64encode(b"pk:right").decode():
                self.send_response(401)
            elif url.path == "/api/public/v2/observations" and server.new:
                self.send_response(200)
                if query["traceId"] != "lf1":
                    body = {"data": [], "meta": {}}
                else:
                    body = {"data": OBSERVATIONS[2:], "meta": {}} if "cursor" in query else {"data": OBSERVATIONS[:2], "meta": {"cursor": "next"}}
            elif url.path == "/api/public/traces/lf1" and not server.new:
                self.send_response(200)
                body = {"id": "lf1", "name": "Travel desk", "observations": OBSERVATIONS}
            else:
                self.send_response(404)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.new, server.url = True, f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("new", [True, False])
def test_a_trace_is_fetched_from_langfuse(client, backend, langfuse, new):
    langfuse.new = new
    import_langfuse(client, "lf1", host=langfuse.url, public_key="pk", secret_key="right")
    check_langfuse(client, backend)


def test_the_command_imports_files_and_langfuse_traces(backend, langfuse, tmp_path, monkeypatch, capsys):
    lines = tmp_path / "collector.jsonl"
    lines.write_text(json.dumps(GENAI) + "\n" + json.dumps(GENAI))
    monkeypatch.setenv("LANGFUSE_HOST", langfuse.url)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "right")
    assert main(["import", str(lines), "--langfuse", "lf1", "--endpoint", backend.url]) == 0
    assert "Imported 2 runs" in capsys.readouterr().out
    assert len(backend.posts_to("/finish")) == 2


@pytest.mark.parametrize("content, said", [("{}", "no traces found"), (json.dumps(otlp(span("a", "GET /", 0, 1))), "no model, tool or agent calls")])
def test_a_file_without_an_agent_is_explained(tmp_path, capsys, content, said):
    file = tmp_path / "x.json"
    file.write_text(content)
    assert main(["import", str(file)]) == 1
    assert said in capsys.readouterr().err


def test_problems_with_langfuse_are_explained(langfuse, client, monkeypatch, capsys):
    for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert main(["import", "--langfuse", "lf1"]) == 1
    assert "LANGFUSE_SECRET_KEY" in capsys.readouterr().err
    with pytest.raises(ValueError, match="has no trace other"):
        import_langfuse(client, "other", host=langfuse.url, public_key="pk", secret_key="right")
    monkeypatch.setenv("LANGFUSE_HOST", langfuse.url)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "wrong")
    assert main(["import", "--langfuse", "lf1"]) == 1
    assert "401" in capsys.readouterr().err


def test_secrets_in_traces_are_hidden(client, backend):
    import_trace(client, otlp(span("a", "book", 0, 1, **{"gen_ai.operation.name": "execute_tool", "gen_ai.tool.call.arguments": '{"api_key": "hunter2-very-secret"}'})))
    assert sent(client, backend)["book"]["input_data"] == {"api_key": "[hidden]"}


def test_a_running_program_reports_through_opentelemetry(backend, monkeypatch):
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)  # the CrewAI tests switch it off
    pytest.importorskip("opentelemetry.sdk", reason="OpenTelemetry is not installed")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    from fathom_sdk.otel import FathomExporter

    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(FathomExporter(FathomClient(backend.url))))
    tracer = provider.get_tracer("test")
    with tracer.start_as_current_span("not an agent"):
        pass
    with pytest.raises(RuntimeError), tracer.start_as_current_span("request"):
        with tracer.start_as_current_span("chat", attributes={"gen_ai.operation.name": "chat", "gen_ai.usage.input_tokens": 5}):
            pass
        with tracer.start_as_current_span("execute_tool find", attributes={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "find"}):
            raise RuntimeError("offline")
    provider.shutdown()
    steps = {span["name"]: span for span in backend.spans}
    assert list(steps) == ["chat", "find"]
    assert steps["chat"]["token_count"] == 5
    assert (steps["find"]["status"], steps["find"]["error_message"]) == ("failed", "RuntimeError: offline")
