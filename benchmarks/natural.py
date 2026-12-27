"""Collect runs as they come, good and bad, and replay each from every model call.

    python -m benchmarks.natural quick_game --base-url http://127.0.0.1:8081/v1 --tasks 120 --each 10

`collect.py` picks failed runs and plants mistakes. Here nothing is picked and nothing is planted:
one run per task, tasks in order. That is what the statements about whole sets of failures need.

Appends one line per run and can be stopped and continued at any time.
"""

import argparse
import asyncio
import json
import time
from pathlib import Path

from agents.number_game import NumberGame, make_puzzle
from agents.refund_desk import RefundDesk, make_case
from fathom_sdk import FathomClient, record_async

FIRST_SEED = 5000  # not used by any other benchmark


def _game(think: bool, temperature: float):
    def setup(client, base_url, seed):
        puzzle = make_puzzle(seed, size=3 + seed % 2)
        agent = NumberGame(client, base_url, think=think, temperature=temperature)
        return agent.play, (puzzle.numbers, puzzle.target), lambda run: run.result != puzzle.target

    return setup


def _desk(client, base_url, seed):
    case = make_case(seed)
    correct = case.shop.correct_refund()
    return RefundDesk(client, base_url).handle, (case.shop, case.message), lambda run: run.result != correct


SETUPS = {
    "quick_game": _game(think=False, temperature=1.5),
    "thinking_game": _game(think=True, temperature=0.7),
    "refund_desk": _desk,
}


async def collect_run(agent, args, failed, each: int, slots: asyncio.Semaphore) -> dict:
    """One run, and for each of its model calls the outcomes (1 is a failure) of `each` replays from there."""
    async with slots:
        recording = await record_async(agent, *args)
    if recording.error:
        raise recording.error

    async def one(index):
        async with slots:
            run = await recording.replay_async(index)
        if run.error:
            raise run.error
        return int(failed(run))

    starts = [step.index for step in recording.steps if step.kind == "llm_call"]
    outcomes = iter(await asyncio.gather(*[one(index) for index in starts for _ in range(each)]))
    return {
        "failed": int(failed(recording)),
        "exact": (await recording.certify_async()).exact,
        "steps": [[step.name, step.kind] for step in recording.steps],
        "replays": {index: [next(outcomes) for _ in range(each)] for index in starts},
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("setup", choices=SETUPS)
    parser.add_argument("--base-url", default="http://127.0.0.1:8081/v1")
    parser.add_argument("--tasks", type=int, default=60)
    parser.add_argument("--each", type=int, default=4, help="replays from every model call")
    parser.add_argument("--slots", type=int, default=6, help="requests at the same time")
    parser.add_argument("--out", type=Path, default=Path("benchmarks/data/natural.jsonl"))
    args = parser.parse_args()

    lines = args.out.read_text().splitlines() if args.out.exists() else []
    done = {row["seed"] for row in map(json.loads, lines) if row["setup"] == args.setup}
    slots, client = asyncio.Semaphore(args.slots), FathomClient(enabled=False)
    for seed in range(FIRST_SEED, FIRST_SEED + args.tasks):
        if seed in done:
            continue
        started = time.monotonic()
        row = await collect_run(*SETUPS[args.setup](client, args.base_url, seed), args.each, slots)
        with args.out.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"setup": args.setup, "seed": seed, **row}) + "\n")
        rates = [round(sum(outcomes) / len(outcomes), 2) for outcomes in row["replays"].values()]
        print(f"{args.setup} {seed} failed={row['failed']} {rates} {time.monotonic() - started:.0f}s", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
