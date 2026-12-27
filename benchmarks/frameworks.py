"""Real LangChain and LangGraph agents, each with a mistake hidden in a known place. Does `find_cause` name it?

No step is marked by hand: `trace_langchain` finds them all. The chat model is a stand-in that draws from `random`, so
this tests the connection and the method, not a large model.

    pip install -e ".[dev]"
    python -m benchmarks.frameworks > benchmarks/results/frameworks.md
"""

import operator
import random
import sys
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from typing import Annotated, NamedTuple, TypedDict

from langchain.agents import create_agent
from langchain_core.documents import Document
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from fathom_sdk import FathomClient, find_cause, record
from fathom_sdk.langchain import trace_langchain

TRIES = 100
trace_langchain(client=FathomClient(enabled=False), tools={"find_flights": "read", "weather": "read", "buy_ticket": "write"})


class Model(BaseChatModel):
    """Answers with what `think(messages)` returns: a text, or tool calls as (name, arguments)."""

    think: object

    @property
    def _llm_type(self):
        return "stand-in"

    def bind_tools(self, tools, **options):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **options):
        answer = self.think(messages)
        message = AIMessage(answer) if isinstance(answer, str) else AIMessage("", tool_calls=[
            {"name": name, "args": args, "id": f"call-{random.getrandbits(32)}"} for name, args in answer])
        return ChatResult(generations=[ChatGeneration(message=message)])


# ── Travel agent (create_agent): two tools at once, then a purchase. Sometimes it buys the expensive ticket ──

@tool
def find_flights(city: str) -> str:
    """Find flights."""
    return "A for 90, B for 400"


@tool
def weather(city: str) -> str:
    """Tell the weather."""
    return "sunny"


@tool
def buy_ticket(flight: str) -> str:
    """Buy a ticket."""
    return f"bought {flight}"


def _travel(messages):
    done = [m.name for m in messages if isinstance(m, ToolMessage)]
    if not done:
        return [("weather", {"city": "Rome"}), ("find_flights", {"city": "Rome"})]
    if "buy_ticket" not in done:
        return [("buy_ticket", {"flight": "B" if random.random() < 0.3 else "A"})]
    return random.choice(["Done: ", "All set: "]) + messages[-1].content


_travel_agent = create_agent(Model(think=_travel), [find_flights, weather, buy_ticket])


def travel_agent():
    return _travel_agent.invoke({"messages": [HumanMessage("Fly me to Rome")]})["messages"][-1].content


# ── Report writer (LangGraph): three writers at the same time, and an editor who sometimes drops a part ──

class Report(TypedDict):
    parts: Annotated[list[str], operator.add]
    text: str


def _report(messages):
    task, _, text = messages[-1].content.partition(": ")
    if task == "write":
        return random.choice(["About ", "On "]) + text
    parts = text.split(" | ")
    return " | ".join(parts[:2] if random.random() < 0.3 else parts)


def _ask(text: str) -> str:
    return Model(think=_report).invoke(text).content


_graph = StateGraph(Report)
_graph.add_node("start", lambda state: {})
_graph.add_node("write", lambda state: {"parts": [_ask(f"write: {state['topic']}")]})
_graph.add_node("edit", lambda state: {"text": _ask("edit: " + " | ".join(state["parts"]))})
_graph.add_edge(START, "start")
_graph.add_conditional_edges("start", lambda state: [Send("write", {"topic": t}) for t in "abc"], ["write"])
_graph.add_edge("write", "edit")
_graph.add_edge("edit", END)
_report_graph = _graph.compile()


def report_writer():
    return _report_graph.invoke({"parts": []})["text"]


# ── Questions about documents (a chain): sometimes rewrites the question so that the wrong page is found ──

class Library(BaseRetriever):
    def _get_relevant_documents(self, query, *, run_manager):
        return [Document({"price": "It costs 20.", "size": "It is 3 m long."}[query])]


_rewrite = Model(think=lambda messages: "size" if random.random() < 0.35 else "price").with_config(run_name="rewrite")
_answer = Model(think=lambda messages: random.choice(["Sure. ", ""]) + messages[-1].content).with_config(run_name="answer")
_chain = _rewrite | RunnableLambda(lambda m: m.content) | Library() | RunnableLambda(lambda docs: docs[0].page_content) | _answer


def question_answerer():
    return _chain.invoke("How much is it?").content


# ── Travel agent with a bad prompt: it nearly always buys the expensive ticket, so no single step is to blame ──

def _spend(messages):
    done = [m.name for m in messages if isinstance(m, ToolMessage)]
    if "buy_ticket" not in done:
        return [("buy_ticket", {"flight": "B" if random.random() < 0.95 else "A"})]
    return messages[-1].content


_spender = create_agent(Model(think=_spend), [buy_ticket])


def agent_with_a_bad_prompt():
    return _spender.invoke({"messages": [HumanMessage("Fly me to Rome")]})["messages"][-1].content


class Case(NamedTuple):
    agent: Callable
    built_with: str
    failed: Callable
    mistake: str
    hidden_in: int | None  # the step, counted from 0


AGENTS = {
    "Travel agent": Case(travel_agent, "`create_agent`", lambda run: "bought B" in run.result, "Buys the wrong ticket", 3),
    "Report writer": Case(report_writer, "a LangGraph graph", lambda run: run.result.count("|") != 2, "Drops a part", 3),
    "Question answerer": Case(question_answerer, "a chain with a retriever", lambda run: "20" not in run.result, "Looks up the wrong thing", 0),
    "Agent with a bad prompt": Case(agent_with_a_bad_prompt, "`create_agent`", lambda run: "bought B" in run.result, "Told to do the wrong thing", None),
}


def search(name: str, seed: int) -> tuple[int | None, str]:
    """Record runs until one fails, then ask Fathom why."""
    case = AGENTS[name]
    random.seed(seed)
    recording = record(case.agent)
    while not case.failed(recording):
        recording = record(case.agent)
    cause = find_cause(recording, case.failed, simulate={"buy_ticket": lambda flight: f"bought {flight}"}, seed=seed)
    return cause.step.index if cause.step else None, cause.explanation


def as_markdown(answers: dict[str, list[tuple[int | None, str]]]) -> str:
    out = ["| Agent | Built with | Hidden mistake | Right answer | Fathom gave it |", "|---|---|---|---|---|"]
    for name, case in AGENTS.items():
        right = sum(step == case.hidden_in for step, _ in answers[name])
        where = "no single step" if case.hidden_in is None else f"step {case.hidden_in + 1}"
        out.append(f"| {name} | {case.built_with} | {case.mistake} | {where} | {right} of {len(answers[name])} |")
    out += ["", "What it said the first time (`steps[0]` is step 1):", ""]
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
