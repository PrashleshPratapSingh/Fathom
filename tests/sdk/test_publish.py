"""Replays and proven causes reach the backend as they really happened."""

import random
import threading

import pytest

from fathom_sdk import Change, Survey, fathom_trace, find_cause, publish_cause, publish_replay, publish_survey, record, serve_replays, share_blame


@pytest.fixture
def agent(client):
    @fathom_trace(client=client, kind="llm_call")
    def plan(goal):
        return f"plan {goal} {random.randrange(10**9)}"

    @fathom_trace(client=client, kind="tool_call", side_effects="read")
    def search(text):
        return f"found {text}"

    @fathom_trace(client=client, kind="tool_call", side_effects="write")
    def send(text):
        return "sent"

    @fathom_trace(client=client)
    def pipeline(goal):
        return search(plan(goal))

    def run(goal):
        return send(pipeline(goal))

    return run


def test_a_published_replay_is_a_branch_of_the_recorded_run(agent, client, backend):
    recording = record(agent, "trip")
    client.flush()
    original = {s["name"]: s for s in backend.spans}
    replay = recording.replay(1, Change(input={"goal": "museum"}), simulate={"send": lambda text: "pretend"})
    group = publish_replay(client, recording, replay)
    client.flush()

    branch = {s["name"]: s for s in backend.spans if s["rewind_group_id"]}
    assert set(branch) == {"pipeline", "plan", "search", "send"}
    for name, span in branch.items():
        assert span["rewind_group_id"] == str(group)
        assert span["run_id"] == str(recording.run_id)
        assert span["origin_span_id"] == original[name]["id"]
        assert span["id"] != original[name]["id"]
    assert branch["plan"]["parent_span_id"] == branch["pipeline"]["id"]
    assert branch["plan"]["input_data"] == {"goal": "museum"}
    assert branch["search"]["output_data"]["result"].startswith("found plan museum")
    assert branch["plan"]["metadata"]["replayed_from"] == original["plan"]["id"]
    assert {name: span["metadata"]["replay"] for name, span in branch.items()} == {
        "pipeline": "ran", "plan": "ran", "search": "ran", "send": "simulated"
    }


def test_a_write_that_stopped_the_replay_is_shown_as_waiting(agent, client, backend):
    @fathom_trace(client=client)
    def whole():
        return agent("trip")

    recording = record(whole)
    publish_replay(client, recording, recording.replay(2))
    client.flush()
    (send,) = [s for s in backend.spans if s["rewind_group_id"] and s["name"] == "send"]
    (caller,) = [s for s in backend.spans if s["rewind_group_id"] and s["name"] == "whole"]
    assert (caller["status"], caller["error_message"]) == ("cancelled", None)  # stopped by us, not a failure
    assert send["status"] == "pending"
    assert send["output_data"] == {}


def test_a_proven_cause_is_reported_with_its_evidence(client, backend):
    @fathom_trace(client=client, kind="llm_call")
    def think(i, state):
        return "bad" if state == "bad" or (i == 1 and random.random() < 0.3) else "good"

    def agent():
        state = "good"
        for i in range(4):
            state = think(i, state)
        return state

    random.seed(3)
    while (recording := record(agent)).result == "good":
        pass
    cause = find_cause(recording, lambda run: run.result == "bad", seed=1)
    publish_cause(client, recording, cause)
    client.flush()
    (body,) = backend.posts_to(f"/runs/{recording.run_id}/cause")
    ids = [s["id"] for s in backend.spans if s["run_id"] == str(recording.run_id)]
    assert body["span_id"] == ids[1]
    assert body["proven"] is True
    assert body["fail_rate_redone"] < body["fail_rate_kept"]
    assert body["replays"] == cause.replays
    assert set(body["belief"]) == set(ids)
    failed, tried = body["restarts"][ids[1]]
    assert failed / tried < 0.5  # the search and the proof both redid this step
    assert sum(tried for _, tried in body["restarts"].values()) <= cause.replays
    assert max(body["blame"], key=body["blame"].get) == ids[1]

    shared = share_blame(recording, lambda run: run.result == "bad", budget=30, seed=1)
    publish_cause(client, recording, cause, shared)
    client.flush()
    body = backend.posts_to(f"/runs/{recording.run_id}/cause")[-1]
    assert body["blame"] == {ids[i]: part for i, part in shared.by_step.items()}
    count = lambda *counted: sum(tried for one in counted for _, tried in one.values())
    assert count(body["restarts"]) == count(cause.restarts, shared.restarts)


