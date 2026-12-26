"""Do small changes stop the mistakes the refund agent makes again and again?

    python -m benchmarks.fixes example benchmarks/data/runs.jsonl
    python -m benchmarks.fixes shipping

example   In cases 1000 and 1002 the model settled that shipping is not refunded, or that no fee applies, and
          then calculated as if the opposite were true, in the shape of the example in its prompt:
          "80 * (1 - 0.2) + 5". The change replaces that example with one that has no such shape. It was
          chosen from these two cases, so they are left out. The other measured cases are used.
shipping  In most of the 20 failures that `collect.py` found, the model added the shipping fee although the order
          had several items. The change: looking up an order also says whether its shipping fee is refundable,
          worked out by code. It was chosen on those 20 cases, so this tests it on new ones only. Not run yet:
          in a first try on the 20 old cases it hardly helped, 34 of 40 runs failed instead of 37.

Every case is run from the start by the old and the new agent: those the old agent failed, to see whether the
change helps, and those it had solved, to see whether it does harm.
"""

import argparse
import asyncio
import json
from dataclasses import replace
from pathlib import Path

from agents.refund_desk import PROMPT, RefundDesk, make_case
from fathom_sdk import FathomClient, prove_fix_async, record_async

FIXED_PROMPT = PROMPT.replace('"80 * (1 - 0.2) + 5"', '"12.5 * 3"')
CHOSEN_FROM = {1000, 1002}


class ShippingDesk(RefundDesk):
    """Looking up an order also tells whether its shipping fee is refundable."""

    def tools(self, shop):
        orders = [{**order, "shipping_fee_refundable": len(order["items"]) == 1} for order in shop.orders]
        return super().tools(replace(shop, orders=orders))


async def fresh_cases(base_url: str, first_seed: int, each_kind: int) -> list[tuple[str, int]]:
    """New cases, sorted by whether the old agent failed or solved them, `each_kind` of both."""
    cases, seed = {"failed": [], "solved": []}, first_seed
    while any(len(seeds) < each_kind for seeds in cases.values()):
        case = make_case(seed)
        result = await RefundDesk(FathomClient(enabled=False), base_url).handle(case.shop, case.message)
        cases["solved" if result == case.shop.correct_refund() else "failed"].append(seed)
        seed += 1
    return [(kind, seed) for kind, seeds in cases.items() for seed in seeds[:each_kind]]


async def try_fix(seed: int, base_url: str, each: int, change: str = "example") -> dict:
    case, client = make_case(seed), FathomClient(enabled=False)

    def failed(run) -> bool:
        if run.error:
            raise run.error  # the model server's fault, not the agent's
        return run.result != case.shop.correct_refund()

    recording = await record_async(RefundDesk(client, base_url).handle, case.shop, case.message)
    fixed = ShippingDesk(client, base_url) if change == "shipping" else RefundDesk(client, base_url, prompt=FIXED_PROMPT)
    fix = await prove_fix_async(recording, failed, agent=fixed.handle, each=each)
    return {"seed": seed, "before": fix.fail_rate_before, "after": fix.fail_rate_after, "p_value": fix.p_value, "works": fix.works}


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("change", choices=["example", "shipping"])
    parser.add_argument("runs", type=Path, nargs="?", default=Path("benchmarks/data/runs.jsonl"), help="cases for `example`")
    parser.add_argument("--out", type=Path, help="default: benchmarks/data/fix_<change>.jsonl")
    parser.add_argument("--base-url", default="http://127.0.0.1:8081/v1")
    parser.add_argument("--each", type=int, default=10, help="replays per agent and case")
    parser.add_argument("--cases", type=int, default=15, help="new failed cases for `shipping`, and as many solved ones")
    parser.add_argument("--first-seed", type=int, default=2000, help="where new cases start")
    parser.add_argument("--at-once", type=int, default=6, help="cases at the same time; the server needs about 3400 tokens of context for each")
    args = parser.parse_args()

    out = args.out or Path(f"benchmarks/data/fix_{args.change}.jsonl")
    done = {json.loads(line)["seed"] for line in out.read_text().splitlines()} if out.exists() else set()
    if args.change == "shipping":
        cases = await fresh_cases(args.base_url, args.first_seed, args.cases)
    else:
        rows = [json.loads(line) for line in args.runs.read_text(encoding="utf-8").splitlines()]
        cases = [("failed" if r["kind"] == "natural" else "solved", r["seed"]) for r in rows if r["seed"] not in CHOSEN_FROM]
    slots = asyncio.Semaphore(args.at_once)

    async def one(kind, seed):
        async with slots:
            result = {"kind": kind, **await try_fix(seed, args.base_url, args.each, args.change)}
        with out.open("a", encoding="utf-8") as file:
            file.write(json.dumps(result) + "\n")
        print(result, flush=True)

    await asyncio.gather(*(one(kind, seed) for kind, seed in cases if seed not in done))


if __name__ == "__main__":
    asyncio.run(main())
