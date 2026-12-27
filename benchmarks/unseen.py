"""Small agents written after Fathom was finished, each with a mistake hidden in a known place.

Does `find_cause` name that place? The model calls are stand-ins that draw from `random`, so this shows that the method
carries over to agents of other shapes. It says nothing about large models; `real.md` and `accuracy.md` use a real one.

    python -m benchmarks.unseen > benchmarks/results/unseen.md
"""

import random
import sys
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from typing import NamedTuple

from fathom_sdk import FathomClient, fathom_trace, find_cause, record

TRIES = 100
_client = FathomClient(enabled=False)
model = fathom_trace(client=_client, kind="llm_call")
tool = fathom_trace(client=_client, kind="tool_call", side_effects="read")


# ── Email assistant: sometimes reads the wrong day out of the mail ──

@model
def read_mail(mail):
    return "Friday" if random.random() < 0.3 else "Thursday"


@tool
def free_slots(day):
    return {"Thursday": ["10:00"], "Friday": ["15:00"]}[day]


@model
def write_reply(day, slot):
    return random.choice(["See you", "Great,"]) + f" {day} {slot}"


def email_assistant(mail):
    day = read_mail(mail)
    return write_reply(day, free_slots(day)[0])


# ── Coding agent: sometimes edits the wrong file ──

@tool
def search_code(issue):
    return ["cart.py", "tax.py"]


@tool
def read_file(name):
    return f"def total(): ...  # {name}"


@model
def choose_file(names):
    return names[1] if random.random() < 0.35 else names[0]


@model
def write_patch(name):
    return {"file": name, "patch": "+ round(total, 2)"}


@tool
def run_tests(patch):
    return patch["file"] == "cart.py"


def coding_agent(issue):
    names = search_code(issue)
    read_file(names[0])
    return run_tests(write_patch(choose_file(names)))


# ── Research agent: looks everything up correctly, then sometimes makes up the total ──

@model
def plan(question):
    return random.sample(["2022", "2023", "2024"], 3)


@tool
def look_up(year):
    return {"2022": 10, "2023": 20, "2024": 12}[year]


@model
def final_answer(values):
    return sum(values) + (random.randint(1, 9) if random.random() < 0.3 else 0)


def research_agent(question):
    return final_answer([look_up(year) for year in plan(question)])


# ── Two agents without a guilty step: a prompt that nearly always goes wrong, and a plain bug ──

@model
def draft(request):
    return "word " * 30 if random.random() < 0.95 else "short"


@model
def polish(text):
    return text.strip()


def agent_with_a_bad_prompt(request):
    return polish(draft(request))


def agent_with_a_bug(request):
    return polish(draft(request)) + "\0"


class Case(NamedTuple):
    agent: Callable
    failed: Callable
    mistake: str
    hidden_in: str | None


AGENTS = {
    "Email assistant": Case(email_assistant, lambda run: "Thursday" not in run.result, "Reads the wrong day", "read_mail"),
    "Coding agent": Case(coding_agent, lambda run: not run.result, "Edits the wrong file", "choose_file"),
    "Research agent": Case(research_agent, lambda run: run.result != 42, "Makes up a number", "final_answer"),
    "Agent with a bad prompt": Case(agent_with_a_bad_prompt, lambda run: len(run.result) > 50, "Told to do the wrong thing", None),
    "Agent with a bug in its code": Case(agent_with_a_bug, lambda run: "\0" in run.result, "Fails every time", None),
}


def search(name: str, seed: int) -> tuple[str | None, str]:
    """Record runs until one fails, then ask Fathom why."""
    case = AGENTS[name]
    random.seed(seed)
    recording = record(case.agent, "go")
    while not case.failed(recording):
        recording = record(case.agent, "go")
    cause = find_cause(recording, case.failed, seed=seed)
    return cause.step.name if cause.step else None, cause.explanation


def as_markdown(answers: dict[str, list[tuple[str | None, str]]]) -> str:
    show = lambda step: f"`{step}`" if step else "no single step"
    out = ["| Agent | Hidden mistake | Right answer | Fathom gave it |", "|---|---|---|---|"]
    for name, case in AGENTS.items():
        right = sum(step == case.hidden_in for step, _ in answers[name])
        out.append(f"| {name} | {case.mistake} | {show(case.hidden_in)} | {right} of {len(answers[name])} |")
    out += ["", "What it said the first time:", ""]
    out += [f"- **{name}:** {answers[name][0][1]}" for name in AGENTS]
    return "\n".join(out)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    jobs = [(name, seed) for name in AGENTS for seed in range(TRIES)]
    with ProcessPoolExecutor(max_workers=4) as pool:
        found = list(pool.map(search, *zip(*jobs), chunksize=10))
    print(as_markdown({name: [a for (n, _), a in zip(jobs, found) if n == name] for name in AGENTS}))


if __name__ == "__main__":
    main()
