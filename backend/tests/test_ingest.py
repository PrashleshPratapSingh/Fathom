"""Ingestion: what the SDK sends must be stored completely, once, and quickly."""

from uuid import uuid4

from sqlalchemy import event

from app.database import engine


def span(run_id, name="step", **fields):
    return {"id": str(uuid4()), "run_id": run_id, "name": name, "kind": "processing", "status": "completed", **fields}


async def new_run(api, **fields):
    response = await api.post("/traces/runs", json={"name": "r", **fields})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def dag(api, run_id):
    return (await api.get(f"/runs/{run_id}/dag")).json()


async def test_run_keeps_the_id_chosen_by_the_client(api):
    run_id = str(uuid4())
    assert await new_run(api, id=run_id) == run_id


async def test_run_that_arrives_after_its_spans_fills_in_the_placeholder(api):
    run_id = str(uuid4())
    await api.post("/traces/spans/batch", json={"spans": [span(run_id)]})
    await new_run(api, id=run_id, name="nightly", metadata={"env": "ci"})

    run = (await dag(api, run_id))["run"]
    assert (run["name"], run["metadata"], run["span_count"]) == ("nightly", {"env": "ci"}, 1)


async def test_finishing_a_run_sets_its_status_and_totals(api):
    run_id = await new_run(api)
    parent = span(run_id, "pipeline", token_count=0, latency_ms=3000, started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:03Z")
    child = span(run_id, "ask", token_count=40, latency_ms=1000, parent_span_id=parent["id"], started_at="2026-01-01T00:00:01Z", ended_at="2026-01-01T00:00:02Z")
    other = span(run_id, "ask", token_count=2, latency_ms=500, parent_span_id=parent["id"], started_at="2026-01-01T00:00:02Z", ended_at="2026-01-01T00:00:02.5Z")
    await api.post("/traces/spans/batch", json={"spans": [parent, child, other]})

    response = await api.post(f"/traces/runs/{run_id}/finish", json={"status": "failed"})

    assert response.status_code == 200
    run = (await dag(api, run_id))["run"]
    assert (run["status"], run["total_tokens"], run["total_latency_ms"]) == ("failed", 42, 3000)


async def test_finishing_an_unknown_run_is_404(api):
    response = await api.post(f"/traces/runs/{uuid4()}/finish", json={"status": "completed"})
    assert response.status_code == 404


async def test_a_run_cannot_be_finished_as_running(api):
    run_id = await new_run(api)
    response = await api.post(f"/traces/runs/{run_id}/finish", json={"status": "running"})
    assert response.status_code == 422


async def test_batch_cost_does_not_grow_with_the_number_of_spans(api):
    run_id = await new_run(api)
    statements = []

    def count(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        response = await api.post("/traces/spans/batch", json={"spans": [span(run_id, f"s{i}") for i in range(100)]})
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)

    assert response.status_code == 201
    assert [s["name"] for s in response.json()] == [f"s{i}" for i in range(100)]
    assert len(statements) <= 6


async def test_same_span_twice_in_one_batch_keeps_the_finished_version(api):
    run_id = await new_run(api)
    done = span(run_id, output_data={"x": 1})
    late = {**done, "status": "running", "output_data": {}}

    response = await api.post("/traces/spans/batch", json={"spans": [done, late]})

    assert response.status_code == 201
    (stored,) = (await dag(api, run_id))["spans"]
    assert (stored["status"], stored["output_data"]) == ("completed", {"x": 1})


async def test_late_running_update_does_not_erase_a_finished_span(api):
    run_id = await new_run(api)
    done = span(run_id, output_data={"x": 1}, latency_ms=12)
    await api.post("/traces/spans", json=done)
    await api.post("/traces/spans", json={**done, "status": "running", "output_data": {}, "latency_ms": 0})

    (stored,) = (await dag(api, run_id))["spans"]
    assert (stored["status"], stored["output_data"], stored["latency_ms"]) == ("completed", {"x": 1}, 12)
