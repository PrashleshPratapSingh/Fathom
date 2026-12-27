"""Find the step that decided a failure, from as few replays as possible.

Let f(j) be the chance that the run fails when everything from step j on is done again.
Redoing the decisive step, or anything before it, gives the run a new chance. Redoing
only what comes after it does not. So f jumps up right after the decisive step, and the
question is where, given that each replay is one noisy coin flip from f(j).

`StepSearch` keeps a probability for every step (and for "no step"). The two failure
rates, before and after the jump, are unknown and integrated out. Each next replay is
the one that is expected to teach the most per unit of cost.
"""

import copy
from math import comb, exp, lgamma, log

# Beta priors on the failure rate. Redoing the decisive step may help a little or a lot,
# but must help: the density falls to zero at "always fails again". Without that, "no step"
# could never be told apart from a step whose redo never works.
# After it, failure is expected, though a later step can still save the run by luck.
_REDO = (1.0, 2.0)
_LATE = (9.0, 1.0)
_UNKNOWN = (1.0, 1.0)  # if the steps end before the run does, nothing is known about the rate after the jump
_DECISIVE = 0.5  # prior chance that a single step decides, if nothing is known about the agent
_DOUBT = 0.1  # and how far from certain any such expectation stays
_HINT_TRUST = 0.5  # how much of the prior a hint may move; the rest stays spread evenly


class StepSearch:
    """Bayesian search for the decisive step among `steps` steps.

    Args:
        steps: Number of recorded steps.
        costs: Cost of a replay from each step. Equal by default.
        hints: Suspicion per step, from a judge for example. Never excludes other steps.
        allowed: Steps that may be decisive and may be replayed from. All by default.
        decisive: Chance that a single step decides at all, before any replay.
    """

    def __init__(self, steps: int, costs=None, hints: dict[int, float] | None = None, allowed=None, decisive: float = _DECISIVE):
        self._late = _UNKNOWN if allowed is not None and max(allowed) < steps - 1 else _LATE
        self.allowed = sorted(allowed) if allowed is not None else list(range(steps))
        self.costs = [float(costs[j]) if costs else 1.0 for j in self.allowed]
        n = len(self.allowed)
        total = sum(hints.get(j, 0.0) for j in self.allowed) if hints else 0.0
        decisive = min(max(decisive, _DOUBT), 1 - _DOUBT)
        self._odds_against = (1 - decisive) / decisive
        prior = [
            decisive * ((1 - _HINT_TRUST) / n + _HINT_TRUST * hints.get(j, 0.0) / total if total else 1 / n)
            for j in self.allowed
        ]
        self._log_prior = [log(1 - decisive)] + [log(p) for p in prior]
        self._failed, self._passed = [0] * n, [0] * n
        self._refresh()

    def update(self, step: int, failed: bool):
        """Record the outcome of one replay that started at `step`."""
        (self._failed if failed else self._passed)[self.allowed.index(step)] += 1
        self._refresh()

    def best(self) -> tuple[int | None, float]:
        """The most likely decisive step (None for "no single step") and its probability."""
        i = max(range(len(self._posterior)), key=self._posterior.__getitem__)
        return (self.allowed[i - 1] if i else None), self._posterior[i]

    def is_settled(self, confidence: float) -> bool:
        """Whether the search may stop.

        For a step, it must be this likely overall. For "no single step", the replays themselves must also speak
        against every step by the same margin. Otherwise a low expectation would become its own proof, and
        most of the rare guilty steps would be missed.
        """
        step, sure = self.best()
        if sure < confidence or not sum(self._failed) + sum(self._passed):
            return False
        return step is not None or (1 - sure) / sure * self._odds_against <= 1 - confidence

    def posterior(self) -> dict[int | None, float]:
        return dict(zip([None, *self.allowed], self._posterior))

    def rates(self, step: int) -> tuple[float, float]:
        """Expected failure rates if `step` decides: when it is done again, and when it is kept."""
        return self._rates[self.allowed.index(step) + 1]

    def next_probe(self) -> int:
        """The step whose replay is expected to reduce the uncertainty most per unit of cost."""
        # Hypothesis i says the i-th allowed step decides; i = 0 says none does.
        # A probe at position j is "redo" under hypotheses i > j and "late" under the others.
        n = len(self.allowed)
        late_p = late_h = 0.0
        redo_p = sum(p * r for p, (r, _) in zip(self._posterior, self._rates))
        redo_h = sum(p * _entropy(r) for p, (r, _) in zip(self._posterior, self._rates))
        best, best_value = 0, -1.0
        for j in range(n):
            p, (redo, late) = self._posterior[j], self._rates[j]
            redo_p -= p * redo
            redo_h -= p * _entropy(redo)
            late_p += p * late
            late_h += p * _entropy(late)
            gain = _entropy(late_p + redo_p) - late_h - redo_h
            if gain / self.costs[j] > best_value:
                best, best_value = j, gain / self.costs[j]
        return self.allowed[best]

    def next_probes(self, count: int) -> list[int]:
        """Several probes to run at the same time, each chosen as if the ones before it went as expected."""
        ahead, probes = copy.deepcopy(self), []
        for _ in range(count):
            step = ahead.next_probe()
            i = ahead.allowed.index(step)
            chance = sum(p * (late if h <= i else redo) for h, (p, (redo, late)) in enumerate(zip(ahead._posterior, ahead._rates)))
            ahead.update(step, chance >= 0.5)
            probes.append(step)
        return probes

    def _refresh(self):
        total_failed, total_passed = sum(self._failed), sum(self._passed)
        failed = passed = 0  # replays that count as "redo" under the current hypothesis
        scores, self._rates = [], []
        for i in range(len(self.allowed) + 1):
            if i:
                failed += self._failed[i - 1]
                passed += self._passed[i - 1]
            a, b = _REDO[0] + failed, _REDO[1] + passed
            c, d = self._late[0] + total_failed - failed, self._late[1] + total_passed - passed
            scores.append(self._log_prior[i] + _log_beta(a, b) - _log_beta(*_REDO) + _log_beta(c, d) - _log_beta(*self._late))
            self._rates.append((a / (a + b), c / (c + d)))
        self._posterior = _normalize(scores)


