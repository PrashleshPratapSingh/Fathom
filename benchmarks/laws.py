"""Check the statements about whole sets of failures, on unselected runs and on published results.

    python -m benchmarks.laws

Part 1 uses `data/natural.jsonl` (see `natural.py`): runs of a real model, each replayed from every
model call. Both sides of every equation are estimated from different replays or different runs.

Part 2 uses `data/tau2_pass_rates.json`: how often agents on frontier models succeed at the same
task once and twice, as published on the tau2-bench leaderboard. That is all the law needs.
"""

import json
import random
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean

from benchmarks.compare import DECISIVE, METHODS, NO_EFFECT, Answer, World, _finish, _Recording, decisive_step
from fathom_sdk.cause import find_cause_async

DATA = Path(__file__).parent / "data"
DRAWS = 1000


# ── The law ──


def ceiling(repeat_rate: float, effect: float) -> float:
    """Largest possible share of failures with a step that raised the chance of failing by `effect` or more."""
    return min(1.0, (1 - repeat_rate) / effect)


def repeat_rate_from_pass(once: float, twice: float) -> float:
    """Chance that a failed run fails again, from the chances that one run and that two runs of a task succeed."""
    return 1 - (once - twice) / (1 - once)


# ── One run ──


def _curve(row) -> list[list[int]]:
    return [outcomes for _, outcomes in sorted(row["replays"].items(), key=lambda item: int(item[0]))]


def run_square(row) -> list[float]:
    """For each model call, the square of what it changed. Noise from having few replays is taken out."""
    points = [(mean(o), mean(o) * (1 - mean(o)) / (len(o) - 1)) for o in _curve(row)] + [(row["failed"], 0.0)]
    return [(b - a) ** 2 - noise_a - noise_b for (a, noise_a), (b, noise_b) in zip(points, points[1:])]


def largest_effect(row) -> float:
    rates = [mean(outcomes) for outcomes in _curve(row)] + [row["failed"]]
    return max(b - a for a, b in zip(rates, rates[1:]))


# ── All runs of one setup ──


def _statistics(rows) -> dict[str, float]:
    bad = [row for row in rows if row["failed"]]
    share = len(bad) / len(rows)
    start = [_curve(row)[0] for row in rows]
    once = mean(mean(o) for o in start)
    both = mean(sum(o) * (sum(o) - 1) / (len(o) * (len(o) - 1)) for o in start)
    repeat = mean(mean(_curve(row)[0]) for row in bad)
    return {
        "failure_rate": share,
        "failure_rate_from_replays": once,
        "repeat": repeat,
        "repeat_from_tasks": both / once if once else 0.0,
        "blame": 1 - repeat,
        "variance": mean(sum(run_square(row)) for row in rows) / share,
        "ceiling": ceiling(repeat, DECISIVE),
        "decisive": mean(largest_effect(row) >= DECISIVE for row in bad),
    }


def check(rows: list[dict]) -> dict:
    """Each statistic as (value, low, high), with a 95% bootstrap interval over tasks."""
    rng, values = random.Random(0), defaultdict(list)
    for _ in range(DRAWS if len(rows) < 1000 else 20):
        sample = rng.choices(rows, k=len(rows))
        if any(row["failed"] for row in sample):
            for key, value in _statistics(sample).items():
                values[key].append(value)
    result = {"runs": len(rows), "failures": sum(row["failed"] for row in rows)}
    for key, value in _statistics(rows).items():
        ordered = sorted(values[key])
        result[key] = value, ordered[int(0.025 * len(ordered))], ordered[int(0.975 * len(ordered))]
    return result


# ── What the law is good for: how a search should start ──


def as_failed_run(row) -> dict:
    """The form that `compare.py` replays: outcome, model calls and tokens of every replay."""
    calls = sorted(map(int, row["replays"]))
    return {
        "steps": [[index, name, kind] for index, (name, kind) in enumerate(row["steps"])],
        "replays": {str(k): [[outcome, len(calls) - n, 0] for outcome in row["replays"][str(k)]] for n, k in enumerate(calls)},
        "planted_step": None,
        "judge": [],
    }


def search_with(decisive: float):
    def method(world, rng):
        cause = _finish(find_cause_async(_Recording(world), lambda run: run.result, decisive=decisive, seed=rng.getrandbits(32)))
        return Answer(cause.step.index if cause.step else None, cause.proven)

    return method


