"""The answers that count as right in `benchmarks/others.py` must be right, and its table must count correctly."""

import json
import sqlite3

import pytest

from benchmarks.others import QUESTIONS, report

RECEIPTS = [("Alan Payne", 12.06, 1.20), ("Alex Mason", 23.86, 0.24), ("Woodrow Wilson", 53.43, 5.43), ("Margaret James", 21.11, 1.00)]
QUERIES = [
    "select name from r order by tip / price desc",
    "select name from r order by tip / price",
    "select sum(price + tip) from r",
    "select max(price) - avg(price) from r",
    "select price from r order by substr(name, instr(name, ' ')) limit 1 offset 1",
    "select name from r order by abs(price - (select avg(price) from r))",
    "select round(avg(tip / price) * 100, 1) from r",
    "select count(*) from r where price + tip > 20 and tip < 1.10",
]


@pytest.mark.parametrize("asked, query", list(zip(QUESTIONS, QUERIES, strict=True)))
def test_the_right_answers_follow_from_the_data(asked, query):
    table = sqlite3.connect(":memory:")
    table.execute("create table r (name text, price real, tip real)")
    table.executemany("insert into r values (?, ?, ?)", RECEIPTS)
    (found,) = table.execute(query).fetchone()
    assert found == (asked[1] if isinstance(asked[1], str) else pytest.approx(asked[1]))


def test_the_table_counts_proofs_that_held_up():
    def run(seed, **row):
        return {"agent": "airline", "seed": seed, "failed": True, "error": None, **row}

    rows = [
        run(0, named=3, proven=True, replays=20, again={"3": [0] * 10, "4": [1] * 10}),
        run(1, named=3, proven=True, replays=30, again={"3": [1] * 10, "4": [1] * 10}),
        run(2, named=3, proven=False, replays=40, again={"3": [0] * 10, "4": [1] * 10}),
        run(3, named=None, proven=False, replays=10, blocked_by=None, again={"0": [1] * 10, "2": [1] * 10}),
        run(4, failed=False),
        run(5, named=None, proven=False, replays=10, blocked_by=None, again={"0": [0] * 10, "2": [1] * 10}),
    ]
    line = report(json.loads(json.dumps(rows))).splitlines()[2]
    assert line == "| airline | 6 | 5 | 3 | 2 | 1 of 2 | 2 | 1 of 2 | 22 |"
