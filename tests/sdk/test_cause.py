"""From a failed run to a proven cause, on agents that really run."""

import asyncio
import random

import pytest

from fathom_sdk import ReplayError, attempt as attempt_module, fail_rate, fathom_trace, find_cause, find_cause_async
from fathom_sdk import record, record_async


def failed(run) -> bool:
    return run.error is not None or run.result != "good"


@pytest.fixture
def make_agent(client):
    """An agent of `steps` steps whose step `bad` goes wrong with the given chance; nothing later repairs it."""

    def make(steps, bad, chance):
        @fathom_trace(client=client, kind="llm_call")
        def think(i, state):
            random.random()
            return "bad" if state == "bad" or (i == bad and random.random() < chance) else "good"

        def agent():
            state = "good"
            for i in range(steps):
                state = think(i, state)
            return state

        return agent

    return make


def failed_recording(agent, seed=0):
    random.seed(seed)
    while not failed(recording := record(agent)):
        pass
    return recording


@pytest.mark.parametrize("bad", [0, 7, 11])
def test_finds_and_proves_the_step_that_went_wrong(make_agent, bad):
    recording = failed_recording(make_agent(12, bad, 0.3))
    cause = find_cause(recording, failed, seed=1)
    assert cause.step.index == bad
    assert cause.proven
    assert cause.p_value <= 0.05
    assert f"'think' (steps[{bad}])" in cause.explanation  # an index for code; the UI counts from 1
    assert cause.fail_rate_redone < 0.7 < cause.fail_rate_kept
    assert cause.replays <= 60


def test_a_mistake_the_agent_always_repeats_is_not_pinned_on_a_step(make_agent):
    cause = find_cause(failed_recording(make_agent(8, 3, 1.0)), failed)
    assert cause.step is None
    assert not cause.proven
    assert "always" in cause.explanation


def test_never_uses_more_replays_than_allowed(make_agent):
    calls = []

    def counting(run):
        calls.append(run)
        return failed(run)

    recording = failed_recording(make_agent(30, 15, 0.8))
    cause = find_cause(recording, counting, budget=12)
    assert cause.replays <= 12
    assert len(calls) <= 12 + 1  # plus the check that the recording itself failed
    assert not cause.proven


def test_a_run_that_did_not_fail_has_no_cause_to_find(make_agent):
    with pytest.raises(ValueError, match="did not fail"):
        find_cause(record(make_agent(3, 1, 0.0)), failed)


def test_a_new_write_is_reported_instead_of_being_carried_out(client):
    sent = []

    @fathom_trace(client=client, kind="llm_call")
    def draft():
        return f"draft {random.random()}"

    @fathom_trace(client=client, kind="tool_call", side_effects="write")
    def send_email(text):
        sent.append(text)
        return "bounced"

    def agent():
        return send_email(draft())

    recording = record(agent)
    cause = find_cause(recording, failed)
    assert len(sent) == 1
    assert cause.step is None
    assert cause.blocked_by == "send_email"
    assert "simulate" in cause.explanation
    assert cause.replays <= 10  # gives up early instead of spending the budget of 100

    helped = find_cause(recording, failed, simulate={"send_email": lambda text: random.choice(["good", "bounced"])})
    assert helped.blocked_by is None
    assert len(sent) == 1


def test_wrong_steps_are_rarely_called_proven(make_agent):
    """A redo repeats this mistake 6 times out of 10, so the search is sometimes misled. The proof must catch it."""
    proven = wrong = 0
    for seed in range(40):
        cause = find_cause(failed_recording(make_agent(10, 4, 0.6), seed), failed, budget=80, seed=seed, decisive=0.9)
        proven += cause.proven
        wrong += cause.proven and cause.step.index != 4
    assert proven >= 24
    assert wrong <= 2


def test_a_run_that_does_not_fail_again_when_fully_restored_is_reported(client):
    answers = iter(["bad", "good", "good"])  # changes by itself, outside any traced step
    recording = record(lambda: next(answers))
    with pytest.raises(ReplayError, match="outside the traced steps"):
        find_cause(recording, failed)


async def test_async_agents(client):
    @fathom_trace(client=client, kind="llm_call")
    async def think(i, state):
        return "bad" if state == "bad" or (i == 2 and random.random() < 0.3) else "good"

    async def agent():
        state = "good"
        for i in range(6):
            state = await think(i, state)
        return state

    random.seed(1)
    while not failed(recording := await record_async(agent)):
        pass
    cause = await find_cause_async(recording, failed, seed=1)
    assert (cause.step.index, cause.proven) == (2, True)


