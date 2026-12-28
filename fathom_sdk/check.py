"""Stop a change that makes the agent worse, on every pull request.

Write down once what to check, in a file such as `fathom_checks.py`:

    from fathom_sdk import Check
    from my_agent import agent

    refunds = Check(agent, failed=lambda run: run.result != "refunded", cases="cases/*.json")

Then `fathom check fathom_checks.py --save` measures how often each saved recording fails with the agent of today, and
stores that next to the cases. From then on `fathom check fathom_checks.py` measures again, compares, and fails if the
agent has become worse. In GitHub Actions the result is also shown on the page of the run.

An agent with a language model never does exactly the same twice, so single results say little. The counts of all cases
are compared together, with an exact test: a change that makes no difference is stopped at most 5% of the time.
"""

import json
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from math import comb
from pathlib import Path

from fathom_sdk.attempt import attempts
from fathom_sdk.replay import Recording, Replay, ReplayError, run_sync, why_stopped

_ALPHA = 0.05
BASELINE = "fathom-baseline.json"


@dataclass
class Check:
    """What to measure.

    Args:
        agent: The function that was recorded, as it is now.
        failed: Tells a bad outcome from a good one, as in `find_cause`.
        cases: Recordings saved with `recording.save(path)`: a pattern, from where the file with the checks is. Runs
            that went well are as useful as failed ones, because they show what a change breaks.
        replays: How often each case is run. More make smaller differences visible.
        simulate: Stand-ins for steps that write, by step name.
        parallel: Replays to run at the same time.
    """

    agent: Callable
    failed: Callable[[Recording | Replay], bool]
    cases: str
    replays: int = 10
    simulate: dict[str, Callable] | None = None
    parallel: int = 1

    def measure(self, folder: Path) -> dict[str, tuple[int, int]]:
        """Per case: how often it failed, and how often it was run."""
        paths = [path for path in sorted(folder.glob(self.cases)) if path.name != BASELINE]
        if not paths:
            raise ValueError(f"no saved recordings match {folder / self.cases}")
        return {path.relative_to(folder).as_posix(): (run_sync(self._failures(path)), self.replays) for path in paths}

    async def _failures(self, path: Path) -> int:
        recording = Recording.load(path, self.agent)
        starts = [(recording, 0)] * self.replays
        failures = 0
        for run, outcome in await attempts(starts, self.failed, parallel=self.parallel, simulate=self.simulate, seeds=random.Random()):
            if outcome is None:
                raise ReplayError(f"{path.name}: {why_stopped(run.stopped_at)}")
            failures += outcome
        return failures


@dataclass
class Verdict:
    """The agent before and after a change."""

    before: dict[str, tuple[int, int]]  # per case: (failed, all)
    after: dict[str, tuple[int, int]]
    p_value: float = 1.0
    new: list[str] = field(default_factory=list)  # cases with nothing to compare with

    @property
    def is_worse(self) -> bool:
        return self.p_value <= _ALPHA

    def table(self) -> str:
        """In Markdown."""
        lines = ["| Case | Failed before | Fails now |", "| --- | --- | --- |"]
        for case, now in self.after.items():
            lines.append(f"| {case} | {_rate(self.before[case]) if case in self.before else 'new'} | {_rate(now)} |")
        return "\n".join(lines)

    def summary(self) -> str:
        known = [case for case in self.after if case in self.before]
        if not known:
            return "There is nothing to compare with yet. Run `fathom check ... --save` first and commit the result."
        before, after = (_rate(_total(counts[case] for case in known)) for counts in (self.before, self.after))
        said = f"The cases failed {before} before and {after} now. "
        if self.is_worse:
            return said + f"The agent has become worse (p = {self.p_value:.2g})."
        return said + "That is no sign that the agent has become worse."


def compare(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> Verdict:
    """Has the agent become worse? Exact, over all cases together, each compared only with itself."""
    before, after = ({case: tuple(count) for case, count in counts.items()} for counts in (before, after))
    ways = {0: 1.0}  # chance of each number of failures now, if every failure could as well have come before
    seen = 0
    for case in after.keys() & before.keys():
        (old, old_runs), (now, runs) = before[case], after[case]
        seen += now
        failures, total = old + now, comb(old_runs + runs, old + now)
        chances = {k: comb(runs, k) * comb(old_runs, failures - k) / total for k in range(max(0, failures - old_runs), min(failures, runs) + 1)}
        joined: dict[int, float] = {}
        for sum_so_far, a in ways.items():
            for k, b in chances.items():
                joined[sum_so_far + k] = joined.get(sum_so_far + k, 0.0) + a * b
        ways = joined
    p_value = min(1.0, sum(chance for failures, chance in ways.items() if failures >= seen))
    return Verdict(before, after, p_value, [case for case in after if case not in before])


def _total(counts) -> tuple[int, int]:
    failed, runs = zip(*counts)
    return sum(failed), sum(runs)


def _rate(count) -> str:
    return f"{count[0]} of {count[1]} times"


def load_baseline(folder: Path) -> dict[str, dict]:
    path = folder / BASELINE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_baseline(folder: Path, counts: dict[str, dict]):
    (folder / BASELINE).write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
