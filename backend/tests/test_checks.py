"""Checking a run happens in the background, several steps at a time."""

import asyncio
from uuid import uuid4

import pytest

from app.enums import EvaluationPhase, EvaluationVerdict
from app.schemas import EvaluationCreate
from app.services import evaluator


@pytest.fixture
def judge(monkeypatch):
    """A slow judge that counts how many steps it looks at once."""

    class Judge:
        now = most = 0
        fails_on = None

        async def __call__(self, span_id, name, **_):
            self.now += 1
            self.most = max(self.most, self.now)
            await asyncio.sleep(0.05)
            self.now -= 1
            if name == self.fails_on:
                raise RuntimeError("the judge broke")
            return EvaluationCreate(span_id=span_id, phase=EvaluationPhase.JUDGE_LLM, verdict=EvaluationVerdict.PASS)

    judge = Judge()
    monkeypatch.setattr(evaluator, "evaluate_with_llm", judge)
    return judge


async def new_run(api, count, **extra):
    run_id = str(uuid4())
    spans = [
        {"id": str(uuid4()), "run_id": run_id, "name": f"step {i}", "kind": "llm_call", "status": "completed", **extra}
        for i in range(count)
    ]
    await api.post("/traces/spans/batch", json={"spans": spans})
    return run_id


async def finished(api, run_id):
    for _ in range(300):
        state = (await api.get(f"/runs/{run_id}/evaluate")).json()
        if not state["running"]:
            return state
        await asyncio.sleep(0.02)
    raise AssertionError("the checks never finished")


async def verdicts(api, run_id):
    return [s["effective_verdict"] for s in (await api.get(f"/runs/{run_id}/dag")).json()["spans"]]


async def test_checks_run_in_the_background_and_report_progress(api, judge):
    run_id = await new_run(api, 12)
    response = await api.post(f"/runs/{run_id}/evaluate")
    assert (response.status_code, response.json()) == (202, {"running": True, "checked": 0, "total": 12, "failed": 0})
    assert await finished(api, run_id) == {"running": False, "checked": 12, "total": 12, "failed": 0}
    assert await verdicts(api, run_id) == ["pass"] * 12
    assert 2 <= judge.most <= 4  # together, but without flooding the judge


async def test_asking_twice_does_not_check_twice(api, judge):
    run_id = await new_run(api, 4)
    await asyncio.gather(*[api.post(f"/runs/{run_id}/evaluate") for _ in range(3)])
    assert (await finished(api, run_id))["checked"] == 4
    assert judge.most <= 4


async def test_one_broken_check_does_not_lose_the_others(api, judge):
    judge.fails_on = "step 1"
    run_id = await new_run(api, 3)
    await api.post(f"/runs/{run_id}/evaluate")
    assert await finished(api, run_id) == {"running": False, "checked": 3, "total": 3, "failed": 1}
    assert sorted(map(str, await verdicts(api, run_id))) == ["None", "pass", "pass"]


async def test_steps_that_never_ran_are_not_judged(api, judge):
    run_id = await new_run(api, 2, status="pending")
    response = await api.post(f"/runs/{run_id}/evaluate")
    assert response.json() == {"running": False, "checked": 0, "total": 0, "failed": 0}


async def test_unknown_run_is_not_found(api):
    assert (await api.post(f"/runs/{uuid4()}/evaluate")).status_code == 404
    assert (await api.get(f"/runs/{uuid4()}/evaluate")).status_code == 404
