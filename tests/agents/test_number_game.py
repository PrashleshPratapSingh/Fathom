"""The number game's rules, and its loop with the model's replies given in advance."""

import json
from types import SimpleNamespace

import pytest

from agents.number_game import NumberGame, make_puzzle, solvable, survey_games
from fathom_sdk import record_async


def reply(a, op, b):
    message = SimpleNamespace(content=json.dumps({"thought": "", "a": a, "op": op, "b": b}))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


@pytest.fixture
def play(client):
    async def play(numbers, target, *moves):
        game = NumberGame(client, "http://unused")
        waiting = list(moves)

        async def ask(messages):
            return reply(*waiting.pop(0))

        game.ask = ask
        return await record_async(game.play, numbers, target)

    return play


async def test_two_numbers_are_replaced_by_their_result_until_one_is_left(play):
    recording = await play([4, 6, 3], 21, (4, "+", 3), (7, "*", 6))
    assert [step.name for step in recording.steps] == ["decide", "combine", "decide", "combine"]
    assert recording.steps[1].output == {"numbers": [6, 7]}
    assert recording.result == 42


async def test_a_move_that_is_not_allowed_changes_nothing(play):
    recording = await play([4, 6], 10, (5, "+", 6), (4, "-", 6), (4, "+", 6))
    assert "error" in recording.steps[1].output  # 5 is not on the table
    assert "error" in recording.steps[3].output  # no negative numbers
    assert recording.result == 10


async def test_a_number_can_only_be_used_as_often_as_it_is_there(play):
    recording = await play([4, 6], 10, (4, "+", 4), (4, "+", 6))
    assert "error" in recording.steps[1].output
    assert recording.result == 10


def test_without_thinking_the_model_is_not_asked_for_a_reason(client):
    quick, slow = NumberGame(client, "http://unused", think=False), NumberGame(client, "http://unused")
    assert "thought" in slow.prompt and "thought" in slow.schema["required"]
    assert "hought" not in quick.prompt and "Think" not in quick.prompt
    assert quick.schema["required"] == ["a", "op", "b"] == list(quick.schema["properties"])
    assert '{"a": 4, "op": "+", "b": 3}' in quick.prompt


def test_solvable_knows_what_can_be_reached():
    assert solvable([4, 6, 3], 42)
    assert solvable([5], 5)
    assert not solvable([1, 1], 7)


def test_puzzles_are_repeatable_varied_and_solvable():
    assert make_puzzle(5) == make_puzzle(5)
    puzzles = [make_puzzle(seed) for seed in range(40)]
    assert len({str(p) for p in puzzles}) == 40
    assert all(solvable(p.numbers, p.target) for p in puzzles)
    assert all(p.target not in p.numbers for p in puzzles)


async def test_a_survey_over_different_puzzles(client):
    """This player adds whatever is on the table, so it loses the same puzzles every time."""
    game = NumberGame(client, "http://unused")

    async def ask(messages):
        numbers = messages[-1]["content"].split("Numbers: ")[1].split(".")[0].split(", ")
        return reply(int(numbers[0]), "+", int(numbers[1]))

    game.ask = ask
    survey = await survey_games(game, games=12, parallel=3)
    sums = sum(sum(p.numbers) == p.target for p in (make_puzzle(seed, size=3 + seed % 2) for seed in range(12)))
    assert survey.failures == 12 - sums
    assert survey.repeat_rate == 1