def test_worker_runs_what_the_ui_asks_for(agent, client, backend):
    recording = record(agent, "trip")
    client.flush()
    plan = backend.span("plan")
    job = {"id": "job-1", "run_id": str(recording.run_id), "span_id": plan["id"], "input": {"goal": "museum"}}
    backend.answers["/replays/claim"] = [{"job": job}]
    stop = threading.Event()
    worker = threading.Thread(target=serve_replays, args=(client, [recording]), kwargs={"stop": stop, "poll_s": 0.01})
    worker.start()
    try:
        for _ in range(300):
            if finished := backend.posts_to("/replays/job-1/finish"):
                break
            stop.wait(0.01)
    finally:
        stop.set()
        worker.join(5)
    branch = [s for s in backend.spans if s["rewind_group_id"]]
    assert finished[0]["status"] == "done"
    assert finished[0]["rewind_group_id"] == branch[0]["rewind_group_id"]
    assert backend.posts_to("/replays/claim")[0] == {"run_ids": [str(recording.run_id)]}
    # The spans were stored before the job was closed, so the UI finds them.
    paths = [path for path, _ in backend.requests]
    assert max(i for i, p in enumerate(paths) if p.endswith("/spans/batch")) < paths.index("/api/v1/replays/job-1/finish")


def test_worker_reports_a_request_it_cannot_run(agent, client, backend):
    recording = record(agent, "trip")
    client.flush()
    job = {"id": "job-2", "run_id": str(recording.run_id), "span_id": backend.span("plan")["id"], "input": {"nope": 1}}
    backend.answers["/replays/claim"] = [{"job": job}]
    stop = threading.Event()
    worker = threading.Thread(target=serve_replays, args=(client, [recording]), kwargs={"stop": stop, "poll_s": 0.01})
    worker.start()
    try:
        for _ in range(300):
            if finished := backend.posts_to("/replays/job-2/finish"):
                break
            stop.wait(0.01)
    finally:
        stop.set()
        worker.join(5)
    assert finished[0]["status"] == "failed"
    assert "nope" in finished[0]["message"]


def test_values_the_ui_never_saw_in_full_are_not_sent_back_as_input(client, backend):
    """The UI shows secrets hidden and long text cut. Unchanged arguments keep their real value."""
    seen = []

    @fathom_trace(client=client, kind="llm_call")
    def ask(api_key, prompt):
        seen.append((api_key, prompt))
        return "ok"

    recording = record(lambda: ask("s3cret-value", "short"))
    client.flush()
    span = backend.span("ask")
    assert span["input_data"]["api_key"] == "[hidden]"
    job = {"id": "job-3", "run_id": str(recording.run_id), "span_id": span["id"],
           "input": {**span["input_data"], "prompt": "longer"}}
    backend.answers["/replays/claim"] = [{"job": job}]
    stop = threading.Event()
    worker = threading.Thread(target=serve_replays, args=(client, [recording]), kwargs={"stop": stop, "poll_s": 0.01})
    worker.start()
    for _ in range(300):
        if backend.posts_to("/replays/job-3/finish"):
            break
        stop.wait(0.01)
    stop.set()
    worker.join(5)
    assert seen[-1] == ("s3cret-value", "longer")


def test_a_survey_is_reported_with_its_limits(client, backend):
    survey = Survey.from_outcomes([True] * 30 + [False] * 10, {"choose": [1] * 9 + [0] * 31, "reply": [0] * 40})
    publish_survey(client, survey, "Hotels")
    client.flush()
    (body,) = backend.posts_to("/surveys")
    assert (body["name"], body["failures"], body["repeat_rate"], body["ceiling"]) == ("Hotels", 40, 0.75, 0.5)
    assert body["ceiling_sure"] > body["ceiling"]
    assert [step["name"] for step in body["by_step"]] == ["choose", "reply"]
    assert body["by_step"][0]["low"] < body["by_step"][0]["blame"] < body["by_step"][0]["high"]
