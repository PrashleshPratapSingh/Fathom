"""Look at many failed runs at once: can a single step be to blame at all, and which kind of step is?

    survey = survey_failures(recordings, failed)
    print(survey.explanation)
    survey.ceiling(0.5)    # at most this share of the failures was decided by one step
    survey.by_step[0]      # where a new try helps most

Two facts carry this. Let f be the chance that a run fails given what has happened so far. Each
step moves f, and a step is to blame as far as it moved f up. While the agent runs by itself,
f has no tendency to move either way (it is a martingale), and that ties single runs to simple counts:

- Repeat-rate law. If failed runs, started over, fail again with rate R, then at most (1 - R) / x
  of the failures contain a step that raised f by x or more. Failures that come back every time
  have no guilty step to find, however plausible one looks in the trace.
- Blame adds up. Replaying each failed run once before and once after a step, the difference is on
  average the blame of that step. It is never negative on average, it is zero only for a step that
  never mattered in any run, and over all steps it adds up to 1 - R.

Both hold for failures as they came. They do not hold for failures that were picked by hand for
their cause, or produced by planting an error.
"""

import random
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from math import exp, lgamma, log, log1p, sqrt

from fathom_sdk.attempt import attempts
from fathom_sdk.replay import Recording, Replay, ReplayError, Step, run_sync

MODEL_CALLS = ("llm_call", "agent_decision")
_ALPHA = 0.05


@dataclass
class StepBlame:
    """How much one kind of step contributed to the failures."""

    name: str
    blame: float  # how much more often a run fails when this step is kept than when it is done again
    low: float  # the 95% interval
    high: float
    p_value: float  # corrected for the number of steps looked at
    runs: int  # failed runs that have this step

    @property
    def matters(self) -> bool:
        return self.p_value <= _ALPHA


@dataclass
class Survey:
    """What the failures have in common."""

    failures: int
    repeat_rate: float  # share of failed runs that failed again when started over
    by_step: list[StepBlame]  # most to blame first
    recovered: list[int] = field(default_factory=list)  # positions of the runs that did not fail again
    replays: int = 0
    explanation: str = ""

    def ceiling(self, effect: float = 0.5, *, sure: bool = False) -> float:
        """The largest possible share of failures with a step that raised the chance of failing by `effect` or more.

        With `sure`, the limit holds with 95% confidence. Without, it is the best estimate of the limit.
        """
        if not 0 < effect <= 1:
            raise ValueError("effect is a difference between two chances, so it lies between 0 and 1")
        again = round(self.repeat_rate * self.failures)
        rate = _lower_limit(again, self.failures) if sure else self.repeat_rate
        return min(1.0, (1 - rate) / effect)

    @classmethod
    def from_outcomes(cls, repeats: Sequence[bool], blame: dict[str, list[int]]) -> "Survey":
        """From one outcome per failed run, and per step the difference it made in each run."""
        names = list(blame)
        corrected = _holm([sign_flip(blame[name]) for name in names])
        by_step = [StepBlame(name, *_mean_with_limits(blame[name], len(repeats)), p, len(blame[name])) for name, p in zip(names, corrected)]
        survey = cls(
            failures=len(repeats),
            repeat_rate=sum(repeats) / len(repeats),
            by_step=sorted(by_step, key=lambda step: -step.blame),
            recovered=[i for i, again in enumerate(repeats) if not again],
        )
        survey.explanation = _explain(survey)
        return survey


def survey_failures(recordings: Sequence[Recording], failed: Callable[[Recording | Replay], bool], **options) -> Survey:
    """Examine many failed runs together. See `survey_failures_async` for the options."""
    return run_sync(survey_failures_async(recordings, failed, **options))


async def survey_failures_async(
    recordings: Sequence[Recording],
    failed: Callable[[Recording | Replay], bool],
    *,
    steps: bool = True,
    group: Callable[[Recording, Step], str] | None = None,
    parallel: int = 1,
    simulate: dict[str, Callable] | None = None,
    seed: int | None = None,
) -> Survey:
    """Examine many failed runs together, with one replay per model call of each run.

    Args:
        recordings: Failed runs as they came, not chosen by what went wrong in them.
        failed: Tells a bad outcome from a good one, as in `find_cause`. Use `run.args` if the right answer depends on the task.
        steps: False only starts every run over once. That gives the repeat rate and the ceiling, at the lowest cost.
        group: Names the kind of a step, given the recording and the step. It may look at anything that was known
            before the step ran, but not at the step's output: that would blame lucky and unlucky outcomes apart.
        parallel: Replays to run at the same time.
        simulate: Stand-ins for steps that write, by step name.
        seed: Makes Python's `random` repeatable.
    """
    if not recordings:
        raise ValueError("there are no failed runs to examine")
    for position, recording in enumerate(recordings):
        if not failed(recording):
            raise ValueError(f"run {position} did not fail")
        if not recording.steps:
            raise ReplayError(f"run {position} has no traced steps")
    cuts = [_model_calls(recording) if steps else [0] for recording in recordings]
    starts = [(recording, index) for recording, indices in zip(recordings, cuts) for index in indices]
    outcomes = []
    for run, outcome in await attempts(starts, failed, parallel=parallel, simulate=simulate, seeds=random.Random(seed)):
        if outcome is None:
            name = run.stopped_at.name
            raise ReplayError(f"'{name}' writes, so it was not run. Pass simulate={{'{name}': ...}} to say what it would return")
        outcomes.append(int(outcome))

    group = group or _default_group(recordings, cuts)
    repeats, blame, rest = [], {}, iter(outcomes)
    for recording, indices in zip(recordings, cuts):
        fails = [next(rest) for _ in indices] + [1]  # with every step kept, it is the recorded failure
        repeats.append(bool(fails[0]))
        if steps:
            made = Counter()
            for index, redone, kept in zip(indices, fails, fails[1:]):
                made[group(recording, recording.steps[index])] += kept - redone
            for name, difference in made.items():
                blame.setdefault(name, []).append(difference)
    survey = Survey.from_outcomes(repeats, blame)
    survey.replays = len(starts)
    return survey


