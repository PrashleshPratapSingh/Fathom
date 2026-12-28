"""Compare ways to find the step that made an agent run fail.

    python -m benchmarks.compare benchmarks/data/runs.jsonl
    python -m benchmarks.compare unselected --repeats 20

`collect.py` measured, on a real model, how often each failed run fails again when it is redone
from each step. Here every method gets to replay those runs: each replay it asks for is drawn
from the measured ones, with its real cost. "Fathom" is the SDK's own `find_cause`, unchanged.

A blamed step is scored in two ways:

- effect: how much rarer the failure gets when that step is redone than when it is kept and only
  the rest is redone. It needs no opinion about which step "was" wrong.
- planted: for runs where a wrong reply was slipped in at a known step, whether that step is blamed.
"""

import argparse
import json
import random
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from types import SimpleNamespace

from fathom_sdk.cause import find_cause_async
from fathom_sdk.search import fisher_one_sided

DECISIVE = 0.5  # a step whose redo makes at least this difference decided the failure
NO_EFFECT = 0.2  # below this for every step, the right answer is "no single step"


class World:
    """One failed run whose replays are drawn from the measured ones. Counts what a method spends."""

    def __init__(self, row: dict, rng: random.Random):
        self.measured = {int(step): runs for step, runs in row["replays"].items()}
        self.models = sorted(self.measured)
        self.judge = Counter(row["judge"])
        self.steps = [SimpleNamespace(index=i, name=name, kind=kind, error=None) for i, name, kind in row["steps"]]
        self.rng = rng
        self.replays = self.calls = 0

    def fails(self, step: int | None) -> bool:
        """One replay from a step on. Tools repeat themselves, so it is the next model call that counts."""
        following = [m for m in self.models if step is not None and m >= step]
        self.replays += 1
        if not following:
            return True
        failed, calls, _ = self.rng.choice(self.measured[following[0]])
        self.calls += calls
        return bool(failed)

    def rate(self, step: int) -> float:
        return mean(run[0] for run in self.measured[step])

    def next(self, step: int) -> int | None:
        return next((m for m in self.models if m > step), None)

    def effect(self, step: int | None) -> float:
        if step not in self.measured:
            return 0.0
        following = self.next(step)
        return (1.0 if following is None else self.rate(following)) - self.rate(step)


def decisive_step(world: World) -> int | None:
    best = max(world.models, key=world.effect)
    return best if world.effect(best) >= DECISIVE else None


# ── Methods ──


@dataclass
class Answer:
    step: int | None
    proven: bool = False


def first_step(world, rng):
    return Answer(world.models[0])


def last_step(world, rng):
    return Answer(world.models[-1])


def random_step(world, rng):
    return Answer(rng.choice(world.models))


def llm_judge(world, rng):
    """Majority of the judge's votes. It read the whole run; no replays."""
    if not world.judge:
        return Answer(None)
    most = max(world.judge.values())
    return Answer(min(step for step, votes in world.judge.items() if votes == most))


def binary_search(each: int, enough: float):
    """Halve the run: if keeping the first half still leads to enough good outcomes, the mistake is later."""

    def method(world, rng):
        low, high = 0, len(world.models) - 1
        while low < high:
            middle = (low + high + 1) // 2
            good = sum(not world.fails(world.models[middle]) for _ in range(each))
            if good >= max(1, enough * each):
                low = middle
            else:
                high = middle - 1
        return Answer(world.models[low])

    return method


def every_step(each: int, must_be_significant: bool = False):
    """Replay from every step equally often and blame the biggest jump, if it passes the same test as ours."""

    def method(world, rng):
        fails = [sum(world.fails(step) for _ in range(each)) for step in world.models] + [each]
        best = max(range(len(world.models)), key=lambda i: fails[i + 1] - fails[i])
        if must_be_significant and fisher_one_sided(fails[best], each, fails[best + 1], each) > 0.05:
            return Answer(None)
        return Answer(world.models[best])

    return method


