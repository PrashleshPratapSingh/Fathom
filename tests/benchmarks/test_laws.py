"""The estimates the paper rests on, checked on runs whose true chances are known."""

import random
from fractions import Fraction

import pytest

from benchmarks.laws import as_failed_run, blame_by_step, ceiling, check, compare_searches, repeat_rate_from_pass, run_square, survey_quality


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


# ── The theorems themselves, in exact arithmetic on small random agents ──


def random_agent(rng, depth):
    """A tree: each step picks a branch by chance, and each leaf is a failure (1) or not (0)."""
    if depth == 0:
        return Fraction(rng.randint(0, 1))
    weights = [rng.randint(1, 9) for _ in range(rng.choice([1, 2, 2, 3]))]
    return [(Fraction(w, sum(weights)), random_agent(rng, depth - 1)) for w in weights]


def chance(agent):
    return agent if isinstance(agent, Fraction) else sum(p * chance(rest) for p, rest in agent)


def runs_of(agent, p=Fraction(1), seen=()):
    """Every possible run: its probability, and the chance of failing before each step and at the end."""
    seen = (*seen, chance(agent))
    if isinstance(agent, Fraction):
        yield p, seen
    else:
        for q, rest in agent:
            yield from runs_of(rest, p * q, seen)


@pytest.mark.parametrize("seed", range(120))
def test_the_theorems_hold_exactly(seed):
    rng = random.Random(seed)
    depth, tasks = rng.randint(2, 5), rng.randint(1, 4)
    runs = [(p / tasks, f) for _ in range(tasks) for p, f in runs_of(random_agent(rng, depth))]
    fails = sum(p * f[-1] for p, f in runs)
    if not fails:
        return
    repeat = sum(p * f[-1] * f[0] for p, f in runs) / fails
    assert repeat == sum(p * f[0] ** 2 for p, f in runs) / fails  # R = E[p^2] / E[p]
    total = 0
    for k in range(depth):
        blame = sum(p * f[-1] * (f[k + 1] - f[k]) for p, f in runs) / fails
        assert blame == sum(p * (f[k + 1] - f[k]) ** 2 for p, f in runs) / fails
        total += blame
    assert total == 1 - repeat
    for effect in (Fraction(1, 5), Fraction(1, 2), Fraction(4, 5)):
        share = sum(p * f[-1] for p, f in runs if max(b - a for a, b in zip(f, f[1:])) >= effect) / fails
        assert share <= (1 - repeat) / effect


@pytest.mark.parametrize("repeat, effect", [(0.9, 0.5), (0.8, 0.3), (0.6, 0.8)])
def test_no_smaller_limit_follows_from_the_repeat_rate(repeat, effect):
    """Some tasks always fail. In the others a run fails with chance 1 - effect, and then one step did it all."""
    lucky = (1 - repeat) / effect  # share of the failures that come from the second kind of task
    assert lucky * (1 - effect) + (1 - lucky) == pytest.approx(repeat)
    assert lucky == pytest.approx(ceiling(repeat, effect))


def test_the_survey_keeps_its_promises():
    result = survey_quality(rounds=240)
    assert result["interval_covers"] >= 0.9
    assert result["false_alarm"] <= 0.05
    assert result["limit_too_low"] <= 0.08


def test_steps_are_grouped_like_in_the_survey():
    row = {"failed": 1, "steps": [["decide", "llm_call"], ["look", "retrieval"], ["decide", "llm_call"]], "replays": {"0": [0, 0], "2": [1, 0]}}
    assert blame_by_step([row]) == {"decide (first)": [0.5], "decide after look": [0.5]}


def test_naming_either_of_two_equally_guilty_steps_counts_as_found():
    row = {"failed": 1, "steps": [["decide", "llm_call"]] * 3, "replays": {"0": [0] * 10, "1": [0, 1] * 5, "2": [1] * 10}}
    for line in compare_searches([row, dict(row)], repeats=20):
        assert sum(line["found"]) >= 34, line["method"]
