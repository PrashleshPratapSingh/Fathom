"""Replays side by side must give what replays one after another would give."""

import asyncio
import random
import threading
import time

import pytest

from fathom_sdk import Recording, fathom_trace, record, record_async
from fathom_sdk.attempt import attempts
from fathom_sdk.replay import run_sync


class Gauge:
    """How many calls ran at the same time, at most."""

    def __init__(self):
        self.now = self.most = 0
        self.lock = threading.Lock()

    def __enter__(self):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)

    def __exit__(self, *error):
        with self.lock:
            self.now -= 1


@pytest.fixture
def gauge():
    return Gauge()


def always(run):
    return True


def test_an_ordinary_function_runs_in_threads(client, gauge):
    @fathom_trace(client=client, kind="llm_call")
    def ask():
        with gauge:
            time.sleep(0.03)
        return "x"

    recording = record(lambda: ask())
    results = run_sync(attempts([(recording, 0)] * 9, always, parallel=4))
    assert [outcome for _, outcome in results] == [True] * 9
    assert gauge.most == 4


def test_an_async_agent_keeps_its_loop(client, gauge):
    loops = set()

    @fathom_trace(client=client, kind="llm_call")
    async def ask():
        loops.add(id(asyncio.get_running_loop()))
        with gauge:
            await asyncio.sleep(0.01)
        return "x"

    recording = record(lambda: ask())  # not visibly async, yet it returns something to await
    run_sync(attempts([(recording, 0)] * 9, always, parallel=4))
    assert gauge.most == 4
    assert len(loops) == 1  # clients keep connections that only work in the loop they were made in


async def test_inside_a_running_loop(client, gauge):
    @fathom_trace(client=client, kind="llm_call")
    async def ask():
        with gauge:
            await asyncio.sleep(0.01)

    async def agent():
        await ask()

    recording = await record_async(agent)
    assert len(await attempts([(recording, 0)] * 6, always, parallel=3)) == 6
    assert gauge.most == 3


def test_results_come_in_the_order_asked_for(client):
    @fathom_trace(client=client, kind="llm_call")
    def ask(i):
        time.sleep(0.01 * (3 - i))
        return i

    recordings = [record(ask, i) for i in range(3)]
    results = run_sync(attempts([(r, 0) for r in recordings] * 2, always, parallel=3))
    assert [run.result for run, _ in results] == [0, 1, 2, 0, 1, 2]


@pytest.mark.parametrize("saved", [False, True])
def test_an_agent_that_draws_random_numbers_runs_alone(client, gauge, tmp_path, saved):
    @fathom_trace(client=client, kind="llm_call")
    def ask(number):
        with gauge:
            time.sleep(0.005)
        return number

    def agent():
        number = random.randrange(10**9)  # not traced, so a replay must draw the same one again
        ask(number)
        return ask(number)

    recording = record(agent)
    if saved:
        recording.save(tmp_path / "r.json")
        recording = Recording.load(tmp_path / "r.json", agent)
    results = run_sync(attempts([(recording, 1)] * 8, always, parallel=4))
    assert {run.result for run, _ in results} == {recording.result}
    assert not any(run.changed_inputs for run, _ in results)
    assert gauge.most == 1


def test_an_error_stops_the_rest(client):
    calls = []

    @fathom_trace(client=client, kind="llm_call")
    def ask():
        calls.append(1)
        time.sleep(0.01)
        return "x"

    def broken(run):
        raise KeyError("my check has a bug")

    recording = record(ask)
    with pytest.raises(KeyError):
        run_sync(attempts([(recording, 0)] * 50, broken, parallel=2))
    assert len(calls) < 10


def test_the_callers_random_numbers_are_left_alone(client):
    recording = record(fathom_trace(client=client, kind="llm_call")(lambda: "x"))
    random.seed(4)
    expected = random.Random(4).random()
    run_sync(attempts([(recording, 0)] * 6, always, parallel=3))
    assert random.random() == expected
