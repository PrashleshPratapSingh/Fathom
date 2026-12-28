"""One line must be enough to record and replay real smolagents agents."""

import random

import pytest

pytest.importorskip("smolagents", reason="smolagents is not installed")

from smolagents import CodeAgent, Model, ToolCallingAgent, tool
from smolagents.models import ChatMessage, ChatMessageStreamDelta, MessageRole
from smolagents.monitoring import LogLevel, TokenUsage

from fathom_sdk import Change, find_cause, record
from fathom_sdk.smolagents import trace_smolagents

EFFECTS = {"search_hotels": "read", "book_hotel": "write"}


class Script(Model):
    """A model that answers with what `think(texts)` returns, given the texts of all messages."""

    def __init__(self, think):
        super().__init__(model_id="script-1")
        self.think, self.asked = think, []

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **options):
        self.asked.append(messages)
        text = self.think(" ".join(part["text"] for message in messages for part in message.content))
        return ChatMessage(MessageRole.ASSISTANT, text, token_usage=TokenUsage(7, 3))


class Talker(Script):
    def generate_stream(self, messages, **options):
        for word in self.generate(messages).content.split(" "):
            yield ChatMessageStreamDelta(content=word + " ")


class Hotel:
    def __init__(self, choose=lambda: "Ritz"):
        self.booked = []

        @tool
        def search_hotels(city: str) -> str:
            """Find hotels.

            Args:
                city: Where.
            """
            return f"Ritz, Savoy in {city}"

        @tool
        def book_hotel(name: str) -> str:
            """Book a hotel.

            Args:
                name: Which.
            """
            self.booked.append(name)
            return f"booked {name}"

        def call(tool_name, **asked):
            return f'Action: {{"name": "{tool_name}", "arguments": {str(asked).replace(chr(39), chr(34))}}}'

        def think(texts):
            if "Ritz, Savoy in" not in texts:
                return call("search_hotels", city="Paris")
            if "booked " not in texts and "pretended " not in texts:
                return call("book_hotel", name=choose())
            return call("final_answer", answer="Dump" if "Dump" in texts else "Done")

        def think_code(texts):
            code = f'found = search_hotels("Paris")\nanswer = book_hotel(name="{choose()}")\nfinal_answer(answer)'
            return f"Thought: go\n<code>\n{code}\n</code>"

        tools = [search_hotels, book_hotel]
        self.model = Script(think)
        self.agent = ToolCallingAgent(tools, self.model, verbosity_level=LogLevel.OFF)
        self.coder = CodeAgent(tools, Script(think_code), verbosity_level=LogLevel.OFF)


def names(recording):
    return [step.name for step in recording.steps]


def test_every_model_and_tool_call_is_a_step(client, backend):
    trace_smolagents(client=client, tools=EFFECTS)
    hotel = Hotel()
    recording = record(lambda: hotel.agent.run("go"))
    assert recording.result == "Done"
    assert names(recording) == ["model", "search_hotels", "model", "book_hotel", "model", "final_answer"]
    assert [step.side_effects for step in recording.steps[1::2]] == ["read", "write", "none"]
    first = recording.steps[0].input
    assert first["messages"][-1]["role"] == "user" and "go" in str(first["messages"][-1]["content"])
    assert first["tools"] == ["search_hotels", "book_hotel", "final_answer"]
    assert recording.steps[1].input == {"city": "Paris"}
    assert recording.certify().exact
    client.flush()
    assert (backend.spans[0]["token_count"], backend.spans[0]["model_name"]) == (10, "script-1")


def test_a_replay_holds_back_what_writes_and_takes_edits(client):
    trace_smolagents(client=client, tools=EFFECTS)
    hotels = iter(["Ritz", "Savoy", "Savoy"])
    hotel = Hotel(choose=lambda: next(hotels))
    recording = record(lambda: hotel.agent.run("go"))
    assert recording.replay(0).stopped_at.name == "book_hotel"
    assert recording.replay(0, simulate={"book_hotel": lambda name: f"pretended {name}"}).result == "Done"
    assert recording.replay(3, Change(output="booked Dump")).result == "Dump"
    assert hotel.booked == ["Ritz"]
    messages = [*recording.steps[4].input["messages"], {"role": "user", "content": [{"type": "text", "text": "Dump"}]}]
    assert recording.replay(4, Change(input={"messages": messages})).result == "Dump"
    assert hotel.model.asked[-1][0].role == MessageRole.SYSTEM  # the others are still what they were


def test_tools_called_from_written_code_are_steps(client):
    trace_smolagents(client=client, tools=EFFECTS)
    hotels = iter(["Ritz", "Savoy"])
    hotel = Hotel(choose=lambda: next(hotels))
    recording = record(lambda: hotel.coder.run("go"))
    assert recording.result == "booked Ritz"
    assert names(recording) == ["model", "search_hotels", "book_hotel", "final_answer"]
    assert recording.certify().exact
    assert recording.replay(0).stopped_at.name == "book_hotel"
    assert hotel.booked == ["Ritz"]


def test_a_streamed_answer_is_one_step(client):
    trace_smolagents(client=client, tools=EFFECTS)
    think = lambda texts: "Thought: go\n<code>\nfinal_answer(1 + 1)\n</code>"
    agent = CodeAgent([], Talker(think), stream_outputs=True, verbosity_level=LogLevel.OFF)
    recording = record(lambda: agent.run("go"))
    assert recording.result == 2
    assert names(recording) == ["model", "final_answer"]
    assert recording.certify().exact


def test_the_guilty_model_call_is_found(client):
    trace_smolagents(client=client, tools=EFFECTS)
    hotel = Hotel(choose=lambda: "Dump" if random.random() < 0.4 else "Ritz")
    random.seed(2)
    bad = lambda run: run.result == "Dump"
    while not bad(recording := record(lambda: hotel.agent.run("go"))):
        pass
    cause = find_cause(recording, bad, simulate={"book_hotel": lambda name: f"booked {name}"}, seed=1)
    assert cause.step.index == 2
    assert cause.proven
