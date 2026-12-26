import asyncio
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from fathom_sdk import clock, fathom_trace


def test_traced_call_reaches_the_backend_with_its_metadata(client, backend):
    @fathom_trace(client=client, kind="tool_call", metadata={"team": "search"})
    def web_search(query):
        return {"hits": [query]}

    assert web_search("rain") == {"hits": ["rain"]}
    client.shutdown()

    span = backend.span("web_search")
    assert span["status"] == "completed"
    assert span["input_data"] == {"query": "rain"}
    assert span["output_data"] == {"hits": ["rain"]}
    assert span["metadata"]["team"] == "search"


def test_output_that_is_not_a_dict_is_wrapped(client, backend):
    @fathom_trace(client=client)
    def summarize():
        return "short text"

    summarize()
    client.shutdown()

    assert backend.span("summarize")["output_data"] == {"result": "short text"}


def test_secrets_in_arguments_never_leave_the_process(client, backend):
    @fathom_trace(client=client)
    def call(prompt, api_key, options):
        return {"echo": options, "note": "used Bearer abcdefghijklmnop1234"}

    call("hi", api_key="plain-secret-1", options={"Password": "plain-secret-2", "headers": {"Authorization": "plain-secret-3"}, "max_tokens": 5})
    client.shutdown()

    sent = str(backend.requests)
    for secret in ("plain-secret-1", "plain-secret-2", "plain-secret-3", "abcdefghijklmnop1234"):
        assert secret not in sent
    span = backend.span("call")
    assert span["input_data"]["prompt"] == "hi"
    assert span["input_data"]["options"]["max_tokens"] == 5


def test_secrets_in_error_messages_are_hidden(client, backend):
    @fathom_trace(client=client)
    def call():
        raise RuntimeError("bad key sk-abcdefghijklmnopqrstuvwx")

    with pytest.raises(RuntimeError):
        call()
    client.shutdown()

    assert "sk-abcdefghijklmnopqrstuvwx" not in backend.span("call")["error_message"]


def test_method_call_does_not_record_the_object_itself(client, backend):
    class Agent:
        def __init__(self):
            self.notes = "private state"

        @fathom_trace(client=client)
        def step(self, x):
            return {"x": x}

    Agent().step(1)
    client.shutdown()

    assert backend.span("step")["input_data"] == {"x": 1}


async def test_failing_async_step_keeps_its_own_exception(client, backend):
    @fathom_trace(client=client)
    async def fetch():
        raise ValueError("no route")

    with pytest.raises(ValueError, match="no route"):
        await fetch()
    client.shutdown()

    span = backend.span("fetch")
    assert span["status"] == "failed"
    assert "no route" in span["error_message"]


async def test_cancelled_async_step_is_marked_cancelled(client, backend):
    @fathom_trace(client=client)
    async def wait_forever():
        await asyncio.sleep(60)

    task = asyncio.create_task(wait_forever())
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    client.shutdown()

    assert backend.span("wait_forever")["status"] == "cancelled"


def test_nested_steps_share_a_run_and_link_to_their_parent(client, backend):
    @fathom_trace(client=client)
    def child(n):
        return {"n": n}

    @fathom_trace(client=client)
    def pipeline():
        child(1)
        return {}

    pipeline()
    client.shutdown()

    parent, kid = backend.span("pipeline"), backend.span("child")
    assert kid["parent_span_id"] == parent["id"]
    assert kid["run_id"] == parent["run_id"] != "None"


def test_two_separate_top_level_calls_are_two_runs(client, backend):
    @fathom_trace(client=client)
    def pipeline():
        return {}

    pipeline()
    pipeline()
    client.shutdown()

    assert len({s["run_id"] for s in backend.spans}) == 2


@pytest.mark.parametrize(
    "response",
    [
        {"model": "tiny-1", "usage": {"prompt_tokens": 7, "completion_tokens": 5, "total_tokens": 12}},
        SimpleNamespace(model="tiny-1", usage=SimpleNamespace(input_tokens=7, output_tokens=5)),
    ],
    ids=["openai-style dict", "anthropic-style object"],
)
def test_token_use_and_model_are_read_from_the_model_response(client, backend, response):
    @fathom_trace(client=client, kind="llm_call")
    def ask():
        return response

    ask()
    client.shutdown()

    assert backend.span("ask")["token_count"] == 12
    assert backend.span("ask")["model_name"] == "tiny-1"


def test_span_records_where_the_function_lives(client, backend):
    @fathom_trace(client=client)
    def step():
        return {}

    step()
    client.shutdown()

    assert backend.span("step")["metadata"]["code"] == f"{__name__}:{step.__qualname__}"


def test_steps_lie_inside_their_parent_even_when_the_wall_clock_ticks_coarsely(client, backend, monkeypatch):
    """The clock of Windows moves in jumps of 16 ms on some Python versions."""
    exact = time.time
    monkeypatch.setattr(time, "time", lambda: exact() // 0.016 * 0.016)

    @fathom_trace(client=client)
    def child():
        time.sleep(0.003)

    @fathom_trace(client=client)
    def parent():
        for _ in range(5):
            child()

    parent()
    client.shutdown()

    def times(span):
        start = datetime.fromisoformat(span["started_at"]).timestamp()
        return start, start + span["latency_ms"] / 1000

    begin, end = times(backend.span("parent"))
    children = sorted(times(span) for span in backend.spans if span["name"] == "child")
    edges = [begin, *(edge for pair in children for edge in pair), end]
    assert all(later - earlier > -0.0005 for earlier, later in zip(edges, edges[1:]))
    assert abs(begin - exact()) < 1


def test_a_corrected_system_clock_is_followed(monkeypatch):
    before = clock.now().timestamp()
    exact = time.time
    monkeypatch.setattr(time, "time", lambda: exact() + 3600)
    assert 3599 < clock.now().timestamp() - before < 3601
