"""Compare the same methods on made-up runs, where the true failure rates are known exactly.

    python -m benchmarks.simulate --runs 200 --steps 20

Real runs show what happens in practice; these show where each method breaks. Every shape is a
curve f(j): how often a run fails again when everything from step j on is redone.
"""

import argparse
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from statistics import mean

from benchmarks.compare import METHODS, World

EXACT = 100  # replays listed per step, so that rates are exact to 1%


def _run(rates: list[float]) -> dict:
    steps = len(rates)
    replays = {j: [[int(k < round(rate * EXACT)), steps - j, 0] for k in range(EXACT)] for j, rate in enumerate(rates)}
    return {"steps": [[j, "decide", "llm_call"] for j in range(steps)], "judge": [], "replays": replays, "planted_step": None}


def _cliff(redone: float, kept: float):
    """One random step decides: redoing it, or anything before it, fails at rate `redone`."""

    def make(steps: int, rng: random.Random) -> dict:
        decisive = rng.randrange(steps - 1)
        return _run([redone if j <= decisive else kept for j in range(steps)])

    return make


def _erosion(steps: int, rng: random.Random) -> dict:
    """Three random steps each lose 30 points."""
    guilty = rng.sample(range(steps - 1), 3)
    return _run([0.1 + 0.3 * sum(g < j for g in guilty) for j in range(steps)])


SHAPES = {
    "one step, redo nearly always works": _cliff(0.05, 1.0),
    "one step, redo works half the time": _cliff(0.5, 1.0),
    "one step, redo rarely works": _cliff(0.8, 1.0),
    "one step, later luck saves 1 in 5": _cliff(0.05, 0.8),
    "three steps share the damage": _erosion,
    "no step, always fails again": _cliff(1.0, 1.0),
}
COMPARED = [
    "binary search, any success of 8",
    "binary search, half of 8",
    "test every step, 8 replays",
    "test every step, 8 replays, may say none",
    "screen, bisect, confirm",
    "Fathom",
]


def score(method: str, shape: str, runs: int, steps: int, seed: int = 0) -> dict:
    """Averages over `runs` made-up runs. "right" means no other step would have made a bigger difference."""
    rng = random.Random(f"{seed} {method} {shape}")
    right, proven, false_proof, replays, calls = [], [], [], [], []
    for _ in range(runs):
        world = World(SHAPES[shape](steps, rng), rng)
        best = max(map(world.effect, world.models))
        answer = METHODS[method](world, rng)
        effect = world.effect(answer.step)
        right.append(answer.step is None if best < 0.01 else effect > best - 0.01)
        proven.append(answer.proven)
        false_proof.append(answer.proven and effect < 0.01)
        replays.append(world.replays)
        calls.append(world.calls)
    return {
        "method": method, "shape": shape, "right": mean(right), "proven": mean(proven),
        "false_proof": mean(false_proof), "replays": mean(replays), "calls": mean(calls),
    }


def sweep(methods: list[str], shapes: list[str], runs: int, steps: int) -> list[dict]:
    """Every method on every shape. Methods that need a judge are left out: made-up runs have no text to read."""
    return [score(m, s, runs, steps) for s in shapes for m in methods if "judge" not in m]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=200)
    parser.add_argument("--steps", type=int, default=20)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    jobs = [(method, shape) for shape in SHAPES for method in COMPARED]
    with ProcessPoolExecutor(max_workers=6) as pool:
        lines = list(pool.map(score, *zip(*jobs), [args.runs] * len(jobs), [args.steps] * len(jobs)))
    print(f"{args.runs} made-up runs of {args.steps} steps per cell\n")
    print("| Shape | Method | Right answer | Proven | Proven, but without effect | Replays | Model calls |\n|---|---|---|---|---|---|---|")
    for line in lines:
        ours = line["method"] == "Fathom"
        proof = f"{line['proven']:.0%} | {line['false_proof']:.1%}" if ours else "– | –"
        print(f"| {line['shape']} | {line['method']} | {line['right']:.0%} | {proof} | {line['replays']:.0f} | {line['calls']:.0f} |")


if __name__ == "__main__":
    main()
