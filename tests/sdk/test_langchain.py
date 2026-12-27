"""One line must be enough to record and replay real LangChain and LangGraph agents."""

import inspect
import operator
import time
from typing import Annotated, TypedDict

import pytest

pytest.importorskip("langchain", reason="LangChain is not installed")

from langchain.agents import create_agent
from langchain.tools import InjectedState, ToolRuntime
from langchain_core.documents import Document
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.retrievers import BaseRetriever
from langchain_core.tools import BaseTool, InjectedToolCallId, StructuredTool, tool
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send

from fathom_sdk import Change, Recording, fail_rate, find_cause, record, record_async
from fathom_sdk.langchain import trace_langchain


class Script(BaseChatModel):
    """A chat model that answers with what `think(messages)` returns: a text, or tool calls as (name, arguments)."""

    think: object
    asked: list = []

    @property
    def _llm_type(self):
        return "script"

    def bind_tools(self, tools, **options):
        return self.bind(tools=[t.name for t in tools])

    def _generate(self, messages, stop=None, run_manager=None, **options):
        self.asked.append(messages)
        answer = self.think(messages)
        if isinstance(answer, str):
            message = AIMessage(answer)
        else:  # every call gets a new id, as from a real model
            calls = [{"name": n, "args": a, "id": f"call-{len(self.asked)}-{i}"} for i, (n, a) in enumerate(answer)]
            message = AIMessage("", tool_calls=calls)
        message.usage_metadata = {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}
        message.response_metadata = {"model_name": "script-1"}
        return ChatResult(generations=[ChatGeneration(message=message)])


class Talker(Script):
    def _stream(self, messages, stop=None, run_manager=None, **options):
        self.asked.append(messages)
        for word in self.think(messages).split():
            yield ChatGenerationChunk(message=AIMessageChunk(word))


def script(think, kind=Script):
    return kind(think=think, asked=[])


def ask(agent, text="go"):
    return agent.invoke({"messages": [{"role": "user", "content": text}]})["messages"][-1].content


def steps(recording):
    return [(step.name, step.kind, step.side_effects) for step in recording.steps]


class Hotel:
    """An agent that searches for hotels and books the first one it likes."""

    def __init__(self, choose=lambda messages: "Ritz"):
        self.searched, self.booked = [], []

        @tool
        def search_hotels(city: str) -> str:
            """Find hotels."""
            self.searched.append(city)
            return f"Ritz, Savoy in {city} (search {len(self.searched)})"

        @tool
        def book_hotel(name: str) -> str:
            """Book a hotel."""
            self.booked.append(name)
            return f"booked {name}"

        def think(messages):
            done = [m.name for m in messages if isinstance(m, ToolMessage)]
            if "search_hotels" not in done:
                return [("search_hotels", {"city": "Paris"})]
            if "book_hotel" not in done:
                return [("book_hotel", {"name": choose(messages)})]
            return f"Done, {messages[-1].content}."

        self.model = script(think)
        self.agent = create_agent(self.model, [search_hotels, book_hotel])


EFFECTS = {"search_hotels": "read", "book_hotel": "write"}


def test_every_model_and_tool_call_of_an_agent_is_a_step(client, backend):
    trace_langchain(client=client, tools=EFFECTS)
    hotel = Hotel()
    recording = record(ask, hotel.agent)
    assert recording.result == "Done, booked Ritz."
    assert steps(recording) == [
        ("model", "llm_call", "none"),
        ("search_hotels", "tool_call", "read"),
        ("model", "llm_call", "none"),
        ("book_hotel", "tool_call", "write"),
        ("model", "llm_call", "none"),
    ]
    assert recording.steps[0].input == {"messages": [{"role": "user", "content": "go"}], "tools": ["search_hotels", "book_hotel"]}
    assert recording.steps[1].input == {"city": "Paris"}
    assert recording.steps[1].output == "Ritz, Savoy in Paris (search 1)"
    client.flush()
    span = backend.spans[0]
    assert (span["token_count"], span["model_name"]) == (10, "script-1")


def test_an_agent_can_be_recorded_directly(client):
    """A compiled graph only works as the object it is: a copy of it would break."""
    trace_langchain(client=client, tools=EFFECTS)
    hotel = Hotel()
    recording = record(hotel.agent.invoke, {"messages": [{"role": "user", "content": "go"}]})
    assert recording.result["messages"][-1].content == "Done, booked Ritz."
    assert recording.replay(1).result["messages"][-1].content == "Done, booked Ritz."
    assert len(hotel.searched) == 2


def test_restoring_every_step_is_exact(client):
    """LangGraph gives every message a random id. That must not look like a change."""
    trace_langchain(client=client, tools=EFFECTS)
    hotel = Hotel()
    certificate = record(ask, hotel.agent).certify()
    assert certificate.exact, certificate
    assert (len(hotel.model.asked), hotel.searched, hotel.booked) == (3, ["Paris"], ["Ritz"])


