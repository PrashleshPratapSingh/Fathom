"""One line must be enough to record and replay real agents of the OpenAI Agents SDK."""

import json

import pytest

# Not just "agents": this repository has a folder of that name.
pytest.importorskip("agents.models.interface", reason="the OpenAI Agents SDK is not installed")

from agents import Agent, ModelResponse, Runner, function_tool, set_tracing_disabled
from agents.models.interface import Model
from agents.usage import Usage
from openai.types.responses import (
    Response,
    ResponseCompletedEvent,
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)

from fathom_sdk import Change, find_cause, record, record_async
from fathom_sdk.openai_agents import trace_openai_agents

set_tracing_disabled(True)
EFFECTS = {"search_hotels": "read", "book_hotel": "write"}


class Script(Model):
    """A model that answers with what `think(input)` returns: a text, or tool calls as (name, arguments)."""

    model = "script-1"

    def __init__(self, think):
        self.think, self.asked = think, []

    def answer(self, input):
        self.asked.append(input)
        answer = self.think(input)
        if isinstance(answer, str):
            text = ResponseOutputText(text=answer, type="output_text", annotations=[])
            return [ResponseOutputMessage(id=f"m{len(self.asked)}", role="assistant", type="message", status="completed", content=[text])]
        return [
            ResponseFunctionToolCall(name=name, arguments=json.dumps(asked), call_id=f"call-{id(self)}-{len(self.asked)}-{i}", type="function_call")
            for i, (name, asked) in enumerate(answer)
        ]

    async def get_response(self, system_instructions, input, *args, **options):
        usage = Usage(requests=1, input_tokens=7, output_tokens=3, total_tokens=10)
        return ModelResponse(output=self.answer(input), usage=usage, response_id=None)

    async def stream_response(self, system_instructions, input, *args, **options):
        response = Response(
            id="r", created_at=0, model="script-1", object="response", output=self.answer(input), parallel_tool_calls=True,
            tool_choice="auto", tools=[], usage=None,
        )  # fmt: skip
        yield ResponseCompletedEvent(response=response, sequence_number=0, type="response.completed")


def results(input):
    return [item["output"] for item in input if isinstance(item, dict) and item.get("type") == "function_call_output"]


class Hotel:
    def __init__(self, choose=lambda: "Ritz"):
        self.searched, self.booked = [], []

        @function_tool
        def search_hotels(city: str) -> str:
            """Find hotels."""
            self.searched.append(city)
            return f"Ritz, Savoy in {city} (search {len(self.searched)})"

        @function_tool
        async def book_hotel(name: str) -> str:
            """Book a hotel."""
            self.booked.append(name)
            return f"booked {name}"

        def think(input):
            done = results(input) if isinstance(input, list) else []
            if not done:
                return [("search_hotels", {"city": "Paris"})]
            if len(done) == 1:
                return [("book_hotel", {"name": choose()})]
            return f"Done, {done[-1]}."

        self.model = Script(think)
        self.agent = Agent(name="travel", instructions="Book a hotel.", tools=[search_hotels, book_hotel], model=self.model)


def ask(agent):
    return Runner.run_sync(agent, "go").final_output


async def ask_async(agent):
    return (await Runner.run(agent, "go")).final_output


async def ask_streamed(agent):
    run = Runner.run_streamed(agent, "go")
    async for _ in run.stream_events():
        pass
    return run.final_output


def steps(recording):
    return [(step.name, step.kind, step.side_effects) for step in recording.steps]


ALL = [
    ("model", "llm_call", "none"),
    ("search_hotels", "tool_call", "read"),
    ("model", "llm_call", "none"),
    ("book_hotel", "tool_call", "write"),
    ("model", "llm_call", "none"),
]


def test_every_model_and_tool_call_is_a_step(client, backend):
    trace_openai_agents(client=client, tools=EFFECTS)
    hotel = Hotel()
    recording = record(ask, hotel.agent)
    assert recording.result == "Done, booked Ritz."
    assert steps(recording) == ALL
    assert recording.steps[0].input == {"instructions": "Book a hotel.", "input": "go", "tools": ["search_hotels", "book_hotel"]} or (
        recording.steps[0].input["input"][0]["content"] == "go"
    )
    assert recording.steps[1].input == {"city": "Paris"}
    assert recording.steps[1].output == "Ritz, Savoy in Paris (search 1)"
    assert recording.certify().exact
    client.flush()
    assert backend.spans[0]["token_count"] == 10
    assert backend.spans[0]["model_name"] == "script-1"


