"""Several steps can share a failure, and the cost of finding out is known beforehand."""

import random
from types import SimpleNamespace

import pytest

from fathom_sdk import estimate_cost, fathom_trace, find_cause, record, share_blame


def bad(run) -> bool:
    return run.result == "bad"


@pytest.fixture
def leaky_agent(client):
    """Ten steps. Steps 2 and 7 may each lose a point, and a run fails by chance: more often, the more points it lost."""

    @fathom_trace(client=client, kind="llm_call")
    def think(i, lost):
        return lost + (i in (2, 7) and random.random() < 0.5)

    @fathom_trace(client=client, kind="llm_call")
    def answer(lost):
        return "bad" if random.random() < (0.0, 0.5, 1.0)[lost] else "good"

    def agent():
        lost = 0
        for i in range(10):
            lost = think(i, lost)
        return answer(lost)

    return agent


def test_two_steps_share_the_blame(leaky_agent):
    random.seed(3)
    recording = record(leaky_agent)
    while not (bad(recording) and recording.steps[9].output == 2):
        recording = record(leaky_agent)
    shared = share_blame(recording, bad, budget=200, seed=1)
    assert {share.step.index for share in shared.shares} <= {2, 7}
    around = [sum(shared.by_step[i] for i in steps) for steps in ((1, 2, 3), (6, 7, 8))]  # 25 points each
    assert around == pytest.approx([0.25, 0.25], abs=0.15)
    assert sum(shared.by_step.values()) + shared.from_start == pytest.approx(0.98, abs=0.02)
    assert shared.replays == 200
    assert "Started over, this case fails about" in shared.explanation


def test_a_case_that_always_fails_was_lost_before_the_first_step(client):
    @fathom_trace(client=client, kind="llm_call")
    def think(i):
        return i

    recording = record(lambda: [think(i) for i in range(4)] and "bad")
    shared = share_blame(recording, bad, budget=20)
    assert shared.shares == []
    assert shared.from_start > 0.85
    assert "before the first step" in shared.explanation


def test_there_is_no_blame_to_share_in_a_good_run(client):
    with pytest.raises(ValueError, match="did not fail"):
        share_blame(record(lambda: "good"), bad)


@pytest.fixture
def chain(client):
    def make(steps, repeats):
        @fathom_trace(client=client, kind="llm_call")
        def think(i, state):
            wrong = state == "bad" or (i == 3 and (repeats or random.random() < 0.3))
            return SimpleNamespace(state="bad" if wrong else "good", usage={"prompt_tokens": 90, "completion_tokens": 10})

        def agent():
            state = "good"
            for i in range(steps):
                state = think(i, state).state
            return state

        random.seed(0)
        while not bad(recording := record(agent)):
            pass
        return recording

    return make


@pytest.mark.parametrize("repeats", [True, False])
def test_the_estimate_covers_what_a_search_really_uses(chain, repeats):
    recording = chain(8, repeats)
    estimate = estimate_cost(recording)
    used = [find_cause(recording, bad, seed=seed).replays for seed in range(8)]
    middle = sorted(used)[4]
    assert 0.5 * estimate.replays_low <= middle <= 1.6 * estimate.replays_high
    assert max(used) <= estimate.replays_most == 100


def test_the_estimate_speaks_of_calls_tokens_and_money(chain):
    estimate = estimate_cost(chain(8, True), budget=50)
    assert estimate.model_calls_most == 8 * 49
    assert estimate.tokens_most == 100 * estimate.model_calls_most
    low, high, most = estimate.price(per_million_tokens=10)
    assert 0 < low < high < most == pytest.approx(0.392)
    assert "at most 50" in str(estimate) and "tokens" in str(estimate)


def test_without_token_counts_there_is_no_price(client):
    think = fathom_trace(client=client, kind="llm_call")(lambda: "bad")
    estimate = estimate_cost(record(think))
    assert estimate.price(3.0) is None
    assert "tokens" not in str(estimate)