def compare_searches(rows, repeats: int = 20) -> list[dict]:
    """Every method on the failed runs, and Fathom started from what the law allows on the *other* runs."""
    bad = [row for row in rows if row["failed"]]

    def allowed(left_out):
        return ceiling(mean(mean(_curve(row)[0]) for row in bad if row is not left_out), DECISIVE)

    methods = {name: (lambda row, method=METHODS[name]: method) for name in COMPARED}
    methods["Fathom, expecting a guilty step (0.9)"] = lambda row: search_with(0.9)
    methods["Fathom, knowing nothing (0.5)"] = lambda row: search_with(0.5)
    methods["Fathom, starting from the law"] = lambda row: search_with(allowed(row))
    lines = []
    for name, choose in methods.items():
        found, silent, replays = [], [], []
        for number, row in enumerate(bad):
            rng, run, method = random.Random(f"{name} {number}"), as_failed_run(row), choose(row)
            truth = World(run, rng)
            target, nothing = decisive_step(truth), max(map(truth.effect, truth.models)) < NO_EFFECT
            for _ in range(repeats):
                world = World(run, rng)
                answer = method(world, rng)
                replays.append(world.replays)
                if target is not None:
                    found.append(answer.step == target)
                if nothing:
                    silent.append(answer.step is None)
        lines.append({"method": name, "found": found, "silent": silent, "replays": mean(replays), "repeats": repeats})
    return lines


COMPARED = ["binary search, any success of 8", "test every step, 8 replays, may say none", "screen, bisect, confirm"]


# ── Report ──


def report_natural(rows: list[dict]) -> str:
    setups = sorted({row["setup"] for row in rows}, key=[row["setup"] for row in rows].index)
    results = {setup: check([row for row in rows if row["setup"] == setup]) for setup in setups}
    results["all together"] = check(rows)

    def cell(value):
        return f"{value[0]:.0%} ({value[1]:.0%}–{value[2]:.0%})"

    lines = [
        ("Runs, one per task", lambda r: str(r["runs"])),
        ("Failed", lambda r: str(r["failures"])),
        ("Failure rate, counted", lambda r: cell(r["failure_rate"])),
        ("Failure rate, foretold by replays from the start", lambda r: cell(r["failure_rate_from_replays"])),
        ("R: a failed run, started over, fails again", lambda r: cell(r["repeat"])),
        ("R from all tasks, E[p²]/E[p]", lambda r: cell(r["repeat_from_tasks"])),
        ("Total blame of all steps, 1 − R", lambda r: cell(r["blame"])),
        ("Total squared effect over all runs / failure rate", lambda r: cell(r["variance"])),
        ("Law: failures with a decisive step, at most", lambda r: cell(r["ceiling"])),
        ("Measured: failures with a decisive step", lambda r: cell(r["decisive"])),
    ]
    out = ["| | " + " | ".join(results) + " |", "|---" * (len(results) + 1) + "|"]
    return "\n".join(out + [f"| {label} | " + " | ".join(show(r) for r in results.values()) + " |" for label, show in lines])


def report_searches(rows: list[dict]) -> str:
    lines = compare_searches(rows)
    found, silent = (len(lines[0][key]) // lines[0]["repeats"] for key in ("found", "silent"))
    out = [f"| Method | Decisive step found (n={found}) | Says \"no single step\" when there is none (n={silent}) | Replays |", "|---|---|---|---|"]
    show = lambda values: f"{mean(values):.0%}" if values else "–"
    return "\n".join(out + [f"| {l['method']} | {show(l['found'])} | {show(l['silent'])} | {l['replays']:.0f} |" for l in lines])


def report_published(rows: list[dict]) -> str:
    out = ["| Domain | Agent | Succeeds | A failed run fails again | Failures with a decisive step, at most |", "|---|---|---|---|---|"]
    for row in rows:
        once, twice = row["pass_1"] / 100, row["pass_2"] / 100
        repeat = repeat_rate_from_pass(once, twice)
        out.append(f"| {row['domain']} | {row['model']} | {once:.0%} | {repeat:.0%} | {ceiling(repeat, DECISIVE):.0%} |")
    return "\n".join(out)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    rows = [json.loads(line) for line in (DATA / "natural.jsonl").read_text(encoding="utf-8").splitlines()]
    published = json.loads((DATA / "tau2_pass_rates.json").read_text(encoding="utf-8"))
    print("## Unselected runs of a real model\n")
    print(f"{sum(not row['exact'] for row in rows)} of {len(rows)} runs not restored exactly. 95% intervals over tasks.\n")
    print(report_natural(rows))
    print("\n## Searching the failed ones for a decisive step\n")
    print(report_searches(rows))
    print("\n## Published results of agents on frontier models (tau2-bench)\n")
    print(f"Source: {published['source']}, commit {published['commit'][:7]}.\n")
    print(report_published(published["rows"]))


if __name__ == "__main__":
    main()
