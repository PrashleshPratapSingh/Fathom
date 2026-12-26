"""Agents that do several things at once with asyncio. Each branch must keep its own past."""

import asyncio
import random

import pytest

from fathom_sdk import fathom_trace, find_cause_async, record_async


@pytest.fixture
def chat(client):
    @fathom_trace(client=client, kind="llm_call")
    async def chat(prompt):
        await asyncio.sleep(0.001 * (1 + prompt.count("b")))
        return prompt + "!"

    return chat


async def test_branches_that_call_the_same_step_keep_their_own_results(chat):
    async def research(topic):
        return await chat(await chat(topic))

    async def agent():
        return await asyncio.gather(research("a"), research("b"))

    recording = await record_async(agent)
    assert recording.result == ["a!!", "b!!"]
    assert (await recording.certify_async()).exact
    assert (await recording.replay_async()).result == ["a!!", "b!!"]


async def test_steps_are_listed_branch_by_branch(chat):
    async def research(topic):
        await chat(await chat(topic))

    async def agent():
        await asyncio.gather(research("a"), research("b"))
        await chat("end")

    recording = await record_async(agent)
    assert [step.input["prompt"] for step in recording.steps] == ["a", "a!", "b", "b!", "end"]
    assert [step.index for step in recording.steps] == [0, 1, 2, 3, 4]


async def test_a_replay_leaves_earlier_branches_alone(chat):
    async def agent():
        return await asyncio.gather(*[chat(topic) for topic in "abc"])

    recording = await record_async(agent)
    replay = await recording.replay_async(from_step=1)
    assert [call.input["prompt"] for call in replay.live] == ["b", "c"]
    assert replay.restored == 1


async def test_the_enclosing_step_runs_but_earlier_branches_do_not(client, chat):
    @fathom_trace(client=client)
    async def research(topic):
        return await chat(await chat(topic))

    async def agent():
        return await asyncio.gather(research("a"), research("b"))

    recording = await record_async(agent)
    assert [step.name for step in recording.steps] == ["research", "chat", "chat"] * 2
    replay = await recording.replay_async(from_step=5)
    assert [(call.name, call.input) for call in replay.live] == [("research", {"topic": "b"}), ("chat", {"prompt": "b!"})]


async def test_the_blamed_step_is_the_branch_that_went_wrong(client):
    @fathom_trace(client=client, kind="llm_call")
    async def part(number):
        await asyncio.sleep(0)
        return number != 1 or random.random() > 0.3

    async def agent():
        return all(await asyncio.gather(*[part(number) for number in range(4)]))

    random.seed(1)
    while (recording := await record_async(agent)).result:
        pass
    cause = await find_cause_async(recording, lambda run: not run.result, seed=1)
    assert cause.proven
    assert cause.step.input == {"number": 1}


async def test_recordings_do_not_change_tasks_started_later(chat):
    await record_async(chat, "a")
    seen = await asyncio.gather(asyncio.create_task(chat("b"), name="mine"))
    assert seen == ["b!"]