def _model_calls(recording: Recording) -> list[int]:
    """Where replays start: at every model call, and at the start of the run. What follows a call counts with it."""
    calls = [step for step in recording.steps if step.kind in MODEL_CALLS]
    inner = [c for c in calls if not any(o is not c and o.path[: len(c.path)] == c.path for o in calls)]
    if not inner:
        return [step.index for step in recording.steps if not step.has_children] or [0]
    return sorted({0, *(step.index for step in inner)})


def _default_group(recordings, cuts):
    """The step's name. If runs have several of that name, also what ran before it."""
    repeated = {
        name
        for recording, indices in zip(recordings, cuts)
        for name, times in Counter(recording.steps[i].name for i in indices).items()
        if times > 1
    }

    def group(recording: Recording, step: Step) -> str:
        if step.name not in repeated:
            return step.name
        return f"{step.name} after {recording.steps[step.index - 1].name}" if step.index else f"{step.name} (first)"

    return group


def _explain(survey: Survey) -> str:
    again = survey.failures - len(survey.recovered)
    limit = survey.ceiling(0.5, sure=True)
    text = f"Started over, {again} of {survey.failures} failed runs failed again. "
    if limit < 0.5:
        text += (
            f"So a single step decided at most {limit:.0%} of these failures. For the others, look at the agent's prompt, "
            "model or tools rather than for a bad step. "
        )
    else:
        text += "So single steps may have decided many of these failures. "
    guilty = [step for step in survey.by_step if step.matters]
    if guilty:
        most = guilty[0]
        text += f"The step that matters most is '{most.name}': doing it again saves {most.blame:.0%} of the failures that keeping it does not. "
    elif survey.by_step:
        text += "No kind of step stands out. "
    if survey.recovered and limit >= 0.5:
        text += "Use find_cause on the runs listed in `recovered`."
    return text.strip()


# ── Statistics ──


def sign_flip(differences: Sequence[int]) -> float:
    """Chance of a sum at least this large if every difference were as likely to have the other sign.

    That is the case for a step that never matters: replays from before and after it then follow the same law.
    """
    ways = {0: 1.0}
    for size in (abs(d) for d in differences if d):
        spread = Counter()
        for total, chance in ways.items():
            spread[total + size] += chance / 2
            spread[total - size] += chance / 2
        ways = spread
    return min(1.0, sum(chance for total, chance in ways.items() if total >= sum(differences)))


def _holm(p_values: list[float]) -> list[float]:
    """Correct for looking at several steps, so that a false alarm anywhere happens at most 5% of the time."""
    order = sorted(range(len(p_values)), key=p_values.__getitem__)
    corrected, highest = [0.0] * len(p_values), 0.0
    for rank, i in enumerate(order):
        highest = max(highest, min(1.0, p_values[i] * (len(p_values) - rank)))
        corrected[i] = highest
    return corrected


def _mean_with_limits(differences: list[int], runs: int) -> tuple[float, float, float]:
    """Mean over all runs with its 95% interval, as Agresti and Min (2005) adjust it for matched pairs."""
    total, squares, n = sum(differences), sum(d * d for d in differences), runs + 2
    middle = total / n
    margin = 1.96 * sqrt(max(0.0, (squares + 1) / n - middle**2) / n)
    return total / runs, max(-1.0, middle - margin), min(1.0, middle + margin)


def _lower_limit(successes: int, runs: int) -> float:
    """The lowest rate that makes this many successes still plausible at 5% (Clopper and Pearson)."""
    if successes == 0:
        return 0.0
    low, high = 0.0, 1.0
    for _ in range(50):
        rate = (low + high) / 2
        if _at_least(successes, runs, rate) < _ALPHA:
            low = rate
        else:
            high = rate
    return low


def _at_least(successes: int, runs: int, rate: float) -> float:
    if not 0 < rate < 1:
        return float(rate >= 1)
    return sum(
        exp(lgamma(runs + 1) - lgamma(k + 1) - lgamma(runs - k + 1) + k * log(rate) + (runs - k) * log1p(-rate))
        for k in range(successes, runs + 1)
    )