def test_a_replay_starts_at_any_step_and_never_books_again(client):
    trace_langchain(client=client, tools=EFFECTS)
    hotel = Hotel()
    recording = record(ask, hotel.agent)
    replay = recording.replay(1)
    assert len(hotel.searched) == 2 and hotel.booked == ["Ritz"]
    assert [call.how for call in replay.calls] == ["ran", "ran", "reused", "ran"]
    assert replay.result == "Done, booked Ritz."


def test_answers_carry_the_id_of_the_call_they_belong_to(client):
    """Model servers refuse a conversation in which a tool answers a call that nobody made."""
    trace_langchain(client=client, tools=EFFECTS)
    hotel = Hotel()
    recording = record(ask, hotel.agent)
    recording.replay(0)  # new ids from the first call on, and the booking is restored
    *_, call, answer = hotel.model.asked[-1]
    assert call.tool_calls[0]["id"] == answer.tool_call_id != recording.steps[2].output.tool_calls[0]["id"]


def test_a_different_write_stops_unless_there_is_a_stand_in(client):
    trace_langchain(client=client, tools=EFFECTS)
    names = iter(["Ritz", "Savoy", "Savoy"])
    hotel = Hotel(choose=lambda messages: next(names))
    recording = record(ask, hotel.agent)
    replay = recording.replay(2)
    assert replay.stopped_at.name == "book_hotel" and replay.stopped_at.input == {"name": "Savoy"}
    replay = recording.replay(2, simulate={"book_hotel": lambda name: f"pretended {name}"})
    assert replay.result == "Done, pretended Savoy."
    assert hotel.booked == ["Ritz"]


def test_a_tool_that_was_not_mentioned_is_held_back(client):
    trace_langchain(client=client)
    hotel = Hotel()
    recording = record(ask, hotel.agent)
    assert {step.side_effects for step in recording.steps if step.kind == "tool_call"} == {"unknown"}
    recording.replay(1)
    assert hotel.searched == ["Paris"]  # the same call gives the recorded answer, without searching


def test_unknown_effects_are_refused(client):
    with pytest.raises(ValueError, match="readonly"):
        trace_langchain(client=client, tools={"search_hotels": "readonly"})


def test_outputs_and_questions_can_be_changed(client):
    trace_langchain(client=client, tools=EFFECTS)
    hotel = Hotel()
    recording = record(ask, hotel.agent)
    replay = recording.replay(1, Change(output="nothing found"))
    assert hotel.model.asked[3][-1].content == "nothing found"
    assert replay.result == "Done, booked Ritz."
    recording.replay(1, Change(input={"city": "Rome"}))
    assert hotel.searched[-1] == "Rome"
    question = recording.steps[4].input["messages"]
    question[0] = {"role": "user", "content": "be brief"}
    recording.replay(4, Change(input={"messages": question}))
    first, *rest = hotel.model.asked[-1]
    assert first == HumanMessage("be brief")
    assert [type(m).__name__ for m in rest] == ["AIMessage", "ToolMessage"] * 2


def test_parallel_tools_are_told_apart(client):
    trace_langchain(client=client, tools={"look_up": "read"})
    delays = {"a": 0.04, "b": 0.0, "c": 0.02}

    @tool
    def look_up(word: str) -> str:
        """Look a word up."""
        time.sleep(delays[word])
        return f"meaning of {word}"

    def think(messages):
        found = [m.content for m in messages if isinstance(m, ToolMessage)]
        return ", ".join(found) if found else [("look_up", {"word": w}) for w in "abc"]

    recording = record(ask, create_agent(script(think), [look_up]))
    assert sorted(step.input["word"] for step in recording.steps[1:4]) == ["a", "b", "c"]
    delays.update(a=0.0, c=0.04)  # they now arrive in another order
    assert recording.certify().exact
    assert recording.replay(2).result == "meaning of a, meaning of b, meaning of c"


async def test_async_agents(client):
    trace_langchain(client=client, tools={"look_up": "read"})
    looked_up = []

    @tool
    async def look_up(word: str) -> str:
        """Look a word up."""
        looked_up.append(word)
        return f"meaning of {word}"

    def think(messages):
        found = [m.content for m in messages if isinstance(m, ToolMessage)]
        return ", ".join(found) if found else [("look_up", {"word": w}) for w in "abc"]

    agent = create_agent(script(think), [look_up])

    async def run():
        return (await agent.ainvoke({"messages": [HumanMessage("go")]}))["messages"][-1].content

    recording = await record_async(run)
    assert [step.name for step in recording.steps] == ["model", "look_up", "look_up", "look_up", "model"]
    assert (await recording.certify_async()).exact
    assert looked_up == ["a", "b", "c"]
    assert (await recording.replay_async(4)).result == recording.result


