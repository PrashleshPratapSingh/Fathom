"""The estimates the paper rests on, checked on runs whose true chances are known."""

import random

import pytest

from benchmarks.laws import as_failed_run, ceiling, check, repeat_rate_from_pass, run_square


def test_repeat_rate_from_published_pass_rates():
    # Half of the tasks always succeed, half always fail: a failure always comes back.
    assert repeat_rate_from_pass(0.5, 0.5) == 1
    # Every task succeeds half of the time: a failed run fails again half of the time.
    assert repeat_rate_from_pass(0.5, 0.25) == 0.5
    assert ceiling(0.9, 0.5) == pytest.approx(0.2)
    assert ceiling(0.2, 0.5) == 1


def test_squares_are_estimated_without_bias():
    rng = random.Random(0)
    true = [0.3, 0.8, 1.0]
    total = 0
    for _ in range(20000):
        replays = {k: [int(rng.random() < f) for _ in range(4)] for k, f in zip((0, 2), true)}
        total += sum(run_square({"failed": 1, "replays": replays}))
    assert total / 20000 == pytest.approx(0.5**2 + 0.2**2, abs=0.01)


def make_rows(rng, count, each):
    """Tasks of three steps. Each step breaks the run with a chance that depends on the task."""
    rows = []
    for seed in range(count):
        chances = [rng.choice([0, 0.1, 0.5]) for _ in range(2)] + [rng.choice([0, 1])]
        ahead = [0.0]
        for c in reversed(chances):
            ahead.insert(0, 1 - (1 - c) * (1 - ahead[0]))
        bad, replays = False, {}
        for k, c in enumerate(chances):
            replays[k] = [int(bad or rng.random() < ahead[k]) for _ in range(each)]
            bad = bad or rng.random() < c
        rows.append({"seed": seed, "failed": int(bad), "exact": True, "steps": [["s", "llm_call"]] * 3, "replays": replays})
    return rows


def test_the_two_sides_of_the_law_agree_on_runs_that_follow_it():
    result = check(make_rows(random.Random(3), 3000, 6))
    assert result["blame"][0] == pytest.approx(result["variance"][0], abs=0.03)
    assert result["repeat"][0] == pytest.approx(result["repeat_from_tasks"][0], abs=0.03)
    assert result["blame"][0] == pytest.approx(1 - result["repeat"][0])
    assert result["decisive"][0] <= result["ceiling"][0]
    assert result["failures"] == sum(row["failed"] for row in make_rows(random.Random(3), 3000, 6))


def test_replays_from_the_start_foretell_how_many_runs_fail_unless_errors_were_planted():
    rows = make_rows(random.Random(3), 2000, 6)
    honest = check(rows)
    assert honest["failure_rate"][0] == pytest.approx(honest["failure_rate_from_replays"][0], abs=0.03)
    planted = check([{**row, "failed": 1, "replays": {0: [0] * 6, 1: [0] * 6, 2: [1] * 6}} for row in rows])
    assert planted["failure_rate"][0] == 1
    assert planted["failure_rate_from_replays"][0] == 0


def test_runs_can_be_handed_to_the_search_benchmark():
    row = {"failed": 1, "seed": 1, "steps": [["decide", "llm_call"], ["combine", "processing"], ["decide", "llm_call"]], "replays": {"0": [1, 0], "2": [1, 1]}}
    run = as_failed_run(row)
    assert run["steps"] == [[0, "decide", "llm_call"], [1, "combine", "processing"], [2, "decide", "llm_call"]]
    assert run["replays"] == {"0": [[1, 2, 0], [0, 2, 0]], "2": [[1, 1, 0], [1, 1, 0]]}
    assert run["planted_step"] is None and run["judge"] == []
