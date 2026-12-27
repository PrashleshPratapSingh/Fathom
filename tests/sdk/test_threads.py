"""Agents that hand work to threads. A replay must follow it there, above all to hold back writes."""

import asyncio
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import partial

import pytest

from fathom_sdk import fathom_trace, record, record_async


@pytest.fixture
def world(client):
    """An agent that searches in parallel and then sends a report from a thread of its own."""

    class World:
        searched, sent = [], []
        delays = {"a": 0.03, "b": 0.0, "c": 0.01}

    @fathom_trace(client=client, kind="tool_call", side_effects="read")
    def search(query):
        time.sleep(World.delays[query])
        World.searched.append(query)
        return f"found {query}"

    @fathom_trace(client=client, kind="llm_call")
    def write_report(found):
        return f"{', '.join(found)} v{len(World.searched)}"

    @fathom_trace(client=client, kind="tool_call", side_effects="write")
    def send(report):
        World.sent.append(report)

    def agent(pool=ThreadPoolExecutor):
        with pool(3) as workers:
            report = write_report(list(workers.map(search, "abc")))
        thread = threading.Thread(target=send, args=(report,))
        thread.start()
        thread.join()
        return report

    World.agent = staticmethod(agent)
    return World


def test_steps_in_threads_are_recorded_and_restored(world):
    recording = record(world.agent)
    assert sorted(step.name for step in recording.steps) == ["search", "search", "search", "send", "write_report"]
    assert recording.certify().exact
    assert len(world.searched) == 3
    assert len(world.sent) == 1


def test_a_new_write_in_a_thread_is_never_carried_out(world):
    recording = record(world.agent)
    world.searched.append("changes the report")
    replay = recording.replay(next(s.index for s in recording.steps if s.name == "write_report"))
    assert replay.stopped_at.name == "send"
    assert len(world.sent) == 1


def test_parallel_calls_keep_their_own_results_when_they_start_in_another_order(world):
    """Threads may start in any order, so a call is known by when it was handed over."""
    recording = record(world.agent)

    class Backwards(ThreadPoolExecutor):
        def submit(self, function, /, *args):  # the first task starts last
            def later():
                time.sleep({"a": 0.04, "b": 0.02, "c": 0.0}[args[0]])
                return function(*args)

            return super().submit(later)

    recording.args = (Backwards,)
    replay = recording.replay()
    assert replay.result == recording.result
    assert replay.changed_inputs == []


def test_a_pool_that_outlives_the_recording_forgets_it(client, backend):
    @fathom_trace(client=client)
    def work():
        return 1

    with ThreadPoolExecutor(1) as pool:
        recording = record(lambda: pool.submit(work).result())
        pool.submit(work).result()
    assert len(recording.steps) == 1


def test_threads_started_in_contexts_of_their_own_are_told_apart(client):
    """LangChain and LangGraph copy the context themselves, sometimes twice, before they hand work to a pool."""
    delays = {"a": 0.03, "b": 0.0, "c": 0.01}

    @fathom_trace(client=client, kind="llm_call")
    def ask(topic):
        return f"about {topic}"

    def work(topic):
        time.sleep(delays[topic])
        return ask(topic)

    def agent():
        with ThreadPoolExecutor(3) as pool:
            jobs = [pool.submit(partial(copy_context().run, copy_context().run, work), topic) for topic in "abc"]
            return [job.result() for job in jobs]

    recording = record(agent)
    assert recording.result == ["about a", "about b", "about c"]
    delays.update(a=0.0, c=0.03)  # they now arrive in another order
    assert recording.certify().exact


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tasks take a context from Python 3.11 on")
async def test_tasks_started_in_contexts_of_their_own_are_told_apart(client):
    delays = {"a": 0.03, "b": 0.0, "c": 0.01}

    @fathom_trace(client=client, kind="llm_call")
    async def ask(topic):
        await asyncio.sleep(delays[topic])
        return f"about {topic}"

    async def outer(topic):
        await asyncio.sleep(delays[topic])
        return await ask(topic)

    async def agent():
        loop = asyncio.get_running_loop()
        return await asyncio.gather(*[loop.create_task(outer(topic), context=copy_context()) for topic in "abc"])

    recording = await record_async(agent)
    assert recording.result == ["about a", "about b", "about c"]
    delays.update(a=0.0, c=0.03)
    assert (await recording.certify_async()).exact


def test_the_threads_of_fathom_itself_are_not_counted(client):
    """The first step starts the thread that sends spans, but only while recording."""

    @fathom_trace(client=client, kind="llm_call")
    def ask(topic):
        return f"about {topic}"

    def agent():
        ask("everything")
        with ThreadPoolExecutor(1) as pool:
            return pool.submit(ask, "one thing").result()

    recording = record(agent)
    assert recording.replay(1).result == "about one thing"


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tasks take a context from Python 3.11 on")
async def test_a_task_may_share_the_context_it_is_started_in(client):
    """Some servers do this. The context is in use then, so nothing can be noted in it."""

    @fathom_trace(client=client, kind="llm_call")
    async def ask(topic):
        return f"about {topic}"

    async def outer():
        shared = copy_context()
        start = lambda: asyncio.get_running_loop().create_task(ask("a"), context=shared)
        return await shared.run(start)

    recording = await record_async(outer)
    assert recording.result == "about a"
    assert (await recording.certify_async()).exact
