"""Async agents used through the plain functions, `record` and `find_cause`, from ordinary code."""

import asyncio
import random
import time

import httpx
import pytest

from fathom_sdk import ReplayError, attempt, fathom_trace, find_cause, record, record_async
from fathom_sdk.loops import pause


def test_a_connection_that_stays_open_can_be_used_by_every_run(client, backend):
    """The OpenAI and Anthropic clients keep connections open, and those belong to one event loop."""
    http = httpx.AsyncClient()

    @fathom_trace(client=client, kind="llm_call")
    async def think(prompt):
        reply = await http.post(backend.url + "/model", json={"id": prompt})
        return random.choice([reply.json()["id"], "bad"])

    async def agent():
        return await think("good")

    for _ in range(4):
        recording = record(agent)
        assert recording.error is None
        assert recording.replay(0).error is None
    while recording.result != "bad":
        recording = record(agent)
    assert find_cause(recording, lambda run: run.result != "good", seed=1).step.name == "think"
    record(http.aclose)


def test_an_agent_may_start_its_own_event_loop(client):
    @fathom_trace(client=client, kind="llm_call")
    async def think(topic):
        await asyncio.sleep(0)
        return f"{topic}!"

    async def work():
        async def twice(topic):
            return await think(await think(topic))

        return await asyncio.gather(twice("a"), twice("b"))

    recording = record(lambda: asyncio.run(work()))
    assert recording.error is None
    assert recording.result == ["a!!", "b!!"]
    assert recording.certify().exact
    assert len(recording.replay(from_step=2).live) == 2


async def test_a_recording_made_in_ordinary_code_replays_inside_an_event_loop(client):
    @fathom_trace(client=client, kind="llm_call")
    async def think(topic):
        return f"{topic}!"

    async def agent():
        return await think("a")

    recording = await asyncio.to_thread(record, agent)
    assert (await recording.certify_async()).exact
    with pytest.raises(ReplayError, match="_async"):
        record(agent)
    assert (await record_async(agent)).result == "a!"


def test_work_the_agent_left_behind_does_not_go_on_in_the_next_run(client):
    seen = []

    async def later():
        await asyncio.sleep(0.01)
        seen.append("late")

    async def agent():
        asyncio.get_running_loop().keep = asyncio.create_task(later())

    async def wait():
        await asyncio.sleep(0.03)

    record(agent)
    record(wait)
    assert seen == []


def test_waiting_for_the_model_works_without_an_event_loop():
    started = time.perf_counter()
    with pytest.raises(StopIteration):
        pause(0.02).send(None)
    assert time.perf_counter() - started >= 0.015
    assert attempt._sleep is pause