def test_nothing_is_proven_from_replays_that_a_write_cut_short(client):
    """Both groups fail half the time. But the good runs of one end in a new payment, which stops the replay."""

    @fathom_trace(client=client, kind="llm_call")
    def choose_route():
        return random.choice(["pay", "voucher"])

    @fathom_trace(client=client, kind="llm_call")
    def choose_amount():
        return random.choice([10, 20])

    @fathom_trace(client=client, kind="tool_call", side_effects="write")
    def pay(amount):
        return amount

    def refund():
        route, amount = choose_route(), choose_amount()
        return (route, pay(amount) if route == "pay" else amount)

    def failed(run):
        return run.result[1] == 10

    recording = next(r for r in iter(lambda: record(refund), None) if r.result == ("pay", 10))
    causes = [find_cause(recording, failed, seed=seed, budget=200) for seed in range(40)]
    assert not any(cause.proven for cause in causes)
    assert all("pay" in cause.explanation for cause in causes if cause.step)


# ── When the model cannot be reached ──


class RateLimitError(Exception):
    """Shaped like the errors of the OpenAI and Anthropic SDKs."""

    status_code = 429


@pytest.fixture
def no_wait(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(attempt_module, "_sleep", sleep)
    return waits


@pytest.fixture
def shaky(client):
    """An agent whose model goes wrong 3 times in 10, and sometimes cannot be reached."""

    class Shaky:
        calls = 0
        is_down = staticmethod(lambda call: False)
        error = RateLimitError("too many requests")

        def agent(self):
            try:
                return self.think()
            except Exception:
                return "sorry"  # agents often hide the outage

        @fathom_trace(client=client, kind="llm_call")
        def think(self):
            Shaky.calls += 1
            if Shaky.is_down(Shaky.calls):
                raise Shaky.error
            return "bad" if random.random() < 0.3 else "good"

    return Shaky


@pytest.mark.parametrize("error", [RateLimitError("slow down"), ConnectionError("no network"), TimeoutError("too slow")])
def test_a_replay_in_which_the_model_was_unreachable_is_tried_again(shaky, no_wait, error):
    recording = failed_recording(shaky().agent)
    shaky.calls, shaky.error, shaky.is_down = 0, error, staticmethod(lambda call: call % 3 == 0)
    cause = find_cause(recording, failed, seed=1)
    assert cause.proven
    assert cause.fail_rate_redone < 0.7
    assert no_wait and set(no_wait) == {1}  # the second try always worked


def test_an_outage_that_lasts_ends_the_search_instead_of_blaming_the_agent(shaky, no_wait):
    recording = failed_recording(shaky().agent)
    shaky.is_down = staticmethod(lambda call: True)
    with pytest.raises(ReplayError, match="model could not be reached.*too many requests"):
        find_cause(recording, failed)
    assert no_wait == [1, 2, 4, 8, 16]
    with pytest.raises(ReplayError, match="model could not be reached"):
        fail_rate(recording, failed)


def test_an_outage_in_the_recording_is_part_of_the_case(shaky, no_wait):
    shaky.is_down = staticmethod(lambda call: True)
    cause = find_cause(record(shaky().agent), failed)
    assert cause.step is None
    assert not no_wait


def test_a_tool_that_cannot_connect_is_the_agents_doing(client, no_wait):
    """The agent may have made up the address."""

    @fathom_trace(client=client, kind="llm_call")
    def choose_address():
        return "made.up" if random.random() < 0.5 else "real"

    @fathom_trace(client=client, kind="tool_call", side_effects="read")
    def fetch(address):
        if address == "made.up":
            raise ConnectionError(address)
        return "good"

    recording = failed_recording(lambda: fetch(choose_address()))
    cause = find_cause(recording, failed, seed=1)
    assert cause.step.name == "choose_address"
    assert not no_wait


def test_a_replay_that_raised_counts_as_failed_when_its_result_cannot_be_read(client):
    @fathom_trace(client=client, kind="llm_call")
    def answer():
        if random.random() < 0.3:
            raise ValueError("not JSON")
        return {"amount": random.choice([5, 5, 6])}

    def wrong_amount(run):
        return run.result["amount"] != 5

    random.seed(0)
    while (recording := record(answer)).error or not wrong_amount(recording):
        pass
    assert find_cause(recording, wrong_amount, seed=1).replays > 0
    assert fail_rate(recording, wrong_amount, seed=1) < 1


def test_a_mistake_in_failed_is_not_hidden(make_agent):
    recording = failed_recording(make_agent(3, 1, 0.3))
    with pytest.raises(AttributeError, match="reslt"):
        find_cause(recording, lambda run: run is recording or run.reslt)


def test_an_agent_that_tries_the_model_again_itself_is_left_to_it(client, no_wait):
    calls = []

    @fathom_trace(client=client, kind="llm_call")
    def think():
        calls.append(1)
        if len(calls) > 2 and len(calls) % 2:
            raise RateLimitError("slow down")
        return "bad"

    def agent():
        for _ in range(3):
            try:
                return think()
            except RateLimitError:
                pass

    find_cause(record(agent), failed)
    assert not no_wait


def test_the_explanation_mentions_what_differs_between_runs(client):
    history = []

    @fathom_trace(client=client, kind="llm_call")
    def think(messages):
        return "bad"

    def agent():
        history.append("question")
        return think(history)

    cause = find_cause(record(agent), failed)
    assert "1 of 1 steps got other inputs than in the recording, first 'think' (steps[0])" in cause.explanation


def test_a_first_guess_that_was_wrong_is_not_the_last_word(client):
    """Luck early in the search can point at the wrong step. The budget left over is for finding that out."""

    @fathom_trace(client=client, kind="llm_call")
    def step(number, state):
        return "bad" if state == "bad" or (number == 3 and random.random() < 0.35) else "good"

    def agent():
        state = "good"
        for number in range(6):
            state = step(number, state)
        return state

    recording = failed_recording(agent)
    causes = [find_cause(recording, failed, seed=seed) for seed in range(100)]
    assert sum(cause.proven and cause.step.index == 3 for cause in causes) >= 98
    assert all(cause.replays <= 100 for cause in causes)


def test_what_a_survey_found_makes_the_search_shorter(client):
    @fathom_trace(client=client, kind="llm_call")
    def think():
        return "good" if random.random() < 0.02 else "bad"

    def agent():
        return [think() for _ in range(8)][-1]

    recording = failed_recording(agent)
    hopeful = find_cause(recording, failed, seed=3, decisive=0.9)
    doubtful = find_cause(recording, failed, seed=3, decisive=0.1)
    assert doubtful.step is None
    assert doubtful.replays < hopeful.replays


def test_an_expectation_alone_is_no_result(make_agent):
    recording = failed_recording(make_agent(6, 2, 0.3))
    cause = find_cause(recording, failed, decisive=0.0, confidence=0.6)
    assert cause.history  # it tried at least one replay before it gave an answer


def test_searching_in_parallel_finds_the_same_step_in_fewer_rounds(client):
    running = most = 0

    @fathom_trace(client=client, kind="llm_call")
    async def think(i, state):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.001)
        running -= 1
        tries["n"] += 1
        return "bad" if state == "bad" or (i == 5 and tries["n"] % 3 == 0) else "good"

    async def agent():
        state = "good"
        for i in range(10):
            state = await think(i, state)
        return state

    tries = {"n": 0}
    while not failed(recording := record(agent)):
        tries["n"] += 1
    most = 0
    cause = find_cause(recording, failed, parallel=4, budget=60)
    assert cause.step.index == 5
    assert cause.proven
    assert cause.replays <= 60
    assert most == 4



