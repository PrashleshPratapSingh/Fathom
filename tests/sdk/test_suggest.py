"""A suggested rule must earn its place on fresh replays."""

import json
import random

import pytest

from fathom_sdk import fathom_trace, find_cause, record, suggest_fix
from fathom_sdk.suggest import add_rule_to_prompt

GOOD = "Check that the hotel has free rooms."


@pytest.fixture
def case(client):
    """The second model call books a full hotel in 90% of the runs, unless it is told to check."""

    @fathom_trace(client=client, kind="llm_call")
    def plan(messages):
        return "Paris"

    @fathom_trace(client=client, kind="llm_call")
    def choose(messages):
        careful = GOOD in messages[0]["content"]
        return "full hotel" if random.random() < (0.05 if careful else 0.9) else "free hotel"

    def agent():
        city = plan([{"role": "user", "content": "Where?"}])
        return choose([{"role": "system", "content": "You book hotels."}, {"role": "user", "content": city}])

    random.seed(1)
    bad = lambda run: run.result == "full hotel"
    while not bad(recording := record(agent)):
        pass
    cause = find_cause(recording, bad, seed=1)
    cause.step = recording.steps[1]
    return recording, bad, cause


def test_the_rule_that_helps_is_found_and_proven(case):
    recording, bad, cause = case
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return "Sure! Here they are:\n" + json.dumps(["Be nice.", GOOD, "Think harder."])

    found = suggest_fix(recording, bad, cause, ask, goal="Book a hotel with free rooms.", seed=2)
    assert found.works and found.rule == GOOD, (found.explanation, found.p_value)
    assert found.fail_rate_after < 0.3 < 0.7 < found.fail_rate_before
    assert set(found.tried) == {"Be nice.", GOOD, "Think harder."}
    assert GOOD in found.explanation and "works on this case" in found.explanation
    assert "You book hotels." in prompts[0] and "full hotel" in prompts[0] and "Book a hotel with free rooms." in prompts[0]
    assert found.change.input["messages"][0]["content"] == f"You book hotels.\n\n{GOOD}"


async def test_rules_without_effect_do_not_get_through(case):
    from fathom_sdk import suggest_fix_async

    recording, bad, cause = case

    async def ask(prompt):
        return '["Be nice.", "Think harder."]'

    works = [(await suggest_fix_async(recording, bad, cause, ask, seed=seed)).works for seed in range(20)]
    assert sum(works) <= 3  # each at most 5%


def test_an_answer_without_rules_is_reported(case):
    with pytest.raises(ValueError, match="JSON list"):
        suggest_fix(*case, lambda prompt: "I cannot help with that.", seed=1)


@pytest.mark.parametrize(
    "asked, changed",
    [
        ({"instructions": "A", "input": "hi"}, {"instructions": "A\n\nR"}),
        ({"messages": [{"role": "user", "content": "hi"}]}, {"messages": [{"role": "system", "content": "R"}, {"role": "user", "content": "hi"}]}),
        (
            {"messages": [{"role": "system", "content": [{"type": "text", "text": "A"}]}]},
            {"messages": [{"role": "system", "content": [{"type": "text", "text": "A"}, {"type": "text", "text": "R"}]}]},
        ),
        ({"prompt": "A", "temperature": 1}, {"prompt": "A\n\nR"}),
        ({"request": "A"}, {"request": "A\n\nR"}),
    ],
)
def test_a_rule_goes_where_the_instructions_are(asked, changed):
    assert add_rule_to_prompt(asked, "R") == changed


def test_a_step_without_a_prompt_needs_to_be_told_where_the_rule_goes():
    with pytest.raises(ValueError, match="add_rule"):
        add_rule_to_prompt({"a": 1, "b": 2}, "R")


def test_without_a_guilty_step_the_rule_goes_into_every_model_call(client):
    """The second call always books a full hotel, so the failure comes back and no single step is to blame."""

    @fathom_trace(client=client, kind="llm_call")
    def plan(messages):
        return "Paris"

    @fathom_trace(client=client, kind="tool_call", side_effects="read")
    def look_up(city):
        return "2 hotels"

    @fathom_trace(client=client, kind="llm_call")
    def choose(messages):
        return "free hotel" if GOOD in messages[0]["content"] else "full hotel"

    def agent():
        found = look_up(plan([{"role": "user", "content": "Where?"}]))
        return choose([{"role": "system", "content": "You book hotels."}, {"role": "user", "content": found}])

    recording = record(agent)
    bad = lambda run: run.result == "full hotel"
    cause = find_cause(recording, bad, seed=1)
    assert cause.step is None
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return json.dumps(["Be nice.", GOOD])

    found = suggest_fix(recording, bad, cause, ask, seed=2)
    assert found.works and found.rule == GOOD, found.explanation
    assert "every model call" in found.explanation
    assert "You book hotels." in prompts[0] and "2 hotels" in prompts[0]  # the whole run, not just its first call
    assert recording.replay(0, found.change).result == "free hotel"
