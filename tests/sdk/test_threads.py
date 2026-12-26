"""Agents that hand work to threads. A replay must follow it there, above all to hold back writes."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from fathom_sdk import fathom_trace, record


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
