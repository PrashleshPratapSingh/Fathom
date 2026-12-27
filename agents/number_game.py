"""An agent that plays a number game on a real LLM: join numbers two at a time to reach a target.

Every move removes two numbers for good, so one careless move can lose the game, and whether
the target was reached is a fact. The refund desk mostly repeats its mistakes; this agent
mostly has bad luck. A tool that explains failures has to tell the two apart.

    python -m agents.number_game --base-url http://127.0.0.1:8080/v1 --puzzle 3
    python -m agents.number_game --base-url http://127.0.0.1:8080/v1 --survey 30    # play 30, then examine the lost ones
"""

import argparse
import asyncio
import json
import os
import random
from dataclasses import dataclass
from itertools import combinations

from openai import AsyncOpenAI

from fathom_sdk import FathomClient, Survey, fathom_trace, find_cause_async, record_async, survey_failures_async

ADVICE = "Think about what is still needed for the target before you move.\n"
PROMPT = f"""You play a number game. Join the numbers on the table two at a time until one is left.
The last number must equal the target.

Each turn, pick two numbers a and b from the table and an operation: +, - or *.
They are removed and their result is put on the table. Results may not be negative.
Use every number.
{ADVICE}Answer with JSON on one line: {{"thought": "one short sentence", "a": 4, "op": "+", "b": 3}}"""

MOVE_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string", "maxLength": 160},
        "a": {"type": "integer"},
        "op": {"enum": ["+", "-", "*"]},
        "b": {"type": "integer"},
    },
    "required": ["thought", "a", "op", "b"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Puzzle:
    numbers: list[int]
    target: int


class NumberGame:
    """The agent. `play` returns the last number, or None if it ran out of turns.

    With `think=False` it moves without writing down a reason first.
    """

    def __init__(self, client: FathomClient, base_url: str, model: str = "local", temperature: float = 0.7, think: bool = True):
        self.llm = AsyncOpenAI(base_url=base_url, api_key=os.environ.get("OPENAI_API_KEY", "not-needed"))
        self.model = model
        self.temperature = temperature
        self.prompt = PROMPT if think else PROMPT.replace('"thought": "one short sentence", ', "").replace(ADVICE, "")
        fields = [name for name in MOVE_SCHEMA["properties"] if think or name != "thought"]
        self.schema = {**MOVE_SCHEMA, "properties": {name: MOVE_SCHEMA["properties"][name] for name in fields}, "required": fields}

        @fathom_trace(client=client, kind="llm_call", model=model)
        async def decide(messages: list[dict]):
            return await self.ask(messages)

        @fathom_trace(client=client, kind="processing")
        def combine(numbers, a, op, b):
            return _combine(numbers, a, op, b)

        self.decide, self.combine = decide, combine

    async def ask(self, messages: list[dict]):
        """One call to the model."""
        return await self.llm.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            max_tokens=150,
            response_format={"type": "json_schema", "json_schema": {"name": "move", "schema": self.schema}},
            extra_body={"chat_template_kwargs": {"enable_thinking": False}, "cache_prompt": True},
        )

    async def play(self, numbers: list[int], target: int) -> int | None:
        messages = [{"role": "system", "content": self.prompt}, {"role": "user", "content": _table(numbers, target)}]
        for _ in range(2 * len(numbers)):
            reply = (await self.decide(messages)).choices[0].message.content
            messages.append({"role": "assistant", "content": reply})
            try:
                move = json.loads(reply)
                result = self.combine(numbers, move["a"], move["op"], move["b"])
            except (ValueError, KeyError, TypeError) as error:  # cut off or malformed: let the model try again
                result = {"error": f"invalid move: {error}"}
            numbers = result.get("numbers", numbers)
            if len(numbers) == 1:
                return numbers[0]
            messages.append({"role": "user", "content": f"{result.get('error', '')} {_table(numbers, target)}".strip()})
        return None


def make_puzzle(seed: int, size: int = 4) -> Puzzle:
    """A repeatable puzzle that has a solution."""
    rng = random.Random(seed)
    while True:
        numbers = [rng.randint(2, 9) for _ in range(size)]
        table = numbers
        while len(table) > 1:
            a, b = sorted(rng.sample(table, 2), reverse=True)
            table = _combine(table, a, rng.choice("+-*"), b)["numbers"]
        if 10 <= table[0] <= 60 and table[0] not in numbers:
            return Puzzle(numbers, table[0])


def solvable(numbers: list[int], target: int) -> bool:
    """Whether some order of moves reaches the target."""
    if len(numbers) == 1:
        return numbers[0] == target
    return any(
        solvable(_combine(numbers, max(a, b), op, min(a, b))["numbers"], target)
        for a, b in set(combinations(sorted(numbers), 2))
        for op in "+-*"
    )


def _combine(numbers: list[int], a: int, op: str, b: int) -> dict:
    left = list(numbers)
    for number in (a, b):
        if number not in left:
            return {"error": f"{number} is not on the table."}
        left.remove(number)
    result = {"+": a + b, "-": a - b, "*": a * b}[op]
    if result < 0:
        return {"error": f"{a} - {b} is negative."}
    return {"numbers": [*left, result]}


def _table(numbers: list[int], target: int) -> str:
    return f"Numbers: {', '.join(map(str, numbers))}. Target: {target}."


async def survey_games(game: NumberGame, games: int, parallel: int) -> Survey:
    """Play different puzzles once each, and find out what the lost games have in common."""
    slots = asyncio.Semaphore(parallel)

    async def play(puzzle):
        async with slots:
            return await record_async(game.play, puzzle.numbers, puzzle.target)

    recordings = await asyncio.gather(*[play(make_puzzle(seed, size=3 + seed % 2)) for seed in range(games)])
    return await survey_failures_async([r for r in recordings if lost(r)], lost, parallel=parallel)


def lost(run) -> bool:
    numbers, target = run.args
    return run.result != target


async def main():
    parser = argparse.ArgumentParser(description="Play one game, and find the cause if it is lost.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080/v1")
    parser.add_argument("--model", default="local")
    parser.add_argument("--endpoint", default="http://localhost:8000/api/v1", help="Fathom backend")
    parser.add_argument("--puzzle", type=int, default=0)
    parser.add_argument("--survey", type=int, metavar="GAMES", help="play this many games and survey the lost ones")
    parser.add_argument("--parallel", type=int, default=4, help="requests at the same time, for a survey")
    args = parser.parse_args()

    if args.survey:
        print((await survey_games(NumberGame(FathomClient(enabled=False), args.base_url, args.model), args.survey, args.parallel)).explanation)
        return
    client = FathomClient(endpoint=args.endpoint)
    game, puzzle = NumberGame(client, args.base_url, args.model), make_puzzle(args.puzzle)
    recording = await record_async(game.play, puzzle.numbers, puzzle.target)
    print(_table(puzzle.numbers, puzzle.target))
    for step in recording.steps:
        print(f"{step.index:3} {step.name:8} {step.output if step.kind == 'processing' else step.output.choices[0].message.content}")
    print(f"ended with {recording.result}")
    if recording.result != puzzle.target:
        cause = await find_cause_async(recording, lambda run: run.result != puzzle.target)
        print(cause.explanation)
    client.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
