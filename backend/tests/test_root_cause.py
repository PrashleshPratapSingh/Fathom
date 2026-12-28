"""The first guess at a root cause, made from verdicts alone and labelled as a guess."""

from uuid import uuid4


async def run_with(api, *steps):
    """Each step is (name, parent, status, verdict). Returns the run's DAG."""
    run_id, ids = str(uuid4()), {}
    for second, (name, parent, status, verdict) in enumerate(steps):
        ids[name] = str(uuid4())
        body = {
            "id": ids[name], "run_id": run_id, "name": name, "kind": "tool_call", "status": status,
            "parent_span_id": ids.get(parent), "started_at": f"2026-01-01T00:00:{second:02d}Z",
        }
        assert (await api.post("/traces/spans", json=body)).status_code == 201
        if verdict:
            await api.post("/evaluations", json={"span_id": ids[name], "phase": "judge_llm", "verdict": verdict})
    dag = (await api.get(f"/runs/{run_id}/dag")).json()
    return dag, {span_id: name for name, span_id in ids.items()}


async def suspect(api, *steps):
    dag, names = await run_with(api, *steps)
    return names[dag["root_cause"]["span_id"]]


async def test_error_that_bubbles_up_blames_the_step_that_raised_it(api):
    assert await suspect(
        api,
        ("pipeline", None, "failed", "failure"),
        ("search", "pipeline", "completed", "pass"),
        ("summarize", "pipeline", "failed", "failure"),
    ) == "summarize"


async def test_failed_step_is_found_even_before_any_evaluation_ran(api):
    assert await suspect(
        api, ("pipeline", None, "failed", None), ("search", "pipeline", "failed", None)
    ) == "search"


async def test_earliest_failure_is_suspected_first(api):
    assert await suspect(
        api,
        ("pipeline", None, "completed", "pass"),
        ("summarize", "pipeline", "completed", "failure"),
        ("send", "pipeline", "completed", "failure"),
    ) == "summarize"


async def test_a_mild_warning_does_not_outrank_a_real_failure(api):
    assert await suspect(
        api,
        ("pipeline", None, "completed", "pass"),
        ("search", "pipeline", "completed", "warning"),
        ("send", "pipeline", "completed", "failure"),
    ) == "send"


async def test_only_one_step_is_marked_as_the_origin(api):
    dag, names = await run_with(
        api,
        ("pipeline", None, "failed", "failure"),
        ("summarize", "pipeline", "failed", "failure"),
        ("send", "pipeline", "failed", "failure"),
    )
    marks = {names[s["id"]]: s["root_cause_type"] for s in dag["spans"]}
    assert marks == {"pipeline": "propagated", "summarize": "originating", "send": "propagated"}


async def test_an_unproven_guess_carries_no_confidence_number(api):
    dag, _ = await run_with(api, ("send", None, "failed", "failure"))
    assert dag["root_cause"]["confidence"] is None
    assert dag["root_cause"]["method"] == "first_flag"


async def test_healthy_run_has_no_root_cause(api):
    dag, _ = await run_with(api, ("pipeline", None, "completed", "pass"))
    assert dag["root_cause"] is None


async def test_a_cause_found_by_replays_replaces_the_guess(api):
    dag, names = await run_with(
        api, ("plan", None, "completed", "pass"), ("send", None, "failed", "failure")
    )
    run_id, ids = dag["run"]["id"], {name: span_id for span_id, name in names.items()}
    cause = {
        "span_id": ids["plan"], "proven": True, "confidence": 0.97, "p_value": 0.004, "fail_rate_redone": 0.2,
        "fail_rate_kept": 1.0, "replays": 31, "blocked_by": None, "explanation": "Doing 'plan' (steps[0]) again ...",
        "belief": {ids["plan"]: 0.97, ids["send"]: 0.02},
        "restarts": {ids["plan"]: [2, 12]},
        "blame": {ids["plan"]: 0.77, ids["send"]: 0.03},
    }
    assert (await api.post(f"/runs/{run_id}/cause", json=cause)).status_code == 204
    dag = (await api.get(f"/runs/{run_id}/dag")).json()
    assert dag["root_cause"] == {**cause, "method": "replay", "path": [ids["plan"], ids["send"]]}
    marks = {names[s["id"]]: s["root_cause_type"] for s in dag["spans"]}
    assert marks == {"plan": "originating", "send": "propagated"}
    assert dag["run"]["status"] == "failed"  # only failed runs have a cause, even if no step raised an error


async def test_replays_can_show_that_no_single_step_decides(api):
    dag, _ = await run_with(api, ("plan", None, "failed", "failure"))
    cause = {"span_id": None, "proven": False, "confidence": 0.96, "replays": 40, "explanation": "The run always failed again"}
    await api.post(f"/runs/{dag['run']['id']}/cause", json=cause)
    root_cause = (await api.get(f"/runs/{dag['run']['id']}/dag")).json()["root_cause"]
    assert (root_cause["method"], root_cause["span_id"]) == ("replay", None)


async def test_a_cause_must_name_a_step_of_the_run(api):
    dag, _ = await run_with(api, ("plan", None, "failed", "failure"))
    cause = {"span_id": str(uuid4()), "proven": True, "confidence": 0.9, "replays": 9, "explanation": "x"}
    assert (await api.post(f"/runs/{dag['run']['id']}/cause", json=cause)).status_code == 422
    assert (await api.post(f"/runs/{uuid4()}/cause", json={**cause, "span_id": None})).status_code == 404
