"""Agents that other people wrote, used as they are, on a real model. Does Fathom's answer hold up?

    pip install -e . openai-agents smolagents sqlalchemy
    python benchmarks/others.py airline text_to_sql --base-url http://127.0.0.1:8081/v1 --out benchmarks/data/others.jsonl
    python benchmarks/others.py airline --fix --base-url http://127.0.0.1:8081/v1 --out benchmarks/data/others_fixed.jsonl
    python benchmarks/others.py --report benchmarks/data/others.jsonl > benchmarks/results/others.md

- airline: the customer service example of the OpenAI Agents SDK. Three agents hand a customer over to each other.
- text_to_sql: the text-to-SQL example of Hugging Face's smolagents. The agent writes and runs Python code.

Their files are fetched from GitHub at a fixed commit and not changed. Only the model behind them is another one, and the
customers and questions are ours, because the examples come without any. The right answer follows from the data in code.
The text-to-SQL agent may take 8 steps, not its usual 20, because long conversations are slow on a laptop.
With our first customers the airline failed every time. We made them easier until it sometimes succeeded, before Fathom saw them.

After every search the answer is tested again with replays that Fathom never saw: 10 with the named step done again and
10 with it kept, or, if no step was named, 10 from the start and 10 from each model call.
"""

import argparse
import asyncio
import contextlib
import importlib.util
import io
import json
import random
import sys
import tempfile
import time
import types
import urllib.request
from pathlib import Path
from statistics import mean

sys.path.append(str(Path(__file__).parents[1]))  # last, because this repository has a folder "agents" as well

from fathom_sdk import FathomClient, find_cause_async, record_async, suggest_fix_async

SOURCES = {
    "airline": "https://raw.githubusercontent.com/openai/openai-agents-python/d5880694c1e9abc9879ed9c833ac7908950a34e1/examples/customer_service/main.py",
    "text_to_sql": "https://raw.githubusercontent.com/huggingface/smolagents/e31bf18292d54d7708759a6b026f88f7cf06b6cc/examples/text_to_sql.py",
}
AGAIN = 10
NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}
client = FathomClient(enabled=False)


def load(name: str) -> types.ModuleType:
    folder = Path(tempfile.mkdtemp())  # smolagents reads the source of a tool from its file
    with urllib.request.urlopen(SOURCES[name], timeout=30) as response:
        (folder / f"{name}.py").write_bytes(response.read())
    spec = importlib.util.spec_from_file_location(name, folder / f"{name}.py")
    sys.modules[name] = module = importlib.util.module_from_spec(spec)
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(module)
    return module


# ── The airline of OpenAI: three messages, and a seat that has to be booked ──


def airline(base_url: str):
    import agents
    from openai import AsyncOpenAI

    from fathom_sdk.openai_agents import trace_openai_agents

    agents.set_tracing_disabled(True)
    agents.set_default_openai_client(AsyncOpenAI(base_url=base_url, api_key="none", max_retries=5, timeout=300), use_for_tracing=False)
    agents.set_default_openai_api("chat_completions")
    sys.modules["examples"] = types.ModuleType("examples")
    sys.modules["examples.auto_mode"] = auto = types.ModuleType("examples.auto_mode")
    auto.input_with_fallback = auto.is_auto_mode = None  # only their command line needs these
    shop = load("airline")
    # The seat is written to an object that is made anew in every run, so it may be done again.
    trace_openai_agents(client=client, tools={"faq_lookup_tool": "read", "update_seat": "read"})
    settings = agents.RunConfig(model="local", model_settings=agents.ModelSettings(extra_body=NO_THINKING, max_tokens=500))

    async def talk(messages):
        """The loop of their main(), with the customer's messages instead of a keyboard."""
        agent, items, context = shop.triage_agent, [], shop.AirlineAgentContext()
        for message in messages:
            items.append({"content": message, "role": "user"})
            result = await agents.Runner.run(agent, items, context=context, run_config=settings)
            items, agent = result.to_input_list(), result.last_agent
        booked = [item["output"] for item in items if item.get("type") == "function_call_output" and "Updated seat" in str(item["output"])]
        return booked[-1] if booked else None

    def case(seed):
        rng = random.Random(seed)
        row, before = rng.randint(9, 20), rng.randint(2, 8)
        letter, number = rng.choice("ACDF"), "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=6))
        messages = ["Hi! How big may my bag be?",
                    f"My confirmation number is {number}. My friend sits in {row}{letter}. I want the seat with the same letter, {before} rows in front of my friend.",
                    "Yes, please book it."]
        right = f"Updated seat to {row - before}{letter} for confirmation number {number}"
        return messages, lambda run: run.result != right

    return talk, case


