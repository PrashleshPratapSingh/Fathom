"""Replay must really run the agent's code again, with the past held fixed."""

import asyncio
import random
import threading

import pytest

from fathom_sdk import fathom_trace
from fathom_sdk.replay import Change, Recording, ReplayError, record, record_async


@pytest.fixture
def agent(client):
    """search -> draft -> send. `calls` counts what really ran; `model` can be swapped between runs."""

    class Agent:
        calls = []
        model = staticmethod(lambda prompt: "refund 100")

        def __call__(self, order):
            facts = search(order)
            text = draft(f"{order}: {facts['price']}")
            return send(text)

    self = Agent()
    self.calls = []

    @fathom_trace(client=client, kind="retrieval")
    def search(order):
        self.calls.append("search")
        return {"price": 10}

    @fathom_trace(client=client, kind="llm_call")
    def draft(prompt):
        self.calls.append("draft")
        return self.model(prompt)

    @fathom_trace(client=client, kind="tool_call", side_effects="write")
    def send(text):
        self.calls.append(f"send {text}")
        return {"sent": text}

    return self


def test_recording_lists_the_steps_in_the_order_they_started(agent):
    recording = record(agent, "A1")
    assert [(s.index, s.name) for s in recording.steps] == [(0, "search"), (1, "draft"), (2, "send")]
    assert recording.result == {"sent": "refund 100"}


def test_full_replay_runs_no_step_and_gives_the_same_result(agent):
    recording = record(agent, "A1")
    agent.calls.clear()
    replay = recording.replay()
    assert replay.result == {"sent": "refund 100"}
    assert agent.calls == []


def test_steps_before_the_cut_are_restored_and_the_rest_run_live(agent):
    recording = record(agent, "A1")
    agent.calls.clear()
    agent.model = lambda prompt: f"answer to {prompt}"
    replay = recording.replay(from_step=1, simulate={"send": lambda text: {"sent": text}})
    assert agent.calls == ["draft"]
    assert replay.result == {"sent": "answer to A1: 10"}


def test_changed_output_reaches_the_code_after_it(agent):
    recording = record(agent, "A1")
    agent.calls.clear()
    agent.model = lambda prompt: prompt
    replay = recording.replay(0, Change(output={"price": 99}), simulate={"send": lambda text: text})
    assert replay.result == "A1: 99"
    assert agent.calls == ["draft"]


def test_changed_input_runs_the_step_with_the_new_argument(agent):
    recording = record(agent, "A1")
    agent.model = lambda prompt: prompt.upper()
    replay = recording.replay(1, Change(input={"prompt": "be careful"}), simulate={"send": lambda text: text})
    assert replay.result == "BE CAREFUL"


def test_a_new_write_is_never_carried_out(agent):
    recording = record(agent, "A1")
    agent.calls.clear()
    agent.model = lambda prompt: "refund 999"
    replay = recording.replay(from_step=1)
    assert agent.calls == ["draft"]
    assert replay.stopped_at.name == "send"
    assert replay.stopped_at.input == {"text": "refund 999"}
    assert replay.result is None


def test_a_write_identical_to_the_recorded_one_reuses_its_recorded_result(agent):
    recording = record(agent, "A1")
    agent.calls.clear()
    replay = recording.replay(from_step=1)
    assert agent.calls == ["draft"]
    assert replay.result == {"sent": "refund 100"}


def test_a_broad_except_in_the_agent_cannot_swallow_the_stop(agent):
    def careless(order):
        try:
            return agent(order)
        except Exception:
            return "swallowed"

    recording = record(careless, "A1")
    agent.model = lambda prompt: "refund 999"
    assert recording.replay(from_step=1).stopped_at.name == "send"


def test_recorded_error_is_raised_again_and_the_agent_handles_it_again(client):
    calls = []

    @fathom_trace(client=client, kind="retrieval")
    def flaky():
        calls.append(1)
        raise TimeoutError("slow")

    @fathom_trace(client=client)
    def fallback():
        return "cached"

    def agent():
        try:
            return flaky()
        except TimeoutError:
            return fallback()

    recording = record(agent)
    replay = recording.replay(from_step=1)
    assert (replay.result, len(calls)) == ("cached", 1)


def test_an_agent_that_crashes_is_still_recorded(client):
    @fathom_trace(client=client)
    def parse(text):
        return int(text)

    recording = record(lambda: parse("x"))
    assert isinstance(recording.error, ValueError)
    assert isinstance(recording.replay().error, ValueError)
    assert recording.replay(0, Change(input={"text": "7"})).result == 7