def fisher_one_sided(fails_before: int, before: int, fails_after: int, after: int) -> float:
    """Chance of seeing at least this many more failures after than before if there were no difference."""
    fails = fails_before + fails_after
    ways = comb(before + after, fails)
    most = min(fails, after)
    return sum(comb(after, k) * comb(before, fails - k) for k in range(fails_after, most + 1)) / ways


def replays_that_can_prove(alpha: float) -> int:
    """Fewest replays per side with which a proof is possible at all."""
    each = 1
    while fisher_one_sided(0, each, each, each) > alpha:
        each += 1
    return each


def replays_for_proof(redone: float, kept: float, alpha: float, most: int, power: float = 0.9) -> int:
    """Fewest replays per side that prove a true difference with chance `power`, or `most`."""
    for each in range(3, most):
        after = [comb(each, k) * kept**k * (1 - kept) ** (each - k) for k in range(each + 1)]
        before = [comb(each, k) * redone**k * (1 - redone) ** (each - k) for k in range(each + 1)]
        proves = sum(
            before[i] * after[j]
            for j in range(each + 1)
            for i in range(j)
            if fisher_one_sided(i, each, j, each) <= alpha
        )
        if proves >= power:
            return each
    return most


def _log_beta(a: float, b: float) -> float:
    return lgamma(a) + lgamma(b) - lgamma(a + b)


def _entropy(p: float) -> float:
    return 0.0 if p <= 0 or p >= 1 else -p * log(p) - (1 - p) * log(1 - p)


def _normalize(scores: list[float]) -> list[float]:
    top = max(scores)
    weights = [exp(s - top) for s in scores]
    total = sum(weights)
    return [w / total for w in weights]
