"""The unselected runs that the theory is checked on must be stored as they happened."""

import asyncio
import random

import pytest

from benchmarks.natural import SETUPS, collect_run
from fathom_sdk import fathom_trace


@pytest.fixture
def coin(client):
    @fathom_trace(client=client, kind="llm_call")
    def flip():
        return random.random() < 0.5

    @fathom_trace(client=client, kind="processing")
    def write_down(heads):
        return heads

    async def agent():
        return [write_down(flip()) for _ in range(3)][-1]

    return agent


async def test_a_run_is_replayed_from_every_model_call_whether_it_failed_or_not(coin):
    random.seed(1)
    rows = [await collect_run(coin, (), lambda run: not run.result, 5, asyncio.Semaphore(4)) for _ in range(12)]
    assert {row["failed"] for row in rows} == {0, 1}
    for row in rows:
        assert row["exact"]
        assert row["steps"] == [["flip", "llm_call"], ["write_down", "processing"]] * 3
        assert list(row["replays"]) == [0, 2, 4]
        assert all(len(outcomes) == 5 and set(outcomes) <= {0, 1} for outcomes in row["replays"].values())


async def test_an_agent_that_breaks_is_not_counted_as_an_outcome():
    async def broken():
        raise RuntimeError("server gone")

    with pytest.raises(RuntimeError, match="server gone"):
        await collect_run(broken, (), lambda run: True, 1, asyncio.Semaphore(1))


@pytest.mark.parametrize("name", SETUPS)
def test_every_setup_knows_the_right_answer(client, name):
    agent, args, failed = SETUPS[name](client, "http://unused", 7)
    assert callable(agent)
    assert args

    class Run:
        result = "surely wrong"

    assert failed(Run)
