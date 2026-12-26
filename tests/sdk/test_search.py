"""The search must find a planted step from noisy pass/fail answers, and know when it has not."""

import random

import pytest

from fathom_sdk.search import StepSearch, fisher_one_sided


def run(search, fail_rate, rng, budget=200, confidence=0.95):
    """Answer the search's questions. `fail_rate(j)` is the chance that a replay from step j fails."""
    probes = 0
    while probes < budget and search.best()[1] < confidence:
        step = search.next_probe()
        search.update(step, rng.random() < fail_rate(step))
        probes += 1
    return search.best(), probes


def planted(step, redo_fails=0.0, late_luck=0.0):
    return lambda j: redo_fails if j <= step else 1 - late_luck


@pytest.mark.parametrize("step", [0, 1, 31, 62, 63])
def test_finds_any_planted_step_when_answers_are_reliable(step):
    (found, confidence), probes = run(StepSearch(64), planted(step), random.Random(0))
    assert found == step
    assert confidence >= 0.95
    assert probes <= 40  # trying every step 8 times would take 512


def test_is_usually_right_and_honest_when_a_redo_often_repeats_the_mistake():
    rng = random.Random(1)
    right = sure = 0
    for _ in range(150):
        step = rng.randrange(30)
        (found, confidence), _ = run(StepSearch(30), planted(step, redo_fails=0.6, late_luck=0.03), rng)
        sure += confidence >= 0.95
        right += confidence >= 0.95 and found == step
    assert sure >= 135
    assert right / sure >= 0.9


def test_says_no_step_when_nothing_ever_rescues_the_run():
    (found, confidence), _ = run(StepSearch(20), lambda j: 1.0, random.Random(2))
    assert found is None
    assert confidence >= 0.95


def test_a_good_hint_saves_probes_and_a_bad_hint_does_not_mislead():
    def probes_with(hint):
        total = right = 0
        for seed in range(100):
            (found, _), probes = run(StepSearch(64, hints=hint), planted(40, 0.2), random.Random(seed))
            right += found == 40
            total += probes
        assert right >= 90  # it stops at 95% confidence, so a few misses are expected
        return total / 100

    plain, good, bad = probes_with(None), probes_with({40: 1.0}), probes_with({3: 1.0})
    assert good < plain
    assert bad < plain * 1.5


def test_cheap_probes_are_preferred_when_equally_informative():
    late_is_cheap = StepSearch(50, costs=[50 - j for j in range(50)])
    assert late_is_cheap.next_probe() > StepSearch(50).next_probe()


def test_steps_that_cannot_be_probed_are_never_asked_about():
    search = StepSearch(10, allowed=[2, 5, 7])
    rng = random.Random(3)
    asked = set()
    for _ in range(30):
        step = search.next_probe()
        asked.add(step)
        search.update(step, rng.random() < planted(5, 0.3)(step))
    assert asked <= {2, 5, 7}
    assert search.best()[0] == 5


@pytest.mark.parametrize(
    "table, p",
    # Checked by hand: P = C(a+b, a) terms of the hypergeometric distribution.
    [((0, 5, 5, 5), 1 / 252), ((5, 5, 5, 5), 1.0), ((3, 4, 1, 4), None)],
)
def test_exact_test_against_hand_computed_values(table, p):
    fails_before, before, fails_after, after = table
    value = fisher_one_sided(fails_before, before, fails_after, after)
    if p is None:  # more failures before than after can never be evidence
        assert value > 0.9
    else:
        assert value == pytest.approx(p)
