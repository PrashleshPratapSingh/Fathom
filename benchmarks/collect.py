"""Collect failed runs of the refund desk and measure, for every step, how often a redo fails.

For each failed run and each model call j, the agent is run again REPLAYS times from j.
The outcomes are stored, so every attribution method can later be compared on the same
replays without calling the model again.

Two kinds of failures:
  natural  the model went wrong by itself
  planted  a run that succeeded, with one reply replaced by a wrong one at a known step

    python -m benchmarks.collect --base-url http://127.0.0.1:8081/v1 --out benchmarks/data/runs.jsonl

Appends one line per failed run and can be stopped and continued at any time.
"""

import argparse
import asyncio
import json
import random
import re
import time
from pathlib import Path

from agents.refund_desk import RefundDesk, make_case
from fathom_sdk import FathomClient, record_async

REPLAYS = 20
JUDGE_VOTES = 5


class ScriptedDesk(RefundDesk):
    """A desk whose first replies can be fixed in advance. The rest come from the model."""

    script: list = []

    async def ask(self, messages):
        turn = sum(m["role"] == "assistant" for m in messages)
        return self.script[turn] if turn < len(self.script) else await super().ask(messages)


def corrupt(action: dict, shop, rng: random.Random) -> dict | None:
    """The same kind of action with a plausible mistake in it, or None if there is no obvious one."""
    tool, args = action["tool"], dict(action["args"])
    order = next(o for o in shop.orders if o["id"] == shop.returning["order_id"])
    others = [o["id"] for o in shop.orders if o["customer_id"] == order["customer_id"] and o["id"] != order["id"]]
    category = next(i["category"] for i in order["items"] if i["sku"] == shop.returning["sku"])
    thought = action.get("thought", "")
    if tool == "get_order":
        args["order_id"] = rng.choice(others)
    elif tool == "get_policy":
        args["category"] = rng.choice([c for c in shop.policies if c != category])
    elif tool == "calculate":
        numbers = re.findall(r"\d+\.\d+|\d{2,}", args["expression"])
        if not numbers:
            return None
        wrong = rng.choice(numbers)
        args["expression"] = args["expression"].replace(wrong, str(round(float(wrong) * 1.1 + 1, 2)), 1)
    elif tool == "note":
        question = args["question"].lower()
        thought = "Settle this question."
        policy = shop.policies[category]
        if "window" in question:
            days, damaged = order["delivered_days_ago"], shop.returning["damaged"]
            limit = 90 if damaged else policy["return_window_days"]
            args["answer"] = "No, it is outside the window, so refuse." if days <= limit else "Yes, it is within the window."
        elif "restocking" in question or "fee applies" in question:
            due = shop.returning["opened"] and not shop.returning["damaged"]
            args["answer"] = "No restocking fee applies." if due else f"The {policy['restocking_fee_percent']}% restocking fee applies."
        elif "shipping" in question:
            args["answer"] = "No, it is not refunded." if len(order["items"]) == 1 else f"Yes, add the shipping fee of {order['shipping_fee']}."
        else:
            return None
    elif tool == "issue_refund":
        args["amount"] = round(args["amount"] + rng.choice([-10, 10]), 2)
    else:
        return None
    return {"thought": thought, "tool": tool, "args": args}


async def planted_failure(desk, case, good, rng):
    """Replay a successful run up to a random turn, slip in a wrong reply there, and let the model go on."""
    replies = [s.output for s in good.steps if s.kind == "llm_call"]
    turns = list(range(len(replies)))
    rng.shuffle(turns)
    for turn in turns:
        wrong = corrupt(json.loads(replies[turn].choices[0].message.content), case.shop, rng)
        if wrong is None:
            continue
        fake = replies[turn].model_copy(deep=True)
        fake.choices[0].message.content = json.dumps(wrong)
        desk.script = [*replies[:turn], fake]
        bad = await record_async(desk.handle, case.shop, case.message)
        desk.script = []
        if _failed(bad, case):
            return bad, [s.index for s in bad.steps if s.kind == "llm_call"][turn]
    return None, None


