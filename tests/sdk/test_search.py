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


def test_a_low_expectation_ends_a_hopeless_search_early_but_still_finds_a_real_step():
    def probes_with(decisive, rate):
        found, total = [], 0
        for seed in range(60):
            (step, _), probes = run(StepSearch(20, decisive=decisive), rate, random.Random(seed))
            found.append(step)
            total += probes
        return found, total / 60

    luck = 0.09  # the run recovers now and then, wherever it restarts
    hopeful, many = probes_with(0.9, lambda j: 1 - luck)
    doubtful, few = probes_with(0.2, lambda j: 1 - luck)
    assert few < many / 2
    assert doubtful.count(None) >= max(57, hopeful.count(None))
    assert probes_with(0.2, planted(12, 0.1))[0].count(12) >= 56


def test_expectations_are_never_taken_as_certain():
    for decisive in (0.0, 1.0):
        belief = StepSearch(5, decisive=decisive).posterior()
        assert 0 < belief[None] < 1
    assert run(StepSearch(20, decisive=0.0), planted(12, 0.0), random.Random(0))[0][0] == 12


def test_several_probes_at_once_save_rounds_and_cost_few_extra():
    def search_with(together, seed):
        search, rng, rounds = StepSearch(30), random.Random(seed), 0
        while search.best()[1] < 0.95 and rounds < 100:
            for step in search.next_probes(together):
                search.update(step, rng.random() < planted(17, 0.2, 0.05)(step))
            rounds += 1
        return search.best()[0], rounds

    single = [search_with(1, seed) for seed in range(60)]
    several = [search_with(4, seed) for seed in range(60)]
    assert sum(step == 17 for step, _ in several) >= 54
    single_rounds, several_rounds = (sum(rounds for _, rounds in runs) for runs in (single, several))
    assert several_rounds < single_rounds / 2
    assert 4 * several_rounds < 1.6 * single_rounds


def test_planning_ahead_teaches_nothing():
    search = StepSearch(64)
    before = search.posterior()
    assert search.next_probes(4)[0] == search.next_probe()
    assert search.posterior() == before


def test_no_step_is_concluded_from_evidence_and_not_from_a_low_expectation():
    """Where guilty steps are rare, being 95% sure that there is none would still miss many of them."""
    found = 0
    for seed in range(100):
        search, rng = StepSearch(12, decisive=0.15), random.Random(seed)
        for _ in range(100):
            if search.is_settled(0.95):
                break
            step = search.next_probe()
            search.update(step, rng.random() < planted(6, 0.45)(step))
        found += search.best()[0] == 6
    assert found >= 80


def test_a_step_is_named_only_when_it_is_likely_overall():
    search = StepSearch(12, decisive=0.1)
    assert not search.is_settled(0.5)  # nothing was tried yet
    for _ in range(3):
        search.update(0, True)
    assert search.best()[0] is None