def test_enclosing_step_runs_again_when_the_cut_is_inside_it(client):
    seen = []

    @fathom_trace(client=client, kind="llm_call")
    def ask(q):
        seen.append(q)
        return len(seen)

    @fathom_trace(client=client)
    def plan():
        return ask("a") * 10 + ask("b")

    def agent():
        return plan() + ask("c")

    recording = record(agent)
    assert [s.name for s in recording.steps] == ["plan", "ask", "ask", "ask"]
    seen.clear()
    assert recording.replay(from_step=2).result == 1 * 10 + 1 + 2
    assert seen == ["b", "c"]


def test_later_mutation_does_not_change_the_recording(client):
    @fathom_trace(client=client)
    def start():
        return ["system"]

    def agent():
        messages = start()
        messages.append("user")
        return list(messages)

    recording = record(agent)
    assert recording.steps[0].output == ["system"]
    assert recording.replay().result == recording.replay().result == ["system", "user"]


def test_agent_randomness_is_repeated_before_the_cut_and_fresh_after_it(client):
    @fathom_trace(client=client)
    def step(x):
        return x

    def agent():
        return step(random.random()), step(random.random()), random.random()

    recording = record(agent)
    before = random.getstate()
    replays = [recording.replay(from_step=1).result for _ in range(3)]
    assert recording.replay().result == recording.result
    assert {r[:2] for r in replays} == {recording.result[:2]}  # drawn on the way to step 1
    assert len({r[2] for r in replays}) == 3
    assert random.getstate() == before  # the caller's own randomness is left alone
    assert recording.replay(1, seed=5).result == recording.replay(1, seed=5).result


def test_random_numbers_drawn_inside_a_restored_step_still_count(client):
    @fathom_trace(client=client)
    def roll():
        return random.random()

    @fathom_trace(client=client)
    def keep(x):
        return x

    recording = record(lambda: (roll(), keep(random.random())))
    assert recording.certify().exact


def test_recorded_steps_form_one_run(agent, client, backend):
    recording = record(agent, "A1")
    client.flush()
    assert {s["run_id"] for s in backend.spans} == {str(recording.run_id)}
    assert backend.posts_to("/finish") == [{"status": "completed"}]


def test_certificate_is_clean_for_a_repeatable_agent(agent):
    certificate = record(agent, "A1").certify()
    assert certificate.exact
    assert (certificate.restored, certificate.steps) == (3, 3)


def test_certificate_names_the_step_whose_input_was_not_repeatable(client):
    ticks = iter(range(100))

    @fathom_trace(client=client)
    def first():
        return 1

    @fathom_trace(client=client)
    def stamp(now):
        return "ok"

    certificate = record(lambda: (first(), stamp(next(ticks)))[1]).certify()
    assert not certificate.exact
    assert certificate.changed_inputs == [1]
    assert certificate.same_result


def test_replay_that_takes_another_path_before_the_cut_is_refused(client):
    turns = iter(["a", "b"])

    @fathom_trace(client=client, name="a")
    def a():
        return 1

    @fathom_trace(client=client, name="b")
    def b():
        return 2

    recording = record(lambda: ({"a": a, "b": b}[next(turns)](), a()))
    with pytest.raises(ReplayError, match="'b'"):
        recording.replay(from_step=1)


def test_unknown_step_number_is_refused(agent):
    with pytest.raises(ReplayError, match="3 steps"):
        record(agent, "A1").replay(from_step=3)


async def test_parallel_async_steps_are_matched_by_position_not_by_timing(client):
    delays = {"slow": 0.02, "fast": 0.0}

    @fathom_trace(client=client, kind="retrieval")
    async def fetch(name):
        await asyncio.sleep(delays[name])
        return name.upper()

    @fathom_trace(client=client, kind="llm_call")
    async def join(parts):
        return "+".join(parts)

    async def agent():
        return await join(list(await asyncio.gather(fetch("slow"), fetch("fast"))))

    recording = await record_async(agent)
    delays.clear()  # any live fetch would now raise KeyError
    replay = await recording.replay_async(from_step=2)
    assert replay.result == "SLOW+FAST"


