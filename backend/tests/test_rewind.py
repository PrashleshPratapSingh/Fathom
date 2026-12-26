"""Rewinds run in the agent's own process. The backend passes on the request and stores what happened."""

from uuid import uuid4

import pytest


@pytest.fixture
async def run(api):
    """A finished run with two steps."""
    run_id, first, second = (str(uuid4()) for _ in range(3))
    for second_no, (span_id, name) in enumerate([(first, "plan"), (second, "answer")]):
        await api.post("/traces/spans", json={
            "id": span_id, "run_id": run_id, "name": name, "kind": "llm_call", "status": "completed",
            "input_data": {"prompt": "old"}, "output_data": {"result": "old"}, "started_at": f"2026-01-01T00:00:0{second_no}Z",
        })
    await api.post(f"/traces/runs/{run_id}/finish", json={"status": "completed"})
    return {"id": run_id, "plan": first, "answer": second}


def rewind(api, run, step="plan", **extra):
    return api.post(f"/runs/{run['id']}/rewind", json={"span_id": run[step], "mutated_input": {"prompt": "new"}, **extra})


async def claim(api, run):
    return (await api.post("/replays/claim", json={"run_ids": [run["id"]]})).json()["job"]


async def test_without_a_connected_agent_nothing_is_made_up(api, run):
    response = await rewind(api, run)
    assert response.status_code == 409
    assert "serve_replays" in response.json()["detail"]
    dag = (await api.get(f"/runs/{run['id']}/dag")).json()
    assert len(dag["spans"]) == 2


async def test_a_rewind_shows_what_the_agent_really_did(api, run):
    assert await claim(api, run) is None  # the agent is connected, with nothing to do
    response = await rewind(api, run)
    assert (response.status_code, response.json()["status"]) == (202, "queued")
    job = await claim(api, run)
    assert job["id"] == response.json()["id"]
    assert (job["run_id"], job["span_id"], job["input"]) == (run["id"], run["plan"], {"prompt": "new"})
    # A second worker must not get the same job.
    assert await claim(api, run) is None
    assert (await api.get(f"/replays/{job['id']}")).json()["status"] == "running"

    group, redone = str(uuid4()), str(uuid4())
    await api.post("/traces/spans", json={
        "id": redone, "run_id": run["id"], "name": "plan", "kind": "llm_call", "status": "completed",
        "input_data": {"prompt": "new"}, "output_data": {"result": "really new"},
        "rewind_group_id": group, "origin_span_id": run["plan"],
    })
    await api.post(f"/replays/{job['id']}/finish", json={"status": "done", "rewind_group_id": group})

    assert (await api.get(f"/replays/{job['id']}")).json() == {
        "id": job["id"], "status": "done", "message": None, "rewind_group_id": group, "rewound_span_id": redone,
    }
    dag = (await api.get(f"/runs/{run['id']}/dag")).json()
    assert dag["run"]["has_rewinds"] is True
    assert dag["run"]["span_count"] == 2  # the replay is another version of the run, not more steps
    listed = {r["id"]: r for r in (await api.get("/runs", params={"limit": 200})).json()}
    assert listed[run["id"]]["span_count"] == 2
    spans = {s["id"]: s for s in dag["spans"]}
    assert spans[redone]["output_data"] == {"result": "really new"}
    assert spans[redone]["origin_span_id"] == run["plan"]
    assert spans[run["plan"]]["output_data"] == {"result": "old"}  # history is untouched


async def test_a_replay_the_agent_could_not_run_reports_why(api, run):
    await claim(api, run)
    await rewind(api, run)
    job = await claim(api, run)
    await api.post(f"/replays/{job['id']}/finish", json={"status": "failed", "message": "step 'plan' has no argument"})
    state = (await api.get(f"/replays/{job['id']}")).json()
    assert (state["status"], state["message"]) == ("failed", "step 'plan' has no argument")


async def test_step_of_another_run_is_rejected(api, run):
    other = {**run, "id": str(uuid4()), "own": str(uuid4())}
    await api.post("/traces/spans", json={"id": other["own"], "run_id": other["id"], "name": "x", "kind": "llm_call", "status": "completed"})
    await api.post(f"/traces/runs/{other['id']}/finish", json={"status": "completed"})
    assert (await rewind(api, other)).status_code == 422


async def test_running_run_is_rejected(api):
    run_id, span_id = str(uuid4()), str(uuid4())
    await api.post("/traces/spans", json={"id": span_id, "run_id": run_id, "name": "x", "kind": "llm_call", "status": "completed"})
    response = await rewind(api, {"id": run_id, "plan": span_id})
    assert response.status_code == 409
    assert "still running" in response.json()["detail"]


async def test_a_run_says_whether_its_agent_is_connected(api, run):
    async def can_replay():
        return (await api.get(f"/runs/{run['id']}/dag")).json()["can_replay"]

    assert await can_replay() is False
    await claim(api, run)
    assert await can_replay() is True
