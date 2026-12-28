"""Check the statements about whole sets of failures, on unselected runs and on published results.

    python -m benchmarks.laws

Part 1 uses `data/natural.jsonl` (see `natural.py`): runs of a real model, each replayed from every
model call. Both sides of every equation are estimated from different replays or different runs.

Part 2 compares two models of different size on the same tasks (`data/natural_8b.jsonl` has the larger one).

Part 3 uses `data/tau2_pass_rates.json`: how often agents on frontier models succeed at the same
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
from fathom_sdk.survey import Survey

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


def blame_by_step(rows) -> dict[str, list[float]]:
    """Per kind of step, how much it is to blame in each failed run that has it. Grouped as `survey_failures` does."""
    blame = defaultdict(list)
    for row in rows:
        if not row["failed"]:
            continue
        starts, made = sorted(map(int, row["replays"])), defaultdict(float)
        rates = [mean(outcomes) for outcomes in _curve(row)] + [1]
        for index, redone, kept in zip(starts, rates, rates[1:]):
            name = row["steps"][index][0]
            made[f"{name} after {row['steps'][index - 1][0]}" if index else f"{name} (first)"] += kept - redone
        for name, difference in made.items():
            blame[name].append(difference)
    return dict(blame)


def one_survey(rows, rng) -> Survey:
    """What `survey_failures` would have said with a single replay from every model call."""
    single = [{**row, "replays": {k: [rng.choice(o)] for k, o in row["replays"].items()}} for row in rows if row["failed"]]
    repeats = [bool(_curve(row)[0][0]) for row in single]
    return Survey.from_outcomes(repeats, {name: [round(d) for d in values] for name, values in blame_by_step(single).items()})


def survey_quality(rounds: int = 1500, runs: int = 40, seed: int = 1) -> dict[str, float]:
    """How often the survey's statements are wrong, on made-up agents of four steps. Step 1 never matters."""
    rng, covered, alarms, too_low = random.Random(seed), [], [], []
    for _ in range(6):
        tasks = [[0.0 if k == 1 else rng.choice([0, 0, 0.05, 0.2, 0.6, 1]) for k in range(4)] for _ in range(6)]
        many = _failed_curves(tasks, 40_000, rng)
        blame = [mean(f[k + 1] - f[k] for f in many) for k in range(4)]
        limit = ceiling(mean(f[0] for f in many), DECISIVE)
        for _ in range(rounds // 6):
            seen = [[int(rng.random() < f) for f in curve] for curve in _failed_curves(tasks, runs, rng)]
            survey = Survey.from_outcomes([bool(y[0]) for y in seen], {str(k): [y[k + 1] - y[k] for y in seen] for k in range(4)})
            covered += [step.low - 1e-9 <= blame[int(step.name)] <= step.high + 1e-9 for step in survey.by_step]
            alarms.append(any(step.matters for step in survey.by_step if step.name == "1"))
            too_low.append(survey.ceiling(DECISIVE, sure=True) < limit - 0.005)  # `limit` itself comes from a sample
    return {"interval_covers": mean(covered), "false_alarm": mean(alarms), "limit_too_low": mean(too_low)}


def _failed_curves(tasks, count: int, rng) -> list[list[float]]:
    """Runs that failed, as the true chance of failing before each step and at the end. Step k breaks a run with chance c[k]."""
    curves = []
    while len(curves) < count:
        breaks = rng.choice(tasks)
        ahead = [0.0]
        for c in reversed(breaks):
            ahead.insert(0, 1 - (1 - c) * (1 - ahead[0]))
        curve, broken = [ahead[0]], False
        for k, c in enumerate(breaks):
            broken = broken or rng.random() < c
            curve.append(1.0 if broken else ahead[k + 1])
        if broken:
            curves.append(curve)
    return curves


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
                if target is not None:  # with few replays, two steps can have the same measured effect
                    found.append(answer.step is not None and truth.effect(answer.step) >= truth.effect(target) - 1e-9)
                if nothing:
                    silent.append(answer.step is None)
        lines.append({"method": name, "found": found, "silent": silent, "replays": mean(replays), "repeats": repeats})
    return lines


COMPARED = ["binary search, any success of 8", "test every step, 8 replays, may say none", "screen, bisect, confirm"]


def same_tasks(small: list[dict], large: list[dict]) -> list[dict]:
    """The runs of both models on the tasks that both have done, named by model."""
    tasks = {(row["setup"], row["seed"]) for row in small} & {(row["setup"], row["seed"]) for row in large}
    return [
        {**row, "setup": f"{row['setup']}, {model}"}
        for model, rows in (("Qwen3-4B", small), ("Qwen3-8B", large))
        for row in rows
        if (row["setup"], row["seed"]) in tasks
    ]


# ── Report ──


def report_natural(rows: list[dict], together: bool = True) -> str:
    setups = sorted({row["setup"] for row in rows}, key=[row["setup"] for row in rows].index)
    results = {setup: check([row for row in rows if row["setup"] == setup]) for setup in setups}
    if together:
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


def report_surveys(rows: list[dict]) -> str:
    out = ["| Agent | Step | Failed runs with it | Blame, all replays | Blame, one survey | p |", "|---|---|---|---|---|---|"]
    rng = random.Random(0)
    for setup in dict.fromkeys(row["setup"] for row in rows):
        mine = [row for row in rows if row["setup"] == setup]
        failures, full, survey = sum(row["failed"] for row in mine), blame_by_step(mine), one_survey(mine, rng)
        for step in survey.by_step:
            all_replays = sum(full[step.name]) / failures
            out.append(f"| {setup} | {step.name} | {step.runs} of {failures} | {all_replays:.1%} | {step.blame:.0%} ({step.low:.0%}–{step.high:.0%}) | {step.p_value:.2g} |")
    return "\n".join(out)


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
    rows, larger = ([json.loads(line) for line in (DATA / name).read_text(encoding="utf-8").splitlines()] for name in ("natural.jsonl", "natural_8b.jsonl"))
    published = json.loads((DATA / "tau2_pass_rates.json").read_text(encoding="utf-8"))
    print("## Unselected runs of a real model\n")
    print(f"{sum(not row['exact'] for row in rows)} of {len(rows)} runs not restored exactly. 95% intervals over tasks.\n")
    print(report_natural(rows))
    print("\n## Which kind of step is to blame\n")
    print(report_surveys(rows))
    quality = survey_quality()
    print(
        f"\nOn made-up agents with 40 failed runs each, a survey's 95% intervals held the truth {quality['interval_covers']:.1%} of the time, "
        f"a step that never matters was named {quality['false_alarm']:.1%} of the time, and the sure limit was too low {quality['limit_too_low']:.1%} of the time."
    )
    print("\n## Searching the failed ones for a decisive step\n")
    print(report_searches(rows))
    print("\n## The same tasks with a larger model\n")
    print(f"{sum(not row['exact'] for row in larger)} of {len(larger)} runs of the larger model not restored exactly.\n")
    print(report_natural(same_tasks(rows, larger), together=False))
    print("\n## Published results of agents on frontier models (tau2-bench)\n")
    print(f"Source: {published['source']}, commit {published['commit'][:7]}.\n")
    print(report_published(published["rows"]))


if __name__ == "__main__":
    main()