def test_models_in_a_graph_are_named_after_their_node(client):
    """Also when a node starts several workers at once."""
    trace_langchain(client=client)
    model = script(lambda messages: messages[-1].content.upper())
    delays = {"a": 0.03, "b": 0.0}

    class State(TypedDict):
        topics: list[str]
        parts: Annotated[list[str], operator.add]
        text: str

    def write(state):
        time.sleep(delays[state["topic"]])
        return {"parts": [model.invoke(f"write {state['topic']}").content]}

    graph = StateGraph(State)
    graph.add_node("plan", lambda state: {"topics": model.invoke("a b").content.lower().split()})
    graph.add_node("write", write)
    graph.add_node("join", lambda state: {"text": model.invoke(" ".join(state["parts"])).content})
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", lambda state: [Send("write", {"topic": t}) for t in state["topics"]], ["write"])
    graph.add_edge("write", "join")
    graph.add_edge("join", END)
    app = graph.compile()

    recording = record(lambda: app.invoke({"topics": [], "parts": []})["text"])
    assert [step.name for step in recording.steps] == ["plan", "write", "write", "join"]
    assert recording.result == "WRITE A WRITE B"
    delays.update(a=0.0, b=0.03)
    assert recording.certify().exact


def test_a_name_given_to_a_call_is_used(client):
    trace_langchain(client=client)
    critic = script(lambda messages: "fine").with_config(run_name="critic")
    assert [step.name for step in record(lambda: critic.invoke("text").content).steps] == ["critic"]


@pytest.mark.parametrize("kind", [Script, Talker])
def test_streams(client, kind):
    trace_langchain(client=client)
    model = script(lambda messages: "one two", kind)
    recording = record(lambda: "|".join(piece.content for piece in model.stream("count")))
    assert recording.result.rstrip("|") == {"Script": "one two", "Talker": "one|two"}[kind.__name__]
    assert [step.name for step in recording.steps] == ["model"]  # a model that cannot stream answers in one piece
    assert recording.certify().exact
    assert len(model.asked) == 1


def test_tools_that_update_the_state_themselves(client):
    trace_langchain(client=client, tools={"remember": "none"})

    @tool
    def remember(fact: str, tool_call_id: Annotated[str, InjectedToolCallId]):
        """Remember a fact."""
        return Command(update={"messages": [ToolMessage(f"remembered {fact}", tool_call_id=tool_call_id)]})

    model = script(lambda messages: messages[-1].content if isinstance(messages[-1], ToolMessage) else [("remember", {"fact": "x"})])
    recording = record(ask, create_agent(model, [remember]))
    assert recording.result == "remembered x"
    assert recording.steps[1].input == {"fact": "x"}  # without what LangChain passes in by itself
    assert recording.certify().exact
    recording.replay(0)
    *_, call, answer = model.asked[-1]
    assert call.tool_calls[0]["id"] == answer.tool_call_id


def test_a_tool_that_raises(client):
    trace_langchain(client=client, tools={"look_up": "read"})

    @tool
    def look_up(word: str) -> str:
        """Look a word up."""
        raise KeyError(word)

    agent = create_agent(script(lambda messages: [("look_up", {"word": "x"})]), [look_up])
    recording = record(ask, agent)
    assert isinstance(recording.error, KeyError) and isinstance(recording.steps[1].error, KeyError)
    assert recording.certify().exact


def test_retrievers(client):
    class Library(BaseRetriever):
        def _get_relevant_documents(self, query, *, run_manager):
            return [Document(f"about {query}")]

    trace_langchain(client=client)
    recording = record(lambda: Library().invoke("cats")[0].page_content)
    assert steps(recording) == [("Library", "retrieval", "read")]
    assert recording.steps[0].input == {"query": "cats"}
    assert recording.certify().exact


def test_an_agent_with_a_memory_gets_a_new_thread_in_every_run(client):
    trace_langchain(client=client)
    agent = create_agent(script(lambda messages: f"{len(messages)} messages"), [], checkpointer=InMemorySaver())
    count = iter(range(100))

    def run():
        return agent.invoke({"messages": [HumanMessage("hi")]}, {"configurable": {"thread_id": str(next(count))}})["messages"][-1].content

    recording = record(run)
    assert recording.certify().exact
    assert recording.replay(0).result == "1 messages"


def test_a_recording_can_be_saved_and_loaded(client, tmp_path):
    trace_langchain(client=client, tools=EFFECTS)
    hotel = Hotel()
    agent = lambda: ask(hotel.agent)
    record(agent).save(tmp_path / "run.json")
    recording = Recording.load(tmp_path / "run.json", agent)
    assert recording.certify().exact
    assert recording.replay(4).result == "Done, booked Ritz."