@pytest.mark.parametrize("how", [ask_async, ask_streamed])
async def test_async_and_streamed_runs_are_recorded_too(client, how):
    trace_openai_agents(client=client, tools=EFFECTS)
    hotel = Hotel()
    recording = await record_async(how, hotel.agent)
    assert recording.result == "Done, booked Ritz."
    assert steps(recording) == ALL
    assert (await recording.certify_async()).exact
    replay = await recording.replay_async(2, simulate={"book_hotel": lambda name: f"pretended {name}"})
    assert replay.result == "Done, pretended Ritz."
    assert hotel.booked == ["Ritz"]


def test_a_replay_stops_before_a_tool_that_writes(client):
    trace_openai_agents(client=client, tools=EFFECTS)
    hotels = iter(["Ritz", "Savoy"])
    hotel = Hotel(choose=lambda: next(hotels))
    replay = record(ask, hotel.agent).replay(0)
    assert replay.stopped_at.name == "book_hotel" and replay.stopped_at.input == {"name": "Savoy"}
    assert hotel.booked == ["Ritz"]


def test_arguments_and_answers_can_be_edited(client):
    trace_openai_agents(client=client, tools={"search_hotels": "read", "book_hotel": "none"})
    hotel = Hotel()
    recording = record(ask, hotel.agent)
    assert recording.replay(3, Change(input={"name": "Savoy"})).result == "Done, booked Savoy."
    assert recording.replay(3, Change(output="sold out")).result == "Done, sold out."
    asked_anew = recording.replay(4, Change(input={"input": "something else"}))
    assert [call.step.name for call in asked_anew.calls] == ["model", "search_hotels", "model"]


def test_the_guilty_model_call_is_found(client):
    import random

    trace_openai_agents(client=client, tools=EFFECTS)
    hotel = Hotel(choose=lambda: "Dump" if random.random() < 0.4 else "Ritz")
    random.seed(2)
    bad = lambda run: "Dump" in str(run.result)
    while not bad(recording := record(ask, hotel.agent)):
        pass
    cause = find_cause(recording, bad, simulate={"book_hotel": lambda name: f"booked {name}"}, seed=1)
    assert cause.step.index == 2
    assert cause.proven


def test_a_failing_tool_is_told_to_the_model_as_usual(client):
    @function_tool
    def shaky() -> str:
        """Fails."""
        raise RuntimeError("no connection")

    def think(input):
        return "It said: " + results(input)[0] if isinstance(input, list) and results(input) else [("shaky", {})]

    agent = Agent(name="a", tools=[shaky], model=Script(think))
    without = ask(agent)
    trace_openai_agents(client=client, tools={"shaky": "read"})
    recording = record(ask, agent)
    assert recording.result == without
    assert "error occurred" in recording.result
    assert recording.certify().exact


def test_an_agent_used_as_a_tool_shows_its_own_steps(client):
    trace_openai_agents(client=client, tools=EFFECTS)
    helper = Agent(name="helper", model=Script(lambda input: "42"))

    def think(input):
        return results(input)[0] if isinstance(input, list) and results(input) else [("ask_helper", {"input": "?"})]

    boss = Agent(name="boss", tools=[helper.as_tool("ask_helper", "Ask.")], model=Script(think))
    recording = record(ask, boss)
    assert recording.result == "42"
    assert [step.name for step in recording.steps] == ["model", "ask_helper", "model", "model"]
    assert recording.replay(2).result == "42"


def test_a_model_that_passes_calls_on_is_one_step(client):
    trace_openai_agents(client=client)
    inner = Script(lambda input: "hello")

    class Router(Model):  # made after tracing was turned on
        async def get_response(self, *args, **options):
            return await inner.get_response(*args, **options)

        def stream_response(self, *args, **options):
            return inner.stream_response(*args, **options)

    recording = record(ask, Agent(name="a", model=Router()))
    assert [step.name for step in recording.steps] == ["model"]


def test_a_wrong_side_effect_is_refused(client):
    with pytest.raises(ValueError, match="unknown side effects"):
        trace_openai_agents(client=client, tools={"search": "reads"})