def two_guilty_steps(client):
    """A slip at step 2 is rare, but after it, step 6 goes wrong half of the time. Both decided the failure."""

    @fathom_trace(client=client, kind="llm_call")
    def think(number, state):
        if number == 2 and random.random() < 0.1:
            return "shaky"
        if number == 6 and state == "shaky" and random.random() < 0.5:
            return "bad"
        return state

    def agent():
        state = "good"
        for number in range(8):
            state = think(number, state)
        return "bad" if state == "bad" else "good"

    return failed_recording(agent)


@pytest.mark.parametrize("steps, guilty", [(range(0, 6), 2), (range(3, 8), 6)])
def test_each_of_two_guilty_steps_is_found_by_searching_a_part_of_the_run(client, steps, guilty):
    cause = find_cause(two_guilty_steps(client), failed, steps=steps, budget=200, seed=1)
    assert cause.step.index == guilty
    assert cause.proven
    assert all(index in steps or index == steps.stop for index, _ in cause.history)


def test_the_explanation_says_when_another_step_may_matter_too(client):
    cause = find_cause(two_guilty_steps(client), failed, steps=range(3, 8), budget=200, seed=1)
    assert "steps=range(0, 6)" in cause.explanation


def test_a_step_that_explains_everything_gets_no_such_note(make_agent):
    cause = find_cause(failed_recording(make_agent(12, 7, 0.1)), failed, seed=1)
    assert "range(" not in cause.explanation


@pytest.mark.parametrize("steps", [range(5, 99), range(3, 3), [2, 5]])
def test_steps_to_search_must_be_a_range_of_the_run(client, steps):
    with pytest.raises(ValueError, match="steps"):
        find_cause(two_guilty_steps(client), failed, steps=steps)


def test_the_cause_counts_every_replay_by_where_it_restarted(make_agent):
    cause = find_cause(failed_recording(make_agent(12, 7, 0.1)), failed, seed=1)
    assert sum(tried for _, tried in cause.restarts.values()) == cause.replays - 1  # the first one restored everything
    assert cause.restarts[7][0] < cause.restarts[7][1]
    assert cause.restarts[8][0] == cause.restarts[8][1]  # once it went wrong, it stays wrong
