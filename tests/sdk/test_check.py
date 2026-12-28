"""A change that makes the agent worse is stopped, and an ordinary one is not."""

import json
import os
import random
import sys

import pytest

from fathom_sdk.check import BASELINE, compare
from fathom_sdk.cli import main

AGENT = '''
import random
from fathom_sdk import Check, FathomClient, fathom_trace

client = FathomClient(enabled=False)

@fathom_trace(client=client, kind="llm_call")
def think(question):
    return "wrong" if random.random() < CHANCE else "right"

def agent(question):
    return think(question)

answers = Check(agent, failed=lambda run: run.result == "wrong", cases="cases/*.json", replays=12)
'''


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    (tmp_path / "cases").mkdir()
    file = tmp_path / "fathom_checks.py"

    def write(chance):
        file.write_text(AGENT.replace("CHANCE", str(chance)))
        return str(file)

    from fathom_sdk import FathomClient, fathom_trace, record

    think = fathom_trace(client=FathomClient(enabled=False), kind="llm_call", name="think")(lambda question: "right")
    for case in ("a", "b", "c"):
        record(think, case).save(tmp_path / "cases" / f"{case}.json")
    random.seed(5)
    return write


def test_a_worse_agent_is_stopped_and_an_equal_one_is_not(project, tmp_path, capsys, monkeypatch):
    assert main(["check", project(0.1), "--save"]) == 0
    assert set(json.loads((tmp_path / BASELINE).read_text())["answers"]) == {"cases/a.json", "cases/b.json", "cases/c.json"}
    assert main(["check", project(0.1)]) == 0
    assert "no sign that the agent has become worse" in capsys.readouterr().out
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    assert main(["check", project(0.6)]) == 1
    page = (tmp_path / "summary.md").read_text()
    assert "The agent has become worse" in page and "| cases/a.json |" in page


def test_the_file_is_read_anew_even_if_it_looks_unchanged(project, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    for chance in (0.1, 0.9):  # same length, same time: Python would run its compiled copy of the first one
        os.utime(project(chance), (1_700_000_000, 1_700_000_000))
        code = main(["check", str(tmp_path / "fathom_checks.py"), *(["--save"] if chance == 0.1 else [])])
    assert code == 1


def test_without_something_to_compare_with_it_says_what_to_do(project, capsys):
    assert main(["check", project(0.5)]) == 0
    assert "--save" in capsys.readouterr().out


def test_mistakes_in_the_setup_are_explained(tmp_path, capsys):
    file = tmp_path / "fathom_checks.py"
    assert main(["check", str(file)]) == 1
    file.write_text("x = 1")
    assert main(["check", str(file)]) == 1
    file.write_text("from fathom_sdk import Check\nc = Check(print, print, 'nothing/*.json')")
    assert main(["check", str(file)]) == 1
    said = capsys.readouterr().err
    assert "does not exist" in said and "defines no Check" in said and "no saved recordings match" in said


def test_an_equal_agent_is_stopped_at_most_one_time_in_twenty():
    rng = random.Random(0)
    rates = [0.05, 0.3, 0.6, 0.9]
    draw = lambda: {str(i): (sum(rng.random() < rate for _ in range(10)), 10) for i, rate in enumerate(rates)}
    stopped = sum(compare(draw(), draw()).is_worse for _ in range(2000))
    assert stopped / 2000 <= 0.05


def test_cases_are_compared_with_themselves_only():
    """A new hard case makes the total look worse, and says nothing about the change."""
    verdict = compare({"a": (1, 10)}, {"a": (1, 10), "hard": (10, 10)})
    assert not verdict.is_worse and verdict.new == ["hard"]
    assert compare({"a": (0, 10), "b": (1, 10)}, {"a": (3, 10), "b": (5, 10)}).p_value == pytest.approx(0.0095, abs=0.001)
