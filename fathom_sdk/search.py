"""Find the step that decided a failure, from as few replays as possible, and prove it.

Let f(j) be the chance that the run fails when everything from step j on is done again. A step
is to blame as far as f is higher after it than before it. Each replay is one noisy coin flip
from f(j), and the question is where f jumps.

`StepSearch` treats f as a hidden chain read from the end, where everything is kept and the
recorded failure is certain, back to the first step. From step to step f stays, drifts a little,
or, rarely, jumps. No shape is ruled out: f may fall as well as rise, and may jump twice. Each
next replay is the one that is expected to teach the most per unit of cost.

In a long run, neighbouring steps are looked at together until the replays point at them.

`Bet` is the proof. It compares fresh replays, one pair at a time, and may stop at any moment.
"""

import copy
from collections.abc import Sequence
from functools import lru_cache
from math import comb, exp, log
from operator import mul
from typing import NamedTuple

# f takes one of these values. Never quite 0 or 1, because no number of replays shows that.
_LEVELS = (0.02, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.98)
_FALL = 0.15  # how likely a jump down is compared with one up; bad luck is what failed runs have in common


class _Shape(NamedTuple):
    """What to expect of f. Chosen on made-up runs, see benchmarks/accuracy.py."""

    jump: float  # a change by this much is a jump, less is drift
    drift: float  # chance that a step makes f drift
    again: float  # how likely further jumps are, compared with the first


_ONE_STEP = _Shape(jump=0.3, drift=0.02, again=0.35)
_SHARED = _Shape(jump=0.2, drift=0.01, again=1.0)

_DECISIVE = 0.5  # prior chance that f jumps at all, if nothing is known about the agent
_DOUBT = 0.1  # and how far from certain any such expectation stays
_HINT_TRUST = 0.5  # how much of the prior a hint may move; the rest stays spread evenly
_NONE_NEEDS = 5  # "no single step" ends the search for good, so it must be this many times surer, unless it was expected

_FIRST_CUTS = 16  # places a long run is looked at first
_NEGLIGIBLE = 0.003  # hypotheses less likely than this do not influence what is tried next
_LOOK_CLOSER = 0.1  # chance, or blame, at which a stretch of steps is cut in two