# ── The text-to-SQL agent of Hugging Face, on their table of receipts ──

QUESTIONS = [
    ("Which client gave the highest tip compared with the price? Answer with the name only.", "Woodrow Wilson"),
    ("Which client gave the lowest tip compared with the price? Answer with the name only.", "Alex Mason"),
    ("What did all clients together pay, tips included? Answer with the number only.", 118.33),
    ("How much more did the most expensive receipt cost than the average receipt, without tips? Answer with the number only, with two decimals.", 25.815),
    ("Sort the clients by last name. What is the price of the second receipt in that order? Answer with the number only.", 23.86),
    ("Which client's price is closest to the average price? Answer with the name only.", "Alex Mason"),
    ("What is the average tip in percent of the price, taken over the four receipts? Answer with the number only, with one decimal.", 6.5),
    ("How many clients paid more than 20, tip included, but gave a tip of less than 1.10? Answer with the number only.", 2),
]


def text_to_sql(base_url: str):
    import smolagents
    import sqlalchemy
    from sqlalchemy.pool import StaticPool

    from fathom_sdk.smolagents import trace_smolagents

    model = smolagents.OpenAIModel(model_id="local", api_base=base_url, api_key="none", extra_body=NO_THINKING, max_tokens=800)
    create = sqlalchemy.create_engine
    # One database for all threads: theirs lives in memory, and would be empty in every other thread.
    sqlalchemy.create_engine = lambda url: create(url, poolclass=StaticPool, connect_args={"check_same_thread": False})
    smolagents.InferenceClientModel = lambda model_id: model  # the service their file asks for needs an account
    theirs = load("text_to_sql")
    sqlalchemy.create_engine = create
    trace_smolagents(client=client, tools={"sql_engine": "read"})

    def answer(question):
        agent = theirs.CodeAgent(tools=[theirs.sql_engine], model=model, max_steps=8, verbosity_level=0)
        return agent.run(question)

    def case(seed):
        question, right = QUESTIONS[seed % len(QUESTIONS)]

        def failed(run):
            given = str(run.result).strip().strip(".").lower()
            if isinstance(right, str):
                return given != right.lower()
            try:
                return abs(float(given.strip("$% ")) - right) > 0.0051 * (10 if right == 6.5 else 1)
            except ValueError:
                return True

        return question, failed

    return answer, case


AGENTS = {"airline": airline, "text_to_sql": text_to_sql}


async def examine(agent, case, seed: int, slots: int) -> dict:
    """One run. If it failed: find the cause, then test the answer on fresh replays."""
    argument, failed = case(seed)
    recording = await record_async(agent, argument)
    row = {"seed": seed, "failed": bool(failed(recording)), "result": str(recording.result)[:200], "error": repr(recording.error)[:200] if recording.error else None}
    row["steps"] = [step.name for step in recording.steps]
    if not row["failed"] or recording.error:
        return row
    row["exact"] = (await recording.certify_async()).exact
    cause = await find_cause_async(recording, failed, parallel=slots, seed=seed)
    row |= {"named": cause.step.index if cause.step else None, "proven": cause.proven, "replays": cause.replays, "blocked_by": cause.blocked_by, "explanation": cause.explanation}
    if cause.step:
        following = cause.step.index + 1 if cause.step.index + 1 < len(recording.steps) else None
        starts = [cause.step.index, following]
    else:
        starts = [step.index for step in recording.steps if step.kind == "llm_call"]
    free = asyncio.Semaphore(slots)

    async def one(start):
        async with free:
            run = await recording.replay_async(start) if start is not None else recording
        return int(failed(run))

    rates = {start: [] for start in starts}
    for start, outcome in zip(starts * AGAIN, await asyncio.gather(*[one(start) for start in starts * AGAIN])):
        rates[start].append(outcome)
    row["again"] = {str(start): outcomes for start, outcomes in rates.items()}
    return row


GOALS = {
    "airline": "Book the seat that the customer describes: work out its row number, then book exactly that row and letter.",
    "text_to_sql": "Answer the question about the receipts from the data, in the form that was asked for.",
}


