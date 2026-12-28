"""The search must find a planted step from noisy pass/fail answers, and know when it has not."""

import random

import pytest

from fathom_sdk.search import Bet, StepSearch, fisher_one_sided, pairs_that_can_prove


def run(search, fail_rate, rng, budget=200, confidence=0.95):
    """Answer the search's questions. `fail_rate(j)` is the chance that a replay from step j fails."""
    probes = 0
    while probes < budget and not search.is_settled(confidence):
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
    for _ in range(40):
        step = rng.randrange(12)
        (found, confidence), _ = run(StepSearch(12), planted(step, redo_fails=0.6, late_luck=0.03), rng)
        sure += confidence >= 0.95
        right += confidence >= 0.95 and found == step
    assert sure >= 28  # in the others the budget ran out first
    assert right / sure >= 0.85


def test_says_no_step_when_nothing_ever_rescues_the_run():
    (found, confidence), _ = run(StepSearch(20), lambda j: 1.0, random.Random(2))
    assert found is None
    assert confidence >= 0.95


def test_a_good_hint_saves_probes_and_a_bad_hint_does_not_mislead():
    def probes_with(hint):
        total = right = 0
        for seed in range(30):
            (found, _), probes = run(StepSearch(24, hints=hint), planted(15, 0.2), random.Random(seed))
            right += found == 15
            total += probes
        assert right >= 27  # it stops at 95% confidence, so a few misses are expected
        return total / 30

    plain, good, bad = probes_with(None), probes_with({15: 1.0}), probes_with({3: 1.0})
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
        for seed in range(25):
            (step, _), probes = run(StepSearch(10, decisive=decisive), rate, random.Random(seed))
            found.append(step)
            total += probes
        return found, total / 25

    luck = 0.09  # the run recovers now and then, wherever it restarts
    hopeful, many = probes_with(0.9, lambda j: 1 - luck)
    doubtful, few = probes_with(0.2, lambda j: 1 - luck)
    assert few < 0.75 * many
    assert doubtful.count(None) >= max(23, hopeful.count(None))
    assert probes_with(0.2, planted(6, 0.1))[0].count(6) >= 23


def test_expectations_are_never_taken_as_certain():
    for decisive in (0.0, 1.0):
        belief = StepSearch(5, decisive=decisive).posterior()
        assert 0 < belief[None] < 1
    assert run(StepSearch(20, decisive=0.0), planted(12, 0.0), random.Random(0))[0][0] == 12


def test_several_probes_at_once_save_rounds_and_cost_few_extra():
    def search_with(together, seed):
        search, rng, rounds = StepSearch(12), random.Random(seed), 0
        while search.best()[1] < 0.95 and rounds < 100:
            for step in search.next_probes(together):
                search.update(step, rng.random() < planted(7, 0.2, 0.05)(step))
            rounds += 1
        return search.best()[0], rounds

    single = [search_with(1, seed) for seed in range(25)]
    several = [search_with(4, seed) for seed in range(25)]
    assert sum(step == 7 for step, _ in several) >= 23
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
    for seed in range(50):
        search, rng = StepSearch(12, decisive=0.15), random.Random(seed)
        for _ in range(100):
            if search.is_settled(0.95):
                break
            step = search.next_probe()
            search.update(step, rng.random() < planted(6, 0.45)(step))
        found += search.best()[0] == 6
    assert found >= 40


def test_a_step_is_named_only_when_it_is_likely_overall():
    search = StepSearch(12, decisive=0.1)
    assert not search.is_settled(0.5)  # nothing was tried yet
    for _ in range(3):
        search.update(0, True)
    assert search.best()[0] is None


def test_a_step_is_found_when_the_run_was_worse_off_before_it():
    """From the start the run always fails. Good luck in steps 0 to 2 gave it a chance, and step 3 threw it away."""
    search = StepSearch(6)
    for step, fails, passes in [(0, 6, 0), (2, 6, 0), (3, 2, 5), (4, 7, 0)]:
        for outcome in [True] * fails + [False] * passes:
            search.update(step, outcome)
    found, confidence = search.best()
    assert found == 3
    assert confidence >= 0.95


def test_a_step_in_a_very_long_run_is_found_by_looking_closer():
    (found, confidence), probes = run(StepSearch(1000), planted(613, 0.1), random.Random(4), budget=60)
    assert found == 613
    assert probes <= 40


def test_blame_is_shared_between_steps_and_adds_up():
    """Steps 2 and 7 each raise the chance of failing by 45 points."""
    rate = lambda j: 0.1 if j <= 2 else 0.55 if j <= 7 else 1.0
    search, rng = StepSearch(10, shared=True), random.Random(0)
    for _ in range(150):
        step = search.widest_gaps()[0]
        search.update(step, rng.random() < rate(step))
    blame = search.blame()
    assert sorted(blame, key=blame.get)[-2:] in ([2, 7], [7, 2])
    assert blame[2] == pytest.approx(0.45, abs=0.2) and blame[7] == pytest.approx(0.45, abs=0.2)
    assert sum(blame.values()) == pytest.approx(0.98 - search.fail_rate(0), abs=0.01)  # 0.98 stands for certain
    assert search.chance_of_jump(2) > 0.7 and search.chance_of_jump(7) > 0.7
    assert search.chance_of_jump(5) < 0.2


@pytest.mark.parametrize("redone, kept", [(0.05, 0.95), (0.3, 0.9), (0.6, 0.7)])
def test_no_bet_gains_on_average_if_the_step_makes_no_difference_or_helps(redone, kept):
    """Checked exactly, for the first bet and for one after some experience."""
    for history in ([], [(False, True), (True, True), (False, False)]):
        for true_kept in (0.0, 0.1, 0.5, 0.9, 1.0):
            for true_redone in (true_kept, (true_kept + 1) / 2, 1.0):  # it fails at least as often when done again
                gain = 0.0
                for a in (True, False):
                    for b in (True, False):
                        bet = Bet(redone, kept)
                        for pair in history:
                            bet.add(*pair)
                        before = bet.money
                        bet.add(a, b)
                        chance = (true_redone if a else 1 - true_redone) * (true_kept if b else 1 - true_kept)
                        gain += chance * bet.money / before
                assert gain <= 1 + 1e-9


def test_a_bet_rarely_proves_what_is_not_there_even_if_it_may_stop_at_any_time():
    rng = random.Random(7)
    false = 0
    for _ in range(4000):
        bet = Bet(0.3, 0.9)
        for _ in range(40):
            bet.add(rng.random() < 0.6, rng.random() < 0.6)
        false += bet.p_value <= 0.04
    assert false / 4000 <= 0.04


def test_a_clear_difference_is_proven_with_few_replays():
    assert pairs_that_can_prove(0.04) == 3
    assert pairs_that_can_prove(0.01) == 4
