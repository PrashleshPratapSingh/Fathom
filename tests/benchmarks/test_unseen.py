"""The table of small agents with a hidden mistake must be what the code really produces."""

from collections import Counter
from pathlib import Path

import pytest

from benchmarks.unseen import AGENTS, TRIES, as_markdown, search

RESULTS = Path(__file__).parents[2] / "benchmarks" / "results" / "unseen.md"


@pytest.mark.parametrize("name", AGENTS)
def test_the_hidden_mistake_is_named(name):
    answers = Counter(search(name, seed)[0] for seed in range(8))
    assert answers[AGENTS[name].hidden_in] >= 7


def test_the_table_shows_misses():
    answers = {name: [(agent.hidden_in, "text")] * (TRIES - 1) + [("other", "text")] for name, agent in AGENTS.items()}
    assert as_markdown(answers).count(f"{TRIES - 1} of {TRIES}") == len(AGENTS)


def test_the_published_table_has_every_agent():
    text = RESULTS.read_text(encoding="utf-8")
    assert all(f"| {name} |" in text for name in AGENTS)
