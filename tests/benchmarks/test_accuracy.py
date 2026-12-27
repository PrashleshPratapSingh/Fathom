"""The scores say what they claim, on runs whose answer is obvious."""

import pytest

from benchmarks.accuracy import judge_run, runs_of
from benchmarks.simulate import _run


@pytest.mark.parametrize("setting", ["default", "thorough"])
def test_a_clear_step(setting):
    for answer in judge_run(_run([0.0] * 4 + [1.0] * 4), setting, 5, 0):
        assert answer["proven"] and answer["proof_right"] and answer["decisive"] and answer["largest"]
        assert answer["silent"] is None  # there was a step to name


def test_no_step():
    for answer in judge_run(_run([1.0] * 8), "default", 5, 0):
        assert answer["silent"]
        assert answer["proof_right"] is answer["decisive"] is answer["largest"] is None


def test_with_two_decisive_steps_either_counts_as_decisive():
    answers = judge_run(_run([0.0] * 3 + [0.5] * 3 + [1.0] * 3), "default", 20, 0)
    assert sum(a["decisive"] for a in answers) >= 18


def test_every_group_has_runs():
    assert [len(runs_of("made-up", 2)), len(runs_of("stored"))] == [12, 40]
    assert all(row["planted_step"] is None for row in runs_of("unselected"))


def test_unselected_runs_are_split_by_how_well_the_answer_is_known():
    replays = lambda group: {len(outcomes) for row in runs_of(group) for outcomes in row["replays"].values()}
    exact, rough = "unselected, 10 replays a step", "unselected, 4 replays a step"
    assert (replays(exact), replays(rough)) == ({10}, {4})
    assert len(runs_of(exact)) + len(runs_of(rough)) == len(runs_of("unselected"))