def screen_and_bisect(world, rng):
    """The schedule of Shen et al. (arXiv 2610.17633, appendix B, stages 1 to 3), without its judge probes.

    8 replays at every third step, 8 more at each halving of the largest jumps, then 32 on both sides of the answer.
    """
    end = len(world.models)  # keeping everything: the recorded failure
    seen: dict[int, list[bool]] = {}

    def rate(at, replays=8):
        if at == end:
            return 1.0
        outcomes = seen.setdefault(at, [])
        outcomes += [world.fails(world.models[at]) for _ in range(replays - len(outcomes))]
        return mean(outcomes)

    anchors = [*range(0, end, 3), end]
    jumps = sorted(zip(anchors, anchors[1:]), key=lambda ab: rate(ab[0]) - rate(ab[1]))
    resolved = []
    for a, b in jumps[:3]:
        if rate(b) - rate(a) < 0.25:
            continue
        while b - a > 1:
            middle = (a + b) // 2
            a, b = max([(a, middle), (middle, b)], key=lambda ab: rate(ab[1]) - rate(ab[0]))
        resolved.append((rate(b) - rate(a), a, b))
    confirmed = [(rate(b, 32) - rate(a, 32), a) for jump, a, b in sorted(resolved, reverse=True)[:2] if jump >= 0.25]
    jump, best = max(confirmed, default=(0, None))
    return Answer(world.models[best] if jump >= 0.25 else None)


def causal_agent_replay(each: int):
    """The contrastive method of Causal Agent Replay (arXiv 2606.08275), version 0.2.0, with K = `each`.

    It replays from every step K times and names the last step from which the run recovers. "Recovers" means that a
    95% bootstrap interval of the share of failures lies below 1, the outcome of the recorded run. In their code
    (commit db90fa2) that takes 4 good outcomes, for K = 8, 16 and 32 alike.
    """
    enough = 4

    def method(world, rng):
        recovers = [step for step in world.models if sum(not world.fails(step) for _ in range(each)) >= enough]
        return Answer(recovers[-1] if recovers else None)

    return method


def fathom(use_judge: bool):
    def method(world, rng):
        votes = world.judge.total()
        hints = {step: n / votes for step, n in world.judge.items()} if use_judge and votes else None
        cause = _finish(
            find_cause_async(_Recording(world), lambda run: run.result, hints=hints, seed=rng.getrandbits(32))
        )
        return Answer(cause.step.index if cause.step else None, cause.proven)

    return method


class _Recording:
    """What find_cause needs from a recording. The recorded run itself failed."""

    result, error = True, None

    def __init__(self, world):
        self.steps, self.world = world.steps, world

    async def replay_async(self, step, change=None, **options):
        return SimpleNamespace(result=self.world.fails(step), error=None, stopped_at=None, calls=[], changed_inputs=[], from_step=step)


def _finish(coroutine):
    """Run a coroutine that never really waits. Far quicker than starting an event loop each time."""
    try:
        coroutine.send(None)
    except StopIteration as done:
        return done.value
    raise RuntimeError("it waited for something")


METHODS: dict[str, Callable[[World, random.Random], Answer]] = {
    "first step": first_step,
    "last step": last_step,
    "random step": random_step,
    "LLM judge": llm_judge,
    "binary search, any success of 8": binary_search(8, 0),
    "binary search, half of 8": binary_search(8, 0.5),
    "test every step, 8 replays": every_step(8),
    "test every step, 8 replays, may say none": every_step(8, must_be_significant=True),
    "screen, bisect, confirm": screen_and_bisect,
    "Causal Agent Replay, K = 16": causal_agent_replay(16),
    "Causal Agent Replay, K = 8": causal_agent_replay(8),
    "Fathom": fathom(False),
    "Fathom with judge hints": fathom(True),
}


# ── Scores ──


