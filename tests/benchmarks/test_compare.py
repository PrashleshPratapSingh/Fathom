"""The comparison must score methods fairly on runs where the answer is known."""

import random

import pytest

from benchmarks.compare import METHODS, World, decisive_step, summarize


def row(rates, planted=None, judge=(), kind="planted"):
    """A run of model calls at steps 1, 3, 5, ... that fails at these rates when redone from each."""
    steps, replays = [], {}
    for i, rate in enumerate(rates):
        steps += [[2 * i, "tool", "tool_call"], [2 * i + 1, "decide", "llm_call"]]
        fails = round(rate * 20)
        replays[str(2 * i + 1)] = [[int(k < fails), len(rates) - i, 50] for k in range(20)]
    return {"kind": kind, "planted_step": planted, "steps": steps, "judge": list(judge), "replays": replays, "exact": True}


CLEAR = row([0, 0, 0, 1, 1], planted=5, judge=[5, 5, 1])


def test_a_step_is_scored_by_how_much_redoing_it_helps():
    world = World(row([0.1, 0.2, 0.9]), random.Random(0))
    assert world.effect(1) == pytest.approx(0.1)
    assert world.effect(3) == pytest.approx(0.7)
    assert world.effect(5) == pytest.approx(0.1)  # nothing follows it, so keeping it always fails
    assert world.effect(None) == 0
    assert decisive_step(world) == 3


def test_a_run_that_always_fails_again_has_no_decisive_step():
    assert decisive_step(World(row([1, 1, 0.95]), random.Random(0))) is None


@pytest.mark.parametrize("name", [n for n in METHODS if n not in ("first step", "last step", "random step")])
def test_every_real_method_finds_a_clear_cause(name):
    world = World(CLEAR, random.Random(1))
    assert METHODS[name](world, random.Random(1)).step == 5


def test_cost_counts_every_model_call_a_method_made():
    world = World(CLEAR, random.Random(1))
    METHODS["test every step, 8 replays"](world, random.Random(1))
    assert world.calls == 8 * (5 + 4 + 3 + 2 + 1)


def test_replay_search_blames_nothing_when_nothing_helps():
    world = World(row([1, 1, 1, 1]), random.Random(1))
    answer = METHODS["Fathom"](world, random.Random(1))
    assert (answer.step, answer.proven) == (None, False)


def test_summary_reports_each_method_on_the_same_runs():
    table = {line["method"]: line for line in summarize([CLEAR, row([1, 1, 1], kind="natural")], repeats=5)}
    assert table["Fathom"]["planted"] == 1.0
    assert table["Fathom"]["no_cause"] == 1.0
    assert table["last step"]["planted"] == 0.0
    assert table["LLM judge"]["calls"] == 0


def test_screen_and_bisect_checks_its_answer_with_more_replays():
    """Screens every third step, bisects the largest jump, then raises both sides of it to 32 replays."""
    world = World(row([0] * 7 + [1] * 5), random.Random(1))
    assert METHODS["screen, bisect, confirm"](world, random.Random(1)).step == 13
    assert world.replays == 8 * 4 + 8 * 1 + 24 * 2
