"""What a set of failed runs says before anyone looks for a bad step."""

import asyncio
import random
from itertools import count

import pytest

from fathom_sdk import ReplayError, fathom_trace, record, record_async, survey_failures, survey_failures_async
from fathom_sdk.survey import Survey, sign_flip


def failed(run) -> bool:
    return run.result != "good"


@pytest.fixture
def make_agent(client):
    """Each named step breaks the run with its own chance, and a doomed task fails whatever happens."""

    def make(chances: dict, doomed=False):
        def step(name, chance):
            @fathom_trace(client=client, kind="llm_call", name=name)
            def run(state):
                return "bad" if random.random() < chance else state

            return run

        steps = [step(name, chance) for name, chance in chances.items()]

        def agent():
            state = "bad" if doomed else "good"
            for run in steps:
                state = run(state)
            return state

        return agent

    return make


def failures(agent, count, seed=0):
    random.seed(seed)
    found = []
    while len(found) < count:
        recording = record(agent)
        if failed(recording):
            found.append(recording)
    return found


def test_failures_that_always_come_back_cannot_have_a_guilty_step(make_agent):
    survey = survey_failures(failures(make_agent({"plan": 0.0, "write": 0.0}, doomed=True), 30), failed, seed=1)
    assert survey.repeat_rate == 1
    assert survey.ceiling(0.5) == 0
    assert 0 < survey.ceiling(0.5, sure=True) < 0.25  # 30 of 30 leaves room for a repeat rate of 90%
    assert "prompt, model or tools" in survey.explanation
    assert not any(step.matters for step in survey.by_step)


def test_blame_goes_to_the_step_that_makes_the_difference(make_agent):
    agent = make_agent({"plan": 0.0, "search": 0.3, "write": 0.0})
    survey = survey_failures(failures(agent, 40), failed, seed=1)
    worst = survey.by_step[0]
    assert worst.name == "search"
    assert worst.matters and worst.p_value < 0.001
    assert worst.blame == pytest.approx(0.7, abs=0.2)
    assert worst.low < 0.7 < worst.high
    assert [step.matters for step in survey.by_step[1:]] == [False, False]
    assert "'search'" in survey.explanation


def test_all_blame_adds_up_to_what_a_rerun_can_save(make_agent):
    survey = survey_failures(failures(make_agent({"a": 0.2, "b": 0.3, "c": 0.1}), 25), failed, seed=3)
    assert sum(step.blame for step in survey.by_step) == pytest.approx(1 - survey.repeat_rate)


def test_the_cost_is_one_replay_per_model_call_and_run(make_agent):
    seen = []

    def watching(run):
        seen.append(run)
        return failed(run)

    recordings = failures(make_agent({"a": 0.2, "b": 0.3}), 10)
    survey = survey_failures(recordings, watching, seed=0)
    assert survey.replays == 20
    assert len(seen) == 20 + 10  # the recordings are judged too
    assert survey_failures(recordings, failed, seed=0, steps=False).replays == 10


def test_a_quick_survey_only_reruns(make_agent):
    survey = survey_failures(failures(make_agent({"a": 0.2, "b": 0.3}), 10), failed, seed=0, steps=False)
    assert survey.by_step == []
    assert 0 <= survey.repeat_rate <= 1
    assert survey.explanation


def test_runs_that_recovered_are_listed_because_only_there_a_search_can_pay_off(make_agent):
    lucky = failures(make_agent({"a": 0.01}), 4)
    doomed = failures(make_agent({"a": 0.0}, doomed=True), 4)
    survey = survey_failures([*doomed, *lucky], failed, seed=0, steps=False)
    assert survey.recovered == [4, 5, 6, 7]


