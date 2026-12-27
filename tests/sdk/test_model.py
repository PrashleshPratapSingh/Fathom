"""One line must be enough to trace the model calls of a real client library."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from openai import AsyncOpenAI, OpenAI

from fathom_sdk import Change, fail_rate, fathom_trace, record, record_async, trace_model


@pytest.fixture
def server():
    """Answers "word 1", "word 2", ... so that every real request can be told from a restored one."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append(request)
            word = f"word {len(asked)}"
            base = {"id": "x", "created": 0, "model": "small"}
            if request.get("stream"):
                pieces = [{**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {"content": c}, "finish_reason": None}]} for c in word]
                body, kind = "".join(f"data: {json.dumps(p)}\n\n" for p in pieces) + "data: [DONE]\n\n", "text/event-stream"
            else:
                message = {"role": "assistant", "content": word}
                body = json.dumps({**base, "object": "chat.completion", "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                                   "usage": {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13}})
                kind = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True).start()
    yield asked, {"base_url": f"http://127.0.0.1:{http.server_port}/v1", "api_key": "none"}
    http.shutdown()


def question(text):
    return {"model": "small", "messages": [{"role": "user", "content": text}]}


def test_an_openai_client_is_traced_by_one_line(client, server):
    asked, settings = server
    llm = trace_model(OpenAI(**settings), client=client)

    def agent():
        first = llm.chat.completions.create(**question("a")).choices[0].message.content
        return llm.chat.completions.create(**question(first)).choices[0].message.content

    recording = record(agent)
    assert [(step.name, step.kind) for step in recording.steps] == [("model", "llm_call")] * 2
    assert recording.steps[0].input == question("a")  # what was asked, without fifty unused options
    replay = recording.replay(1)
    assert replay.result == "word 3"
    assert len(asked) == 3  # the first call was restored
    assert asked[2]["messages"][0]["content"] == "word 1"


def test_the_question_can_be_changed_in_a_replay(client, server):
    asked, settings = server
    llm = trace_model(OpenAI(**settings), client=client)
    recording = record(lambda: llm.chat.completions.create(**question("a")).choices[0].message.content)
    recording.replay(0, Change(input={"messages": question("better")["messages"], "temperature": 0}))
    assert asked[1]["messages"][0]["content"] == "better"
    assert asked[1]["temperature"] == 0
    assert asked[1]["model"] == "small"


async def test_an_async_client_too(client, server):
    asked, settings = server
    llm = trace_model(AsyncOpenAI(**settings), client=client)

    async def agent():
        return (await llm.chat.completions.create(**question("a"))).choices[0].message.content

    recording = await record_async(agent)
    assert recording.steps[0].name == "model"
    assert (await recording.replay_async()).result == "word 1"
    assert (await recording.replay_async(0)).result == "word 2"


def test_a_streamed_answer_is_kept_and_given_back(client, server):
    asked, settings = server
    llm = trace_model(OpenAI(**settings), client=client)

    def agent():
        with llm.chat.completions.create(**question("a"), stream=True) as pieces:
            return "".join(piece.choices[0].delta.content for piece in pieces)

    recording = record(agent)
    assert recording.result == "word 1"
    assert recording.replay().result == "word 1"
    assert len(asked) == 1


async def test_an_async_stream(client, server):
    asked, settings = server
    llm = trace_model(AsyncOpenAI(**settings), client=client)

    async def agent():
        pieces = await llm.chat.completions.create(**question("a"), stream=True)
        return "".join([piece.choices[0].delta.content async for piece in pieces])

    recording = await record_async(agent)
    assert recording.result == "word 1"
    assert (await recording.replay_async()).result == "word 1"
    assert len(asked) == 1


def test_an_anthropic_style_client(client):
    replies = iter("abc")
    llm = SimpleNamespace(messages=SimpleNamespace(create=lambda **request: {"content": next(replies)}))
    trace_model(llm, client=client, name="claude")
    recording = record(lambda: llm.messages.create(model="m", messages=[])["content"])
    assert recording.steps[0].name == "claude"
    assert recording.replay().result == "a"


def test_tracing_twice_records_once(client, server):
    asked, settings = server
    llm = OpenAI(**settings)
    trace_model(trace_model(llm, client=client), client=client)
    recording = record(lambda: llm.chat.completions.create(**question("a")).choices[0].message.content)
    assert len(recording.steps) == 1


def test_something_else_is_refused(client):
    with pytest.raises(TypeError, match="fathom_trace"):
        trace_model(object(), client=client)


def test_cause_and_fail_rate_work_through_it_in_parallel(client, server):
    asked, settings = server
    llm = trace_model(OpenAI(**settings), client=client)
    recording = record(lambda: llm.chat.completions.create(**question("a")).choices[0].message.content)
    assert fail_rate(recording, lambda run: True, replays=6, parallel=3) == 1
    assert len(asked) == 7


def test_extra_keywords_of_any_traced_function_are_named(client):
    @fathom_trace(client=client)
    def tool(a, **options):
        return a, options

    recording = record(lambda: tool(1, b=2))
    assert recording.steps[0].input == {"a": 1, "b": 2}
    assert recording.replay(0, Change(input={"a": 5, "b": 3})).result == (5, {"b": 3})