class StepSearch:
    """Bayesian search for the decisive step among `steps` steps.

    Args:
        steps: Number of recorded steps.
        costs: Cost of a replay from each step. Equal by default.
        hints: Suspicion per step, from a judge for example. Never excludes other steps.
        allowed: Steps that may be decisive and may be replayed from. All by default.
        decisive: Chance that a single step decides at all, before any replay.
        shared: Expect several steps to share the blame, each with a smaller part.
    """

    def __init__(
        self, steps: int, costs=None, hints: dict[int, float] | None = None, allowed=None, decisive: float = _DECISIVE, shared: bool = False
    ):
        self._shape = _SHARED if shared else _ONE_STEP
        self.allowed = sorted(allowed) if allowed is not None else list(range(steps))
        self.costs = [float(costs[j]) if costs else 1.0 for j in self.allowed]
        n = len(self.allowed)
        total = sum(hints.get(j, 0.0) for j in self.allowed) if hints else 0.0
        decisive = min(max(decisive, _DOUBT), 1 - _DOUBT)
        self._odds_against = (1 - decisive) / decisive
        self._calm = log(1 - decisive)
        self._share = [(1 - _HINT_TRUST) / n + _HINT_TRUST * hints.get(j, 0.0) / total if total else 1 / n for j in self.allowed]
        # Keeping every step gives the recorded failure. If the steps end before the run does, little is known.
        self._end = _LEVELS if self.allowed[-1] < steps - 1 else [0.0] * (len(_LEVELS) - 1) + [1.0]
        self._failed, self._passed = [0] * n, [0] * n
        self._cuts = sorted({i * n // _FIRST_CUTS for i in range(_FIRST_CUTS)}) if n > 1.5 * _FIRST_CUTS else list(range(n))
        self._refresh()

    def update(self, step: int, failed: bool):
        """Record the outcome of one replay that started at `step`."""
        at = self.allowed.index(step)
        (self._failed if failed else self._passed)[at] += 1
        if at not in self._cuts:
            self._cuts = sorted([*self._cuts, at])
        self._refresh()

    def best(self) -> tuple[int | None, float]:
        """The most likely decisive step (None for "no single step") and its probability."""
        i = max(range(len(self._posterior)), key=self._posterior.__getitem__)
        return (self.allowed[i - 1] if i else None), self._posterior[i]

    def is_settled(self, confidence: float) -> bool:
        """Whether the search may stop.

        For a step, it must be this likely overall. For "no single step", the replays themselves must also speak
        against every step, and more strongly. Otherwise a low expectation would become its own proof, and
        most of the rare guilty steps would be missed.
        """
        step, sure = self.best()
        if sure < confidence or not sum(self._failed) + sum(self._passed):
            return False
        surer = max(1.0, _NONE_NEEDS / max(1.0, self._odds_against))
        return step is not None or (1 - sure) / sure * self._odds_against <= (1 - confidence) / surer

    def posterior(self) -> dict[int | None, float]:
        return dict(zip([None, *self.allowed], self._posterior))

    def rates(self, step: int) -> tuple[float, float]:
        """Expected failure rates if `step` decides: when it is done again, and when it is kept."""
        return self._chain.around[self._block(step)]

    def blame(self) -> dict[int, float]:
        """How much each step raised the chance of failing, as far as the replays tell. They add up to 1 - f(first step)."""
        shares = {}
        for (first, last), rise in zip(self._blocks(), self._chain.rises):
            shares.update({self.allowed[i]: rise / (last - first) for i in range(first, last)})
        return shares

    def chance_of_jump(self, step: int) -> float:
        """How likely it is that f jumps up at `step`, by 0.3 or more, or 0.2 if the blame is shared, whatever happens at other steps."""
        first, last = self._blocks()[self._block(step)]
        return self._chain.jumps[self._block(step)] / (last - first)

    def next_probe(self) -> int:
        """The step whose replay is expected to reduce the uncertainty about the decisive step most, per unit of cost."""
        chain = self._chain

        def value(j):
            total = sum(p for p, _ in chain.views)
            chance = sum(p * fails[j] for p, fails in chain.views) / total
            return _entropy(chance) - sum(p * _entropy(fails[j]) for p, fails in chain.views) / total

        return self.allowed[max(self._cuts, key=lambda at: value(self._cuts.index(at)) / self.costs[at])]

    def next_probes(self, count: int) -> list[int]:
        """Several probes to run at the same time, each chosen as if the ones before it went as expected."""
        ahead, probes = self, []
        while True:
            step = ahead.next_probe()
            probes.append(step)
            if len(probes) == count:
                return probes
            if ahead is self:
                ahead = copy.copy(self)
                ahead._failed, ahead._passed = list(self._failed), list(self._passed)
            ahead.update(step, ahead.fail_rate(step) >= 0.5)

    def fail_rate(self, step: int) -> float:
        """The chance that a replay from `step` fails, given all replays so far."""
        j = self._block(step)
        return sum(p * fails[j] for p, fails in self._chain.views) / sum(p for p, _ in self._chain.views)

    def widest_gaps(self, count: int = 1) -> list[int]:
        """The steps where f is known least: replays from there teach most about f as a whole, not only its largest jump."""
        value = {at: spread / self.costs[at] for at, spread in zip(self._cuts, self._chain.spread)}
        ranked = sorted(self._cuts, key=value.get, reverse=True)
        return [self.allowed[ranked[i % len(ranked)]] for i in range(count)]

    def _block(self, step: int) -> int:
        at = self.allowed.index(step)
        return sum(cut <= at for cut in self._cuts) - 1

    def _blocks(self) -> list[tuple[int, int]]:
        return list(zip(self._cuts, [*self._cuts[1:], len(self.allowed)]))

    def _refresh(self):
        while True:
            blocks = self._blocks()
            shares = [sum(self._share[a:b]) for a, b in blocks]
            self._chain = chain = _Chain(
                [_likelihood(self._failed[a], self._passed[a]) for a, _ in blocks],
                [1 - exp(self._calm * share) for share in shares],
                [b - a for a, b in blocks],
                self._end,
                self._shape,
            )
            wide = [
                (a + b) // 2
                for (a, b), p, rise in zip(blocks, chain.chances[1:], chain.rises)
                if b - a > 1 and max(p, rise) >= _LOOK_CLOSER and any(self._failed) | any(self._passed)
            ]
            if not wide:
                break
            self._cuts = sorted({*self._cuts, *wide})
        self._posterior = [chain.chances[0]]
        for (a, b), share, p in zip(blocks, shares, chain.chances[1:]):
            self._posterior += [p * self._share[i] / share for i in range(a, b)]


class _Chain:
    """Exact inference about f, given the replays.

    There is one hypothesis for "no jump up or down anywhere" and one per place for "the last jump is here".
    `chances` has them in this order; the other lists have one entry per place.
    """

    def __init__(self, seen: list[list[float]], jump: list[float], sizes: list[int], end: Sequence[float], shape: _Shape):
        n = len(seen)
        calm, calm_t, leap, leap_t, free, free_t = zip(*(_moves(p, size, shape) for p, size in zip(jump, sizes)))
        ends, ends_log = self._from_end(calm, seen, end)
        free_ends, _ = self._from_end(free, seen, end)
        starts, starts_log = self._from_start(free_t, seen)
        calm_starts, _ = self._from_start(calm_t, seen)

        def rate(weights):
            return _dot(weights, _LEVELS) / sum(weights)

        befores = [list(map(mul, (_dot(row, ends[k + 1]) for row in leap[k]), seen[k])) for k in range(n)]
        scores = [ends_log[0], *(ends_log[k + 1] + starts_log[k] + log(_dot(befores[k], starts[k])) for k in range(n))]
        top = max(scores)
        weights = [exp(score - top) for score in scores]
        self.chances = [w / sum(weights) for w in weights]

        def after(k):
            """How likely each level right after the jump at k is, given the replays up to it."""
            left = list(map(mul, starts[k], seen[k]))
            return [_dot(row, left) for row in leap_t[k]]

        self.around = [(rate(list(map(mul, befores[k], starts[k]))), rate(list(map(mul, after(k), ends[k + 1])))) for k in range(n)]
        self.views = []  # per hypothesis that still counts: its chance, and the chance that a replay from each place fails
        if self.chances[0] >= _NEGLIGIBLE:
            self.views.append((self.chances[0], [rate(list(map(mul, ends[j], calm_starts[j]))) for j in range(n)]))
        for k in range(n):
            if self.chances[k + 1] < _NEGLIGIBLE:
                continue
            fails, v = [0.0] * n, befores[k]
            fails[k] = self.around[k][0]
            for j in range(k - 1, -1, -1):
                v = _scaled(list(map(mul, (_dot(row, v) for row in free[j]), seen[j])))[0]
                fails[j] = rate(list(map(mul, v, starts[j])))
            v = after(k)
            for j in range(k + 1, n):
                fails[j] = rate(list(map(mul, v, ends[j])))
                if j < n - 1:
                    left = list(map(mul, v, seen[j]))
                    v = _scaled([_dot(row, left) for row in calm_t[j]])[0]
            self.views.append((self.chances[k + 1], fails))

        # The same without asking which jump is the last one: how f moves at each place.
        self.rises, self.jumps, self.spread = [], [], []
        for j in range(n):
            redone, kept = list(map(mul, starts[j], seen[j])), free_ends[j + 1]
            here = list(map(mul, redone, (_dot(row, kept) for row in free[j])))
            total = sum(here)
            middle = _dot(here, _LEVELS) / total
            weighted = list(map(mul, kept, _LEVELS))
            self.rises.append(_dot(redone, [_dot(row, weighted) for row in free[j]]) / total - middle)
            up = _dot(redone, [_dot(row[a:], kept[a:]) for a, row in enumerate(_tables(shape.jump)[1])])
            self.jumps.append(jump[j] * shape.again * up / total)
            self.spread.append(sum(p * (level - middle) ** 2 for p, level in zip(here, _LEVELS)) / total)

    @staticmethod
    def _from_end(moves, seen, end):
        """For each place, how likely each level there is given everything from there on, and the log of the scale."""
        v, scale = _scaled(list(end))[0], 0.0
        found, logs = [v], [0.0]
        for move, weights in zip(reversed(moves), reversed(seen)):
            v, size = _scaled(list(map(mul, (_dot(row, v) for row in move), weights)))
            scale += log(size)
            found.append(v)
            logs.append(scale)
        return found[::-1], logs[::-1]

    @staticmethod
    def _from_start(moves_t, seen):
        """For each place, how likely the replays from before it are, for each level it may have."""
        v, scale = [1.0] * len(_LEVELS), 0.0
        found, logs = [v], [0.0]
        for move, weights in zip(moves_t, seen):
            before = list(map(mul, v, weights))
            v, size = _scaled([_dot(row, before) for row in move])
            scale += log(size)
            found.append(v)
            logs.append(scale)
        return found, logs


class Bet:
    """Proof that keeping a step fails more often than doing it again, on fresh replays that come in pairs.

    Start with 1 and bet on every pair that the kept one fails and the redone one does not. If the step makes no
    difference, or helps, no way of betting has an expected gain (each factor below is at most 1 on average). So the
    money ever reaches 1/alpha with chance at most alpha, by Ville's inequality, however long one goes on and whenever
    one stops. If the step does decide, the money grows quickly.

    Args:
        redone, kept: The failure rates to expect. Bad guesses cost replays and never make a false proof likelier.
    """

    _TRUST = 4  # the expectation counts like this many replays on each side

    def __init__(self, redone: float, kept: float):
        self._before = [self._TRUST * redone, self._TRUST * (1 - redone)]
        self._after = [self._TRUST * kept, self._TRUST * (1 - kept)]
        self.money = self.most = 1.0

    def add(self, redone_failed: bool, kept_failed: bool):
        redone, kept = self._rates()
        if kept > redone:
            even = (redone + kept) / 2
            self.money *= redone / even if redone_failed else (1 - redone) / (1 - even)
            self.money *= kept / even if kept_failed else (1 - kept) / (1 - even)
            self.most = max(self.most, self.money)
        self._before[not redone_failed] += 1
        self._after[not kept_failed] += 1

    @property
    def p_value(self) -> float:
        return min(1.0, 1 / self.most)

    @property
    def is_hopeless(self) -> bool:
        redone, kept = self._rates()
        return kept <= redone or self.money < 0.1

    def _rates(self):
        return [min(max(fails / (fails + passes), 0.03), 0.97) for fails, passes in (self._before, self._after)]


def pairs_that_can_prove(alpha: float) -> int:
    """Fewest pairs of replays with which a proof is possible at all."""
    bet, pairs = Bet(0.0, 1.0), 0
    while bet.p_value > alpha:
        bet.add(False, True)
        pairs += 1
    return pairs


def fisher_one_sided(fails_before: int, before: int, fails_after: int, after: int) -> float:
    """Chance of seeing at least this many more failures after than before if there were no difference."""
    fails = fails_before + fails_after
    ways = comb(before + after, fails)
    most = min(fails, after)
    return sum(comb(after, k) * comb(before, fails - k) for k in range(fails_after, most + 1)) / ways


def _dot(a, b) -> float:
    return sum(map(mul, a, b))


def _scaled(v: list[float]) -> tuple[list[float], float]:
    size = max(v)
    return [x / size for x in v], size


def _likelihood(failed: int, passed: int) -> list[float]:
    logs = [failed * log(level) + passed * log(1 - level) for level in _LEVELS]
    top = max(logs)
    return [exp(x - top) for x in logs]


def _entropy(p: float) -> float:
    return 0.0 if p <= 0 or p >= 1 else -p * log(p) - (1 - p) * log(1 - p)


# Moves of f, as [level when the step is done again][level when it is kept]: how likely the first is, given the second.


@lru_cache(maxsize=1024)
def _moves(jump: float, size: int, shape: _Shape) -> tuple:
    """What one place can do to f, each also with rows and columns exchanged: no jump, a jump, and either of them."""
    levels = range(len(_LEVELS))
    near, far = _tables(shape.jump)
    drift = 1 - (1 - shape.drift) ** size
    stay = [[(1 - drift) * (a == b) + drift * near[a][b] for b in levels] for a in levels]
    calm = [[(1 - jump) * x for x in row] for row in stay]
    leap = [[jump * x for x in row] for row in far]
    again = jump * shape.again  # before the last jump there may be another
    free = [[(1 - again) * x + again * y for x, y in zip(*rows)] for rows in zip(stay, far)]
    return tuple(m for table in (calm, leap, free) for m in (table, list(zip(*table))))


def _by_column(weight) -> list[list[float]]:
    table = [[weight(redone, kept) for kept in _LEVELS] for redone in _LEVELS]
    totals = [sum(column) for column in zip(*table)]
    return [[w / total if total else 0.0 for w, total in zip(row, totals)] for row in table]


@lru_cache
def _tables(jump: float) -> tuple[list, list]:
    """Where f comes from if it drifts, and if it jumps."""

    def is_jump(redone, kept):
        return abs(kept - redone) >= jump - 1e-9

    near = _by_column(lambda redone, kept: float(redone != kept and not is_jump(redone, kept)))
    # A jump up may start anywhere below, more often far below: a step that decides is usually worth doing again.
    far = _by_column(lambda redone, kept: is_jump(redone, kept) * (2 * (1 - redone) + 0.1 if redone < kept else _FALL))
    return near, far
