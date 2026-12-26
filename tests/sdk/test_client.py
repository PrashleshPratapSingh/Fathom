import threading
import time

import pytest

from fathom_sdk import FathomClient, fathom_trace, record


def _traced(client):
    @fathom_trace(client=client)
    def step(i):
        return {"i": i}

    return step


def test_shutdown_sends_every_buffered_span(client, backend):
    step = _traced(client)
    with client.run("big"):
        for i in range(350):
            step(i)
    client.shutdown()

    assert sorted(s["input_data"]["i"] for s in backend.spans) == list(range(350))
    assert all(len(b["spans"]) <= 100 for b in backend.posts_to("/spans/batch"))


def test_spans_survive_a_backend_outage(client, backend):
    failures = iter([503] * 8)
    backend.reply = lambda path, body: next(failures, 201)
    client.start()
    _traced(client)(1)

    deadline = 200
    while not backend.spans and deadline:
        client._stop_event.wait(0.02)
        deadline -= 1
    client.shutdown()

    assert [s["input_data"]["i"] for s in backend.spans] == [1]


def test_one_rejected_span_does_not_take_the_others_with_it(client, backend):
    backend.reply = lambda path, body: 422 if any(s["input_data"]["i"] == 3 for s in body.get("spans", [])) else 201
    step = _traced(client)
    for i in range(6):
        step(i)
    client.shutdown()

    assert sorted(s["input_data"]["i"] for s in backend.spans) == [0, 1, 2, 4, 5]


def test_run_is_finished_after_its_spans_are_delivered(client, backend):
    with client.run("nightly", metadata={"env": "ci"}) as run_id:
        _traced(client)(1)
    client.shutdown()

    paths = [path.rsplit("/traces", 1)[1] for path, _ in backend.requests]
    assert paths == ["/runs", "/spans/batch", f"/runs/{run_id}/finish"]
    assert backend.posts_to("/runs")[0] == {"id": str(run_id), "name": "nightly", "metadata": {"env": "ci"}}
    assert backend.spans[0]["run_id"] == str(run_id)
    assert backend.posts_to("/finish") == [{"status": "completed"}]


def test_run_that_raises_is_finished_as_failed(client, backend):
    with pytest.raises(KeyError):
        with client.run("nightly"):
            raise KeyError("x")
    client.shutdown()

    assert backend.posts_to("/finish") == [{"status": "failed"}]


def test_traced_program_is_not_slowed_or_broken_when_the_backend_hangs(client, backend):
    release = threading.Event()
    backend.reply = lambda path, body: release.wait(5) and 201
    step = _traced(client)

    started = time.perf_counter()
    with client.run("nightly"):
        assert [step(i) for i in range(50)] == [{"i": i} for i in range(50)]
    elapsed = time.perf_counter() - started

    release.set()
    client.shutdown()
    assert elapsed < 1
    assert len(backend.spans) == 50


def test_spans_are_sent_without_calling_start(client, backend):
    _traced(client)(1)

    deadline = time.perf_counter() + 3
    while not backend.spans and time.perf_counter() < deadline:
        time.sleep(0.01)
    assert len(backend.spans) == 1


def test_a_disabled_client_records_but_sends_nothing(backend):
    client = FathomClient(endpoint=backend.url, enabled=False)

    @fathom_trace(client=client)
    def double(x):
        return 2 * x

    recording = record(double, 4)
    client.shutdown()
    assert (recording.result, len(recording.steps)) == (8, 1)
    assert backend.requests == []


def test_the_access_key_is_sent_with_every_request(backend, monkeypatch):
    monkeypatch.setenv("FATHOM_API_KEY", "from-the-environment")
    for client, key in [(FathomClient(backend.url), "from-the-environment"), (FathomClient(backend.url, api_key="given"), "given")]:
        client.post("/x", {})
        client.request("/y", {})
        client.shutdown()
        assert backend.keys[-2:] == [f"Bearer {key}"] * 2
