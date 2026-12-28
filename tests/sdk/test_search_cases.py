"""The TypeScript SDK repeats the search in another language. Both are held against the same stored numbers.

After a change of the search, write them anew: python -m tests.sdk.test_search_cases
"""

import json
import random
from pathlib import Path

import pytest

from fathom_sdk.search import Bet, StepSearch, pairs_that_can_prove

FILE = Path(__file__).parents[2] / "js" / "test" / "search-cases.json"
_OPTIONS = [
    {},
    {"decisive": 0.2},
    {"hints": {"2": 0.9, "0": 0.1}},
    {"allowed": [0, 1, 2]},
    {"costs": [5, 4, 3, 2, 1] * 8},
]


def cases() -> dict:
    rng = random.Random(4)
    searches = []
    for steps in (1, 5, 8, 40):
        for options in _OPTIONS:
            if options.get("allowed") and steps < 3:
                continue
            guilty = rng.randrange(steps)
            search = _search(steps, options)
            replays = []
            for _ in range(rng.choice([0, 6, 15])):
                step = search.next_probe()
                replays.append([step, rng.random() < (0.9 if step > guilty else 0.2)])
                search.update(*replays[-1])
            searches.append({"steps": steps, "options": options, "replays": replays, **_said(search)})
    bets = []
    for expected in ([0.1, 0.9], [0.5, 0.5], [0.3, 0.6]):
        pairs = [[rng.random() < 0.2, rng.random() < 0.8] for _ in range(6)]
        bet = Bet(*expected)
        for pair in pairs:
            bet.add(*pair)
        bets.append({"expected": expected, "pairs": pairs, "p_value": bet.p_value, "hopeless": bet.is_hopeless})
    return {"searches": searches, "bets": bets, "pairs_that_can_prove": pairs_that_can_prove(0.04)}


def _search(steps, options):
    hints = {int(step): weight for step, weight in options.get("hints", {}).items()} or None
    return StepSearch(steps, **{**options, "hints": hints})


def _said(search) -> dict:
    return {
        "posterior": list(search.posterior().values()),
        "next": search.next_probes(3),
        "blame": list(search.blame().values()),
        "rates": list(search.rates(search.allowed[0])),
        "settled": search.is_settled(0.95),
    }


def test_the_stored_numbers_are_those_of_this_version():
    stored, now = json.loads(FILE.read_text(encoding="utf-8")), cases()
    assert len(stored["searches"]) == len(now["searches"])
    for old, new in zip(stored["searches"], now["searches"]):
        for key in ("posterior", "blame", "rates"):
            assert old.pop(key) == pytest.approx(new.pop(key), abs=1e-9)
        assert old == new
    assert stored["bets"] == [{**bet, "p_value": pytest.approx(bet["p_value"])} for bet in now["bets"]]
    assert stored["pairs_that_can_prove"] == now["pairs_that_can_prove"]


if __name__ == "__main__":
    FILE.write_text(json.dumps(cases(), indent=1) + "\n", encoding="utf-8")