async def measure(desk, case, recording, slots) -> dict[int, list]:
    """REPLAYS outcomes from each model call: [failed, model calls made, tokens written]."""

    async def one(index):
        async with slots:
            run = await recording.replay_async(index)
        if run.error:
            raise run.error
        calls = [c for c in run.live if c.kind == "llm_call"]
        return [int(run.result != case.shop.correct_refund()), len(calls), sum(c.output.usage.completion_tokens for c in calls)]

    starts = [s.index for s in recording.steps if s.kind == "llm_call" for _ in range(REPLAYS)]
    outcomes = {index: [] for index in starts}
    for index, outcome in zip(starts, await asyncio.gather(*map(one, starts))):
        outcomes[index].append(outcome)
    return outcomes


def transcript(recording) -> str:
    lines = []
    for step in recording.steps:
        if step.kind == "llm_call":
            lines.append(f"[{step.index}] model: {' '.join(step.output.choices[0].message.content.split())}")
        else:
            lines.append(f"[{step.index}] {step.name} returned: {json.dumps(step.output)}")
    return "\n".join(lines)


async def judge(desk, case, recording, slots) -> list[int]:
    """Ask the model itself which step was the mistake, showing it the whole run at once."""
    indices = [s.index for s in recording.steps if s.kind == "llm_call"]
    schema = {"type": "object", "properties": {"reason": {"type": "string", "maxLength": 400}, "step": {"enum": indices}},
              "required": ["reason", "step"], "additionalProperties": False}
    prompt = (
        "An agent handled a refund request and the final outcome was wrong. Find the step where the decisive mistake "
        "was made: the earliest model step that, if it had been right, would have led to the right outcome.\n\n"
        f"Request: {case.message}\n\nRun:\n{transcript(recording)}\n\n"
        f'Answer with JSON: {{"reason": "...", "step": one of {indices}}}'
    )

    async def vote():
        async with slots:
            reply = await desk.llm.chat.completions.create(
                model=desk.model, messages=[{"role": "user", "content": prompt}], temperature=0.7, max_tokens=250,
                response_format={"type": "json_schema", "json_schema": {"name": "verdict", "schema": schema}},
                extra_body={"chat_template_kwargs": {"enable_thinking": False}},
            )
        try:
            return json.loads(reply.choices[0].message.content)["step"]
        except (ValueError, KeyError):
            return None

    return [v for v in await asyncio.gather(*[vote() for _ in range(JUDGE_VOTES)]) if v is not None]


def _failed(recording, case) -> bool:
    if recording.error:
        raise recording.error
    return recording.result != case.shop.correct_refund()


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://127.0.0.1:8081/v1")
    parser.add_argument("--out", type=Path, default=Path("benchmarks/data/runs.jsonl"))
    parser.add_argument("--runs", type=int, default=40, help="failed runs to have in the file at the end")
    parser.add_argument("--first-seed", type=int, default=1000)
    parser.add_argument("--slots", type=int, default=6, help="requests at the same time; the server needs about 3400 tokens of context for each")
    args = parser.parse_args()

    rows = [json.loads(line) for line in args.out.read_text().splitlines()] if args.out.exists() else []
    seed = max((r["seed"] for r in rows), default=args.first_seed - 1)
    counts = {kind: sum(r["kind"] == kind for r in rows) for kind in ("natural", "planted")}
    slots = asyncio.Semaphore(args.slots)
    client = FathomClient(enabled=False)
    while sum(counts.values()) < args.runs:
        seed += 1
        case, desk, started = make_case(seed), ScriptedDesk(client, args.base_url), time.monotonic()
        recording, planted = await record_async(desk.handle, case.shop, case.message), None
        kind = "natural" if _failed(recording, case) else "planted"
        if counts[kind] >= args.runs / 2:
            continue
        if kind == "planted":
            recording, planted = await planted_failure(desk, case, recording, random.Random(seed))
            if recording is None:
                continue
        certificate = await recording.certify_async()
        row = {
            "seed": seed, "kind": kind, "planted_step": planted, "exact": certificate.exact,
            "correct": case.shop.correct_refund(), "result": recording.result,
            "steps": [[s.index, s.name, s.kind] for s in recording.steps],
            "judge": await judge(desk, case, recording, slots),
            "replays": await measure(desk, case, recording, slots),
            "request": case.message, "transcript": transcript(recording), "seconds": round(time.monotonic() - started, 1),
        }
        counts[kind] += 1
        with args.out.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row) + "\n")
        rates = {j: round(sum(r[0] for r in runs) / len(runs), 2) for j, runs in row["replays"].items()}
        print(f"{sum(counts.values())}: seed {seed} {kind} planted={planted} judge={row['judge']} {rates} {row['seconds']}s", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