def summarize(rows: list[dict], repeats: int = 100, seed: int = 0, methods: Iterable[str] = METHODS) -> list[dict]:
    """One line per method, averaged over runs, each run searched `repeats` times."""
    lines = []
    for name in methods:
        method = METHODS[name]
        scores = {key: [] for key in ("effect", "decisive", "planted", "no_cause", "proven", "false_proof")}
        replays, calls = [], []
        for number, row in enumerate(rows):
            rng = random.Random(f"{seed} {name} {number}")
            truth = World(row, rng)
            target = decisive_step(truth)
            nothing = max(map(truth.effect, truth.models)) < NO_EFFECT
            answers = []
            for _ in range(repeats):
                world = World(row, rng)
                answers.append(method(world, rng))
                replays.append(world.replays)
                calls.append(world.calls)
            scores["effect"].append(mean(truth.effect(a.step) for a in answers))
            scores["proven"].append(mean(a.proven for a in answers))
            scores["false_proof"].append(mean(a.proven and truth.effect(a.step) <= 0 for a in answers))
            if target is not None:
                scores["decisive"].append(mean(a.step == target for a in answers))
            if row["planted_step"] is not None:
                scores["planted"].append(mean(a.step == row["planted_step"] for a in answers))
            if nothing:
                scores["no_cause"].append(mean(a.step is None for a in answers))
        line = {"method": name, "replays": mean(replays), "calls": mean(calls)}
        for key, values in scores.items():
            line[key] = mean(values) if values else None
            line[f"{key}_ci"] = interval(values)
            line[f"{key}_runs"] = len(values)
        lines.append(line)
    return lines


def interval(values: list[float], draws: int = 2000) -> tuple[float, float] | None:
    """95% bootstrap interval over runs: how much the average depends on which runs we happened to have."""
    if len(values) < 2:
        return None
    rng = random.Random(0)
    means = sorted(mean(rng.choices(values, k=len(values))) for _ in range(draws))
    return means[int(draws * 0.025)], means[int(draws * 0.975)]


def as_markdown(lines: list[dict]) -> str:
    def cell(line, key, percent=True):
        if line[key] is None:
            return "–"
        text = f"{line[key]:.0%}" if percent else f"{line[key]:.2f}"
        if line[f"{key}_ci"]:
            low, high = line[f"{key}_ci"]
            text += f" ({low:.0%}–{high:.0%})" if percent else f" ({low:.2f}–{high:.2f})"
        return text

    any_line = lines[0]
    out = [
        f"| Method | Planted step found (n={any_line['planted_runs']}) | Decisive step found (n={any_line['decisive_runs']}) "
        f"| Says \"no single step\" when there is none (n={any_line['no_cause_runs']}) "
        f"| Effect of blamed step (n={any_line['effect_runs']}) | Replays | Model calls |",
        "|---|---|---|---|---|---|---|",
    ]
    for line in lines:
        out.append(
            f"| {line['method']} | {cell(line, 'planted')} | {cell(line, 'decisive')} | {cell(line, 'no_cause')} "
            f"| {cell(line, 'effect', percent=False)} | {line['replays']:.0f} | {line['calls']:.0f} |"
        )
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", help="a file of collected runs, or a group of accuracy.py such as unselected or made-up")
    parser.add_argument("--repeats", type=int, default=100)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if Path(args.runs).exists():
        rows = [json.loads(line) for line in Path(args.runs).read_text(encoding="utf-8").splitlines()]
    else:
        from benchmarks.accuracy import runs_of

        rows = runs_of(args.runs)
    names = [name for name in METHODS if "judge" not in name.lower() or all(row.get("judge") for row in rows)]
    with ProcessPoolExecutor(max_workers=6) as pool:
        lines = [line for (line,) in pool.map(summarize, *zip(*((rows, args.repeats, 0, (name,)) for name in names)))]
    exact = f", {sum(not row['exact'] for row in rows)} not restored exactly" if all("exact" in row for row in rows) else ""
    print(f"{len(rows)} failed runs{exact}\n")
    print(as_markdown(lines))
    for line in lines:
        if line["method"].startswith("Fathom"):
            print(f"\n{line['method']}: a proof in {line['proven']:.0%} of searches, for a step without effect in {line['false_proof']:.1%}")


if __name__ == "__main__":
    main()
