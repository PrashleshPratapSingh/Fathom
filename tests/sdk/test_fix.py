"""Whether a fix really helps is decided by running the agent, not by reading it."""

import asyncio
import random
import threading
import time

import pytest

from fathom_sdk import Change, Recording, ReplayError, fail_rate, fathom_trace, prove_fix, prove_fix_async, record


def failed(run) -> bool:
    return run.error is not None or run.result != "good"


@pytest.fixture
def make_agent(client):
    """An agent whose answer is good only if its prompt is careful, or by luck."""

    def make(prompt="hurry", luck=0.0):
        @fathom_trace(client=client, kind="retrieval")
        def look_up():
            return "facts"

        @fathom_trace(client=client, kind="llm_call")
        def answer(prompt, facts):
            return "good" if prompt == "careful" or random.random() < luck else "bad"

        def agent():
            return answer(prompt, look_up())

        return agent

    return make


def test_a_better_prompt_for_one_step_is_proven_to_help(make_agent):
    fix = prove_fix(record(make_agent()), failed, step=1, change=Change(input={"prompt": "careful"}))
    assert fix.works
    assert (fix.fail_rate_before, fix.fail_rate_after) == (1.0, 0.0)
    assert fix.p_value < 0.001
    assert fix.replays == 20
    assert "failed 10 of 10 times" in fix.explanation and "0 of 10" in fix.explanation


def test_changed_agent_code_is_compared_with_the_recorded_code(make_agent):
    fix = prove_fix(record(make_agent()), failed, agent=make_agent("careful"))
    assert fix.works
    assert (fix.fail_rate_before, fix.fail_rate_after) == (1.0, 0.0)


def test_a_fix_may_leave_out_or_replace_the_first_step(client):
    @fathom_trace(client=client, kind="llm_call")
    def guess():
        return "bad"

    @fathom_trace(client=client, kind="retrieval")
    def look_up():
        return "good"

    @fathom_trace(client=client, kind="llm_call")
    def answer(facts):
        return facts

    recording = record(lambda: answer(guess()))
    for better in (lambda: answer("good"), lambda: answer(look_up()), lambda: "good"):
        fix = prove_fix(recording, failed, agent=better)
        assert (fix.works, fix.fail_rate_before, fix.fail_rate_after) == (True, 1.0, 0.0)


def test_a_change_to_a_step_that_never_comes_is_an_error(make_agent):
    with pytest.raises(ReplayError, match="without reaching step 0"):
        prove_fix(record(make_agent()), failed, change=Change(output="facts"), agent=lambda: "good")


def test_a_change_that_does_nothing_is_not_called_a_fix(make_agent):
    fix = prove_fix(record(make_agent()), failed, step=1, change=Change(input={"prompt": "HURRY!"}))
    assert not fix.works
    assert "not enough" in fix.explanation


def test_luck_is_rarely_called_a_fix(make_agent):
    """Both sides fail half the time, so a proof would be false. At most 5% are allowed."""
    random.seed(3)
    agent = make_agent(luck=0.5)
    while not failed(recording := record(agent)):
        pass
    proofs = sum(prove_fix(recording, failed, agent=make_agent(luck=0.5), seed=i).works for i in range(400))
    assert proofs <= 400 * 0.05


def test_needs_a_change_to_compare(make_agent):
    with pytest.raises(ValueError, match="change"):
        prove_fix(record(make_agent()), failed)


async def test_works_inside_an_event_loop(make_agent):
    recording = record_in_thread(make_agent())
    assert (await prove_fix_async(recording, failed, agent=make_agent("careful"))).works


def record_in_thread(agent):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(1) as pool:
        return pool.submit(record, agent).result()


def test_fail_rate_locks_a_saved_failure_as_a_regression_test(make_agent, tmp_path):
    record(make_agent()).save(tmp_path / "case.json")
    assert fail_rate(Recording.load(tmp_path / "case.json", make_agent()), failed) == 1.0
    assert fail_rate(Recording.load(tmp_path / "case.json", make_agent("careful")), failed) == 0.0


def test_a_write_that_was_not_simulated_is_an_error_not_a_pass(client):
    @fathom_trace(client=client, kind="llm_call")
    def choose_amount():
        return random.random()

    @fathom_trace(client=client, kind="tool_call", side_effects="write")
    def pay(amount):
        return "paid"

    recording = record(lambda: pay(choose_amount()))
    with pytest.raises(ReplayError, match="simulate"):
        fail_rate(recording, failed)
    assert fail_rate(recording, failed, simulate={"pay": lambda amount: "good"}) == 0.0


def test_replays_for_a_fix_can_run_at_the_same_time(client):
    now = most = 0
    lock = threading.Lock()

    @fathom_trace(client=client, kind="llm_call")
    def answer(prompt):
        nonlocal now, most
        with lock:
            now += 1
            most = max(most, now)
        time.sleep(0.01)
        with lock:
            now -= 1
        return "good" if prompt == "careful" else "bad"

    recording = record(lambda: answer("hurry"))
    fix = prove_fix(recording, failed, change=Change(input={"prompt": "careful"}), parallel=5)
    assert fix.works
    assert most == 5
    assert fail_rate(recording, failed, parallel=5) == 1


def test_a_changed_agent_may_be_async_where_the_recorded_one_was_not(client):
    loops = set()

    @fathom_trace(client=client, kind="llm_call")
    def answer():
        return "bad"

    @fathom_trace(client=client, kind="llm_call", name="answer")
    async def better():
        loops.add(id(asyncio.get_running_loop()))
        await asyncio.sleep(0)
        return "good"

    assert prove_fix(record(answer), failed, agent=better, parallel=4).works
    assert len(loops) == 1
