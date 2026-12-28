"""One line must be enough to record and replay real CrewAI crews."""

import os
import random

import pytest

os.environ.update(CREWAI_DISABLE_TELEMETRY="true", CREWAI_TRACING_ENABLED="false", OTEL_SDK_DISABLED="true")
pytest.importorskip("crewai", reason="CrewAI is not installed")

from crewai import Agent, Crew, Task
from crewai.llms.base_llm import BaseLLM
from crewai.tools import tool

from fathom_sdk import Change, find_cause, record, record_async
from fathom_sdk.crewai import trace_crewai

EFFECTS = {"Search hotels": "read", "Book hotel": "write"}


class Script(BaseLLM):
    """A model that answers with what `think(texts)` returns, given the texts of all messages."""

    think: object = None

    def call(self, messages, tools=None, *args, **options):
        texts = messages if isinstance(messages, str) else " ".join(str(message.get("content")) for message in messages)
        return self.think(texts)

    async def acall(self, messages, *args, **options):
        return self.call(messages, *args, **options)

    def supports_function_calling(self):
        return False


class Hotel:
    def __init__(self, choose=lambda: "Ritz"):
        self.booked, self.choose = [], choose

    def crew(self):
        @tool("Search hotels")
        def search_hotels(city: str) -> str:
            """Find hotels."""
            return f"Ritz, Savoy in {city}"

        @tool("Book hotel")
        def book_hotel(name: str) -> str:
            """Book a hotel."""
            self.booked.append(name)
            return f"booked {name}"

        def think(texts):
            if "Ritz, Savoy in" not in texts:
                return 'Thought: look\nAction: search_hotels\nAction Input: {"city": "Paris"}'
            if "booked " not in texts and "pretended " not in texts:
                return f'Thought: book\nAction: book_hotel\nAction Input: {{"name": "{self.choose()}"}}'
            return "Thought: I now know the final answer\nFinal Answer: " + ("Dump" if "Dump" in texts else "Done")

        agent = Agent(
            role="Travel agent", goal="Book", backstory="Careful.", tools=[search_hotels, book_hotel],
            llm=Script(model="script-1", think=think), verbose=False,
        )  # fmt: skip
        task = Task(description="Book a hotel in Paris.", expected_output="A word.", agent=agent)
        return Crew(agents=[agent], tasks=[task], verbose=False)

    def run(self):
        return self.crew().kickoff().raw


def names(recording):
    return [step.name for step in recording.steps]


def test_every_model_and_tool_call_is_a_step(client, backend):
    trace_crewai(client=client, tools=EFFECTS)
    recording = record(Hotel().run)
    assert recording.result == "Done"
    assert names(recording) == ["model", "search_hotels", "model", "book_hotel", "model"]
    assert [step.side_effects for step in recording.steps[1::2]] == ["read", "write"]
    assert "Book a hotel in Paris." in str(recording.steps[0].input["messages"])
    assert recording.steps[1].input == {"city": "Paris"}
    assert recording.steps[1].output == "Ritz, Savoy in Paris"
    assert recording.certify().exact
    client.flush()
    assert backend.spans[0]["model_name"] == "script-1"


async def test_async_crews_are_recorded_too(client):
    trace_crewai(client=client, tools=EFFECTS)
    hotels = iter(["Ritz", "Savoy"])
    hotel = Hotel(choose=lambda: next(hotels))

    async def run():
        return (await hotel.crew().akickoff()).raw

    recording = await record_async(run)
    assert recording.result == "Done"
    assert names(recording) == ["model", "search_hotels", "model", "book_hotel", "model"]
    assert (await recording.replay_async(0)).stopped_at.name == "book_hotel"
    assert hotel.booked == ["Ritz"]


def test_a_replay_holds_back_what_writes_and_takes_edits(client):
    trace_crewai(client=client, tools=EFFECTS)
    hotels = iter(["Ritz", "Savoy", "Savoy"])
    hotel = Hotel(choose=lambda: next(hotels))
    recording = record(hotel.run)
    assert recording.replay(0).stopped_at.name == "book_hotel"
    assert recording.replay(0, simulate={"book_hotel": lambda name: f"pretended {name}"}).result == "Done"
    assert recording.replay(3, Change(output="booked Dump")).result == "Dump"
    assert hotel.booked == ["Ritz"]


def test_the_guilty_model_call_is_found(client):
    trace_crewai(client=client, tools=EFFECTS)
    hotel = Hotel(choose=lambda: "Dump" if random.random() < 0.4 else "Ritz")
    random.seed(2)
    bad = lambda run: run.result == "Dump"
    while not bad(recording := record(hotel.run)):
        pass
    cause = find_cause(recording, bad, simulate={"book_hotel": lambda name: f"booked {name}"}, seed=1)
    assert cause.step.index == 2
    assert cause.proven


def test_a_tool_used_directly_is_one_step(client):
    trace_crewai(client=client, tools={"add": "none"})

    @tool("add")
    def add(a: int, b: int) -> int:
        """Add."""
        return a + b

    recording = record(lambda: (add.run(1, 2), add.run(a=3, b=4), add.to_structured_tool().invoke({"a": 5, "b": 6})))
    assert recording.result == (3, 7, 11)
    assert [step.input for step in recording.steps] == [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}]