def test_replays_do_not_add_spans_to_the_recorded_run(agent, client, backend):
    recording = record(agent, "A1")
    client.flush()
    before = len(backend.spans)
    recording.replay(from_step=1)
    client.flush()
    assert (before, len(backend.spans)) == (3, 3)


def test_saved_recording_replays_in_another_process(agent, tmp_path):
    record(agent, "A1").save(tmp_path / "run.json")
    agent.calls.clear()
    loaded = Recording.load(tmp_path / "run.json", agent)
    assert loaded.replay().result == {"sent": "refund 100"}
    assert agent.calls == []


def test_saving_keeps_tuples_bytes_and_errors(client, tmp_path):
    @fathom_trace(client=client)
    def odd():
        return (1, b"\x00", {2, 3}, {4: "four"})

    @fathom_trace(client=client)
    def bad():
        raise KeyError("k")

    def agent():
        value = odd()
        try:
            bad()
        except KeyError as error:
            return value, error.args

    record(agent).save(tmp_path / "run.json")
    assert Recording.load(tmp_path / "run.json", agent).replay().result == ((1, b"\x00", {2, 3}, {4: "four"}), ("k",))


def test_value_that_cannot_be_saved_is_reported_by_step(client, tmp_path):
    @fathom_trace(client=client)
    def connect():
        return object()

    with pytest.raises(ReplayError, match="connect"):
        record(connect).save(tmp_path / "run.json")


def test_model_replies_can_be_saved(client, tmp_path):
    """The openai and anthropic libraries return pydantic objects."""
    from openai.types.chat import ChatCompletion

    reply = ChatCompletion.model_validate(
        {
            "id": "1", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hi"}}],
            "timings": {"ms": 1.5},  # servers add fields of their own
        }
    )

    @fathom_trace(client=client, kind="llm_call")
    def ask():
        return reply

    def agent():
        return ask().choices[0].message.content

    record(agent).save(tmp_path / "run.json")
    loaded = Recording.load(tmp_path / "run.json", agent)
    assert loaded.steps[0].output == reply
    assert loaded.replay().result == "hi"


def test_loading_a_file_never_builds_objects_of_other_classes(tmp_path):
    from fathom_sdk import codec

    with pytest.raises(ValueError, match="subprocess"):
        codec.decode({"$model": ["subprocess", "Popen", {"args": "calc"}]})


# ── Agents that remember ──


@pytest.fixture
def Assistant(client):
    class Assistant:
        """Keeps its conversation on itself, as most agents written as classes do."""

        def __init__(self):
            self.messages = []
            self.lock = threading.Lock()  # cannot be copied, like a real client object

        @fathom_trace(client=client, kind="llm_call")
        def think(self, messages):
            return f"thought {len(messages)}"

        def run(self, question):
            self.messages.append(question)
            while len(self.messages) < 4:
                self.messages.append(self.think(self.messages))
            return self.messages[-1]

    return Assistant


def test_an_agent_that_keeps_its_history_starts_each_replay_as_it_started_the_recording(Assistant):
    assistant = Assistant()
    recording = record(assistant.run, "q")
    assert recording.certify().exact
    for _ in range(2):
        assert len(recording.replay(from_step=1).live) == 2
    assert len(assistant.messages) == 4  # replays do not touch the real one


def test_what_the_agent_remembers_from_before_the_recording_is_kept(Assistant):
    assistant = Assistant()
    assistant.messages.append("earlier")
    recording = record(assistant.run, "q")
    assert len(recording.steps) == 2
    assert recording.certify().exact


def test_the_error_says_where_to_look_when_the_agent_takes_another_path(client):
    history = []

    @fathom_trace(client=client)
    def think(n):
        return n

    def agent():
        while len(history) < 3:
            history.append(think(len(history)))

    recording = record(agent)
    with pytest.raises(ReplayError, match="remembers something from the run before"):
        recording.replay(from_step=1)


def test_a_change_can_reach_every_model_call_from_the_step_on(client):
    @fathom_trace(client=client, kind="llm_call")
    def think(prompt):
        return prompt

    @fathom_trace(client=client, kind="tool_call", side_effects="read")
    def look(prompt):
        return prompt

    recording = record(lambda: [think("a"), look("b"), think("c"), think("d")])
    louder = Change(every=lambda asked: {"prompt": asked["prompt"].upper()})
    assert recording.replay(0, louder).result == ["A", "b", "C", "D"]
    assert recording.replay(2, louder).result == ["a", "b", "C", "D"]  # what lies before is restored
