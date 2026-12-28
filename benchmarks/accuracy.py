"""How often is Fathom right, and what does it cost to be right more often?

    python -m benchmarks.accuracy

Fathom learns nothing from data, so there is no training set. But its settings were chosen, and a
number is only fair on runs that had no part in the choice. So there are four groups:

- made-up runs with a known answer. The settings were chosen on these.
- the 40 stored runs of the refund agent, half of them with a planted mistake.
- unselected runs of three agents. Nothing was planted, and nothing was tuned on them. But we looked at the answers on
  them while we improved the search.
- unselected runs of a larger model, Qwen3-8B. They were made after the search was finished.

The right answer for a recorded run is itself measured, by replaying every step. With 4 replays a step, as in two of
the three agents, an effect of 0.5 is often just noise, and "missing" it says little about the search. So the
unselected runs are also scored apart by how many replays they had.

A step counts as decisive if redoing it makes the failure at least 50 points rarer, and as having an
effect from 20 points on, as in `compare.py`.
"""

import json
import random
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from statistics import mean

from benchmarks.compare import DECISIVE, NO_EFFECT, World, _finish, _Recording
from benchmarks.laws import DATA, as_failed_run
from benchmarks.simulate import SHAPES
from fathom_sdk.cause import find_cause_async

SETTINGS = {"default": {}, "thorough": {"confidence": 0.99, "budget": 200}}
GROUPS = ("made-up", "stored", "unselected", "unselected, 10 replays a step", "unselected, 4 replays a step", "larger model, 10 replays a step")
_CLOSE = 1e-9


def runs_of(group: str, each_shape: int = 60) -> list[dict]:
    if group == "made-up":
        rng = random.Random(0)
        return [make(20, rng) for make in SHAPES.values() for _ in range(each_shape)]
    name = "runs.jsonl" if group == "stored" else "natural_8b.jsonl" if group.startswith("larger model") else "natural.jsonl"
    rows = [json.loads(line) for line in (DATA / name).read_text(encoding="utf-8").splitlines()]
    if group == "stored":
        return rows
    known_by = re.search(r"\d+", group)
    return [as_failed_run(row) for row in rows if row["failed"] and (not known_by or len(row["replays"]["0"]) == int(known_by[0]))]


def search(row: dict, rng: random.Random, **options):
    world = World(row, rng)
    cause = _finish(find_cause_async(_Recording(world), lambda run: run.result, seed=rng.getrandbits(32), **options))
    return cause, world


def judge_run(row: dict, setting: str, repeats: int, seed) -> list[dict]:
    """Search one run several times and compare each answer with the measured effects."""
    rng = random.Random(f"{setting} {seed}")
    truth = World(row, rng)
    effects = {step: truth.effect(step) for step in truth.models}
    largest = max(effects.values())
    answers = []
    for _ in range(repeats):
        cause, world = search(row, rng, **SETTINGS[setting])
        effect = effects.get(cause.step.index, 0.0) if cause.step else None
        answers.append({
            "proven": cause.proven,
            "replays": world.replays,
            "proof_right": effect >= NO_EFFECT - _CLOSE if cause.proven else None,
            "decisive": effect is not None and effect >= DECISIVE - _CLOSE if largest >= DECISIVE - _CLOSE else None,
            "largest": effect is not None and effect >= largest - _CLOSE if largest >= DECISIVE - _CLOSE else None,
            "silent": effect is None if largest < NO_EFFECT - _CLOSE else None,
        })
    return answers


def score(group: str, setting: str, repeats: int = 20) -> dict:
    rows = runs_of(group)
    answers = [a for n, row in enumerate(rows) for a in judge_run(row, setting, 1 if group == "made-up" else repeats, n)]
    line = {"group": group, "setting": setting, "runs": len(rows)}
    line["guilty"] = sum(a["decisive"] is not None for a in answers) // (1 if group == "made-up" else repeats)
    for key in ("proven", "proof_right", "decisive", "largest", "silent", "replays"):
        values = [a[key] for a in answers if a[key] is not None]
        line[key] = mean(values) if values else None
        line[f"{key}_count"] = len(values)
    return line


def as_markdown(lines: list[dict]) -> str:
    out = [
        "| Runs | Setting | A proven step really had an effect | A decisive step was named, where there was one | The largest one was named "
        "| Said \"no single step\" when there was none | Ended with a proof | Replays |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for line in lines:
        right = f"{line['proof_right']:.1%} of {line['proof_right_count']}"
        cells = [f"{line['decisive']:.1%} in {line['guilty']} runs", *(f"{line[key]:.1%}" for key in ("largest", "silent", "proven"))]
        out.append(f"| {line['group']} ({line['runs']}) | {line['setting']} | {right} | {' | '.join(cells)} | {line['replays']:.0f} |")
    return "\n".join(out)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    jobs = [(group, setting) for group in GROUPS for setting in SETTINGS]
    with ProcessPoolExecutor(max_workers=4) as pool:
        print(as_markdown(list(pool.map(score, *zip(*jobs)))))


if __name__ == "__main__":
    main()
