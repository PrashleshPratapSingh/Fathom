"""Traced functions that yield, as model calls do when they stream."""

import pytest

from fathom_sdk import Change, fathom_trace, record, record_async


@pytest.fixture
def talk(client):
    """Yields a sentence word by word and counts how often it really ran."""

    @fathom_trace(client=client, kind="llm_call")
    def talk(text):
        talk.runs += 1
        for word in text.split():
            yield word

    talk.runs = 0
    return talk


@pytest.fixture
def shout(client):
    @fathom_trace(client=client)
    def shout(word):
        return word.upper()

    return shout


def test_pieces_arrive_one_by_one_and_end_up_in_one_span(talk, client, backend):
    stream = talk("a b c")
    assert talk.runs == 0  # like any generator, it starts when it is read
    assert next(stream) == "a"
    assert list(stream) == ["b", "c"]
    client.shutdown()
    [span] = backend.spans
    assert (span["name"], span["status"], span["output_data"]) == ("talk", "completed", {"result": ["a", "b", "c"]})


def test_steps_made_while_reading_are_not_children_of_the_stream(talk, shout, client, backend):
    @fathom_trace(client=client)
    def agent():
        return [shout(word) for word in talk("a b")]

    agent()
    client.shutdown()
    parents = {span["name"]: span["parent_span_id"] for span in backend.spans}
    agent_id = next(span["id"] for span in backend.spans if span["name"] == "agent")
    assert parents == {"agent": None, "talk": agent_id, "shout": agent_id}


def test_a_stream_that_is_not_read_to_the_end_keeps_what_was_read(talk, client, backend):
    for _ in talk("a b c"):
        break
    client.shutdown()
    [span] = backend.spans
    assert (span["status"], span["output_data"]) == ("completed", {"result": ["a"]})


def test_an_error_in_the_middle_reaches_the_reader_and_the_span(client, backend):
    @fathom_trace(client=client)
    def broken():
        yield 1
        raise ValueError("connection lost")

    with pytest.raises(ValueError, match="connection lost"):
        list(broken())
    client.shutdown()
    assert backend.spans[0]["status"] == "failed"


def test_token_use_is_read_from_the_last_piece_that_reports_it(client, backend):
    @fathom_trace(client=client, kind="llm_call")
    def reply():
        yield {"text": "hi", "usage": None}
        yield {"text": "", "model": "m-1", "usage": {"prompt_tokens": 5, "completion_tokens": 2}}

    list(reply())
    client.shutdown()
    assert (backend.spans[0]["token_count"], backend.spans[0]["model_name"]) == (7, "m-1")


def test_a_stream_is_one_step_that_can_be_restored_and_changed(talk, shout):
    def agent():
        return [shout(word) for word in talk("a b")]

    recording = record(agent)
    assert [step.name for step in recording.steps] == ["talk", "shout", "shout"]
    assert recording.replay(2).result == ["A", "B"]
    assert talk.runs == 1
    assert recording.replay(0).result == ["A", "B"]
    assert talk.runs == 2
    assert recording.replay(0, Change(output=["x"])).result == ["X"]


def test_a_return_value_would_be_lost_so_it_is_refused(client):
    @fathom_trace(client=client)
    def counted():
        yield 1
        return "one item"

    error = record(lambda: list(counted())).error
    assert isinstance(error, TypeError) and "counted" in str(error)


async def test_async_streams(client, backend, shout):
    @fathom_trace(client=client, kind="llm_call")
    async def talk(text):
        for word in text.split():
            yield word

    @fathom_trace(client=client)
    async def agent():
        return [shout(word) async for word in talk("a b")]

    assert await agent() == ["A", "B"]
    recording = await record_async(agent)
    replay = await recording.replay_async(next(s.index for s in recording.steps if s.name == "shout"))
    assert replay.result == ["A", "B"]
    client.shutdown()
    first = [span for span in backend.spans if span["run_id"] != str(recording.run_id)]
    agent_id = next(span["id"] for span in first if span["name"] == "agent")
    assert {span["parent_span_id"] for span in first if span["name"] != "agent"} == {agent_id}