def test_steps_with_the_same_name_are_told_apart_by_what_came_before(client):
    @fathom_trace(client=client, kind="llm_call")
    def decide(state):
        return state

    @fathom_trace(client=client, kind="tool_call", side_effects="read")
    def search():
        return "bad" if random.random() < 0.5 else "good"

    def agent():
        decide("good")
        return decide(search())

    survey = survey_failures(failures(agent, 12), failed, seed=0)
    assert {step.name for step in survey.by_step} == {"decide (first)", "decide after search"}


def test_a_tool_counts_with_the_model_call_that_asked_for_it(client):
    @fathom_trace(client=client, kind="llm_call")
    def plan():
        return "x"

    @fathom_trace(client=client, kind="tool_call", side_effects="read")
    def flaky():
        return "bad" if random.random() < 0.5 else "good"

    def agent():
        plan()
        return flaky()

    survey = survey_failures(failures(agent, 20), failed, seed=0)
    assert [step.name for step in survey.by_step] == ["plan"]
    assert survey.by_step[0].matters


def test_own_groups_can_be_given(make_agent):
    recordings = failures(make_agent({"a": 0.2, "b": 0.3}), 10)
    survey = survey_failures(recordings, failed, seed=0, group=lambda recording, step: "all")
    assert [step.name for step in survey.by_step] == ["all"]


async def test_async_agents_are_replayed_at_the_same_time(client):
    running, most = 0, 0

    @fathom_trace(client=client, kind="llm_call")
    async def slow():
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.01)
        running -= 1
        return "bad"

    async def agent():
        return await slow()

    recordings = [await record_async(agent) for _ in range(6)]
    most = 0
    survey = await survey_failures_async(recordings, failed, parallel=3)
    assert survey.repeat_rate == 1
    assert most == 3


def test_good_runs_and_empty_lists_are_refused(make_agent):
    with pytest.raises(ValueError, match="no failed runs"):
        survey_failures([], failed)
    with pytest.raises(ValueError, match="did not fail"):
        survey_failures([record(make_agent({"a": 0.0}))], failed)


def test_a_write_in_the_way_is_reported(client):
    numbers = count()

    @fathom_trace(client=client, kind="tool_call", side_effects="write")
    def send(text):
        return "bad"

    recording = record(lambda: send(f"mail {next(numbers)}"))
    with pytest.raises(ReplayError, match="simulate"):
        survey_failures([recording], failed)
    assert survey_failures([recording], failed, simulate={"send": lambda text: "good"}).repeat_rate == 0


def test_the_sign_flip_test_is_exact():
    assert sign_flip([]) == 1
    assert sign_flip([1, 1, 1, 1]) == 1 / 16
    assert sign_flip([1, 1, 1, 0]) == 1 / 8  # a zero says nothing
    assert sign_flip([1, -1]) == 3 / 4
    assert sign_flip([2, -1]) == 1 / 2


def test_no_false_alarm_more_often_than_promised(make_agent):
    """Two steps that never matter, next to one that does."""
    agent = make_agent({"idle": 0.0, "guilty": 0.4, "idle too": 0.0})
    random.seed(5)
    alarms = 0
    for round_ in range(60):
        survey = survey_failures(failures(agent, 12, seed=round_), failed, seed=round_)
        alarms += any(step.matters for step in survey.by_step if step.name != "guilty")
    assert alarms <= 8  # 5% of 60 is 3


def test_the_law_in_numbers():
    survey = Survey.from_outcomes(repeats=[True] * 9 + [False], blame={})
    assert survey.repeat_rate == 0.9
    assert survey.ceiling(0.5) == pytest.approx(0.2)
    assert survey.ceiling(0.05) == 1
    with pytest.raises(ValueError):
        survey.ceiling(0)


def test_every_task_can_have_its_own_right_answer(client):
    @fathom_trace(client=client, kind="llm_call")
    def add(a, b):
        return a + b + 1  # always wrong

    def agent(a, *, b):
        return add(a, b)

    def wrong(run):
        return run.result != run.args[0] + run.kwargs["b"]

    survey = survey_failures([record(agent, a, b=2) for a in range(5)], wrong)
    assert survey.repeat_rate == 1
