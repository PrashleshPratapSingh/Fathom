"""Causes and surveys of many runs, for the overview."""

from uuid import uuid4


async def examined(api, step=None, **found):
    run_id, span_id = str(uuid4()), str(uuid4())
    body = {"id": span_id, "run_id": run_id, "name": step or "plan", "kind": "llm_call", "status": "completed"}
    assert (await api.post("/traces/spans", json=body)).status_code == 201
    cause = {"span_id": span_id if step else None, "proven": False, "confidence": 0.9, "replays": 9, "explanation": "...", **found}
    assert (await api.post(f"/runs/{run_id}/cause", json=cause)).status_code == 204
    return run_id


async def test_causes_name_the_step_of_each_run(api):
    proven, unclear = await examined(api, "choose", proven=True), await examined(api)
    causes = {cause["run_id"]: cause for cause in (await api.get("/causes")).json()}
    assert causes[proven].pop("name")
    assert causes[proven] == {"run_id": proven, "step": "choose", "proven": True, "confidence": 0.9}
    assert causes[unclear]["step"] is None


async def test_a_survey_is_kept_and_the_newest_comes_first(api):
    survey = {
        "failures": 40, "repeat_rate": 0.8, "ceiling": 0.4, "ceiling_sure": 0.66, "replays": 160, "explanation": "Started over, ...",
        "by_step": [{"name": "choose", "blame": 0.12, "low": 0.02, "high": 0.22, "p_value": 0.01, "runs": 40}],
    }
    for name in ("first", "second"):
        assert (await api.post("/surveys", json={"name": name, **survey})).status_code == 204
    newest, older = (await api.get("/surveys?limit=2")).json()
    assert (newest["name"], older["name"]) == ("second", "first")
    assert {key: newest[key] for key in survey} == survey


async def test_a_survey_that_makes_no_sense_is_refused(api):
    assert (await api.post("/surveys", json={"name": "x", "failures": 0})).status_code == 422