def test_calling_it_twice_does_not_count_twice(client):
    trace_langchain(client=client)
    trace_langchain(client=client, tools=EFFECTS)
    assert len(record(ask, Hotel().agent).steps) == 5


def test_a_real_client_library(client, server):
    asked, settings = server
    trace_langchain(client=client)
    llm = ChatOpenAI(model="small", max_retries=0, **settings)
    recording = record(lambda: llm.invoke(llm.invoke("a").content).content)
    assert recording.result == "word 2"
    assert recording.replay(1).result == "word 3"
    assert asked[2]["messages"][0]["content"] == "word 1"


def test_find_cause_names_the_step_with_the_hidden_mistake(client):
    """The model sometimes chooses a hotel that is full."""
    import random

    trace_langchain(client=client, tools=EFFECTS)
    rng = random.Random(1)
    hotel = Hotel(choose=lambda messages: "Savoy" if rng.random() < 0.3 else "Ritz")
    failed = lambda run: "Savoy" in run.result
    recording = record(ask, hotel.agent)
    while not failed(recording):
        recording = record(ask, hotel.agent)
    bookings = len(hotel.booked)
    cause = find_cause(recording, failed, simulate={"book_hotel": lambda name: f"booked {name}"}, seed=1)
    assert cause.proven and cause.step.index == 2
    assert len(hotel.booked) == bookings


def test_the_wrapped_methods_are_what_they_were(client):
    trace_langchain(client=client)
    assert inspect.iscoroutinefunction(BaseChatModel.ainvoke) and inspect.isasyncgenfunction(BaseChatModel.astream)
    assert inspect.iscoroutinefunction(BaseTool.arun) and inspect.iscoroutinefunction(BaseRetriever.ainvoke)
    assert not inspect.iscoroutinefunction(BaseTool.run)


def test_batches_and_replays_side_by_side(client):
    trace_langchain(client=client)
    model = script(lambda messages: messages[-1].content.upper())
    recording = record(lambda: "".join(m.content for m in model.batch(["a", "b", "c"])))
    assert recording.result == "ABC" and len(recording.steps) == 3
    assert recording.certify().exact
    assert fail_rate(recording, lambda run: run.result != "ABC", replays=6, parallel=3) == 0


async def test_an_async_stream_and_an_async_retriever(client):
    class Library(BaseRetriever):
        def _get_relevant_documents(self, query, *, run_manager):
            return [Document(f"about {query}")]

    trace_langchain(client=client)
    model = script(lambda messages: "one two", Script)

    async def run():
        pieces = [piece.content async for piece in model.astream("count")]
        return pieces + [d.page_content for d in await Library().ainvoke("cats")]

    recording = await record_async(run)
    assert recording.result == ["one two", "about cats"]
    assert [step.name for step in recording.steps] == ["model", "Library"]
    assert (await recording.certify_async()).exact


def test_an_unlisted_tool_that_blocks_the_search_is_explained(client):
    trace_langchain(client=client)
    names = iter(range(1000))
    hotel = Hotel(choose=lambda messages: f"Hotel {next(names)}")
    cause = find_cause(record(ask, hotel.agent), lambda run: True, seed=1)
    assert cause.blocked_by == "book_hotel"
    assert "does not know whether 'book_hotel' changes anything" in cause.explanation


def test_what_langchain_passes_in_is_not_shown_but_what_the_model_made_up_is(client):
    """A hidden argument could make two different writes look the same."""
    trace_langchain(client=client, tools={"note": "write", "remote": "write"})
    sent = []

    @tool
    def note(text: str, runtime: ToolRuntime, state: Annotated[dict, InjectedState]) -> str:
        """Write a note."""
        return f"{text}, after {len(runtime.state['messages'])} and {len(state['messages'])}"

    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    remote = StructuredTool(name="remote", description="From a server", args_schema=schema, func=lambda **a: sent.append(a) or "ok")

    def think(messages):
        if isinstance(messages[-1], ToolMessage):
            return messages[-2].content
        return [("note", {"text": "hi"}), ("remote", {"text": "hi", "extra": 1})]

    recording = record(lambda: [m.content for m in create_agent(script(think), [note, remote]).invoke(
        {"messages": [HumanMessage("go")]})["messages"] if isinstance(m, ToolMessage)])
    assert recording.result == ["hi, after 2 and 2", "ok"]
    inputs = {step.name: step.input for step in recording.steps if step.kind == "tool_call"}
    assert inputs == {"note": {"text": "hi"}, "remote": {"text": "hi", "extra": 1}}
    assert recording.certify().exact and sent == [{"text": "hi", "extra": 1}]