async def repair(agent, case, name, seed: int, slots: int, base_url: str) -> dict:
    """One run. If it failed: let the same model suggest rules, and see whether one of them is proven to help."""
    import httpx

    async def ask(text):
        asked = {"messages": [{"role": "user", "content": text}], "max_tokens": 1000, **NO_THINKING}
        async with httpx.AsyncClient(timeout=600) as web:
            return (await web.post(f"{base_url}/chat/completions", json=asked)).json()["choices"][0]["message"]["content"]

    argument, failed = case(seed)
    recording = await record_async(agent, argument)
    row = {"seed": seed, "failed": bool(failed(recording))}
    if not row["failed"] or recording.error:
        return row
    cause = await find_cause_async(recording, failed, parallel=slots, seed=seed)
    found = await suggest_fix_async(recording, failed, cause, ask, goal=GOALS[name], parallel=slots, seed=seed)
    kept = ("rule", "works", "fail_rate_before", "fail_rate_after", "p_value", "replays", "tried", "explanation")
    return row | {"named": cause.step.index if cause.step else None} | {key: getattr(found, key) for key in kept}


async def collect(names, base_url, runs, slots, out, fix=False):
    done = {(row["agent"], row["seed"]) for row in map(json.loads, out.read_text(encoding="utf-8").splitlines())} if out.exists() else set()
    for name in names:
        agent, case = AGENTS[name](base_url)
        for seed in range(runs):
            if (name, seed) in done:
                continue
            started = time.monotonic()
            row = {"agent": name, **await (repair(agent, case, name, seed, slots, base_url) if fix else examine(agent, case, seed, slots))}
            with out.open("a", encoding="utf-8") as file:
                file.write(json.dumps(row) + "\n")
            told = {key: row.get(key) for key in ("failed", "named", "proven", "replays", "again", "explanation")}
            print(name, seed, told, f"{time.monotonic() - started:.0f}s", flush=True)


def report(rows: list[dict]) -> str:
    out = ["| Agent | Runs | Failed | Named a step | Proven | Proven steps that made a difference again | Said \"no single step\" | … and no big step showed up again | Replays per search |", "|---|---|---|---|---|---|---|---|---|"]
    for name in AGENTS:
        mine = [row for row in rows if row["agent"] == name]
        searched = [row for row in mine if "named" in row]
        named = [row for row in searched if row["named"] is not None]
        proven = [row for row in named if row["proven"]]
        held = [row for row in proven if gap(row) >= 0.2]
        none = [row for row in searched if row["named"] is None and not row["blocked_by"]]
        quiet = [row for row in none if largest_jump(row) < 0.5]
        replays = f"{mean(row['replays'] for row in searched):.0f}" if searched else "–"
        out.append(f"| {name} | {len(mine)} | {sum(row['failed'] for row in mine)} | {len(named)} | {len(proven)} | {len(held)} of {len(proven)} | {len(none)} | {len(quiet)} of {len(none)} | {replays} |")
    return "\n".join(out)


def gap(row) -> float:
    """How much rarer the failure was with the named step done again than with it kept, on replays Fathom never saw."""
    redone, kept = row["again"].values()
    return mean(kept) - mean(redone)


def largest_jump(row) -> float:
    """The largest rise of the failure rate from one model call to the next. After the last one, the run failed as recorded."""
    rates = [mean(outcomes) for _, outcomes in sorted(row["again"].items(), key=lambda item: int(item[0]))] + [1.0]
    return max(later - earlier for earlier, later in zip(rates, rates[1:]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("agents", nargs="*", metavar="agent", help=" or ".join(AGENTS))
    parser.add_argument("--base-url", default="http://127.0.0.1:8080/v1")
    parser.add_argument("--runs", type=int, default=24)
    parser.add_argument("--slots", type=int, default=4)
    parser.add_argument("--out", type=Path, default=Path("benchmarks/data/others.jsonl"))
    parser.add_argument("--fix", action="store_true", help="let the model suggest a rule for each failure, and test it")
    parser.add_argument("--report", type=Path)
    options = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if options.report:
        print(report([json.loads(line) for line in options.report.read_text(encoding="utf-8").splitlines()]))
        return
    asyncio.run(collect(options.agents, options.base_url, options.runs, options.slots, options.out, options.fix))


if __name__ == "__main__":
    main()
