"""The website must not claim anything that the recorded data does not say."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
PAGE = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
RESULTS = ROOT / "benchmarks" / "results"


def rows_of(name):
    lines = (RESULTS / name).read_text(encoding="utf-8").splitlines()
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines if line.startswith("|")]


def shown(element):
    return re.search(rf'id="{element}">([\d.]+)', PAGE)[1]


def test_the_run_at_the_top_is_the_recorded_one():
    rows = [json.loads(line) for line in (ROOT / "benchmarks/data/runs.jsonl").read_text(encoding="utf-8").splitlines()]
    run = next(row for row in rows if row["seed"] == 1011)
    measured = [sum(failed for failed, *_ in run["replays"][start]) for start in sorted(run["replays"], key=int)]
    on_page = [int(n) for n in re.findall(r"^    \['.*, (\d+)\],$", PAGE, re.M)][:len(measured)]
    assert on_page == measured
    assert all(len(replays) == 20 for replays in run["replays"].values())
    guilty = int(re.search(r"GUILTY = (\d+)", PAGE)[1])
    assert guilty * 2 == run["planted_step"]  # a step on the page is a model call and the tool it used
    assert run["judge"] == [14] * 5 and "blamed step 8 each time, five times out of five" in PAGE

    assert (measured[guilty], measured[guilty + 1]) == (1, 20)
    assert "Start again at step 5, and 19 of 20 come home" in PAGE and "Start one step later, and all 20 sink" in PAGE


def test_the_proofs_and_shares_are_the_published_results():
    (row,) = [row for row in rows_of("accuracy.md") if row[0] == "unselected (150)" and row[1] == "default"]
    right, proofs = re.match(r"([\d.]+)% of (\d+)", row[2]).groups()
    assert f"<h2>{proofs} proofs. None was wrong.</h2>" in PAGE and f"ships('proofs', {proofs}, 'no', () => false)" in PAGE
    assert float(right) == 100
    assert row[3].startswith(f"{float(shown('named')):.1f}%")
    assert row[5] == f"{float(shown('silent')):.1f}%"
    assert f"about {row[7]} replays per failure" in PAGE

    found = {row[0]: row[2] for row in rows_of("real.md") if len(row) > 2}
    assert found["Fathom"].startswith(f"{shown('fathom')}%")
    assert found["LLM judge"].startswith(f"{shown('judge')}%")


def test_the_share_of_failures_with_a_guilty_step():
    measured = next(row for row in rows_of("laws.md") if row[0].startswith("Measured: failures with a decisive step"))
    assert measured[-1].startswith(f"{shown('share')}%")
    lit = re.search(r"ships\('hundred', 100, 'one', \(i\) => \[(.*?)\]", PAGE)[1].split(", ")
    assert len(set(lit)) == int(shown("share"))


def test_the_agents_it_had_never_seen():
    published = [row for row in rows_of("unseen.md") if " of " in row[-1]]
    on_page = re.findall(r"^    \['(.*?)', '(.*?)', '(.*?)', (\d+)\],$", PAGE, re.M)
    assert [[a, b, c, f"{n} of 100"] for a, b, c, n in on_page] == [[a, b, c.strip("`"), d] for a, b, c, d in published]
    right, asked = (sum(numbers) for numbers in zip(*(map(int, row[-1].split(" of ")) for row in rows_of("frameworks.md")[2:])))
    assert f'id="frameworks">{right}</span> of {asked} times' in PAGE
    said = re.sub("<.*?>", "", re.search(r'id="said">(.*?)</code>', PAGE)[1])
    assert said in (RESULTS / "unseen.md").read_text(encoding="utf-8")


def test_the_failures_to_pick_are_the_recorded_ones():
    rows = {row["seed"]: row for row in map(json.loads, (ROOT / "benchmarks/data/runs.jsonl").read_text(encoding="utf-8").splitlines())}
    on_page = iter(re.findall(r"^      \['.*?', '([xo]{20})'\],$", PAGE, re.M))
    for seed, planted in ((1037, 5), (1009, None), (1006, 7)):
        run = rows[seed]
        for start in sorted(run["replays"], key=int):
            assert next(on_page) == "".join("x" if failed else "o" for failed, *_ in run["replays"][start])
        assert f"The agent paid ${run['result']}" in PAGE and f"right answer is ${run['correct']:g}." in PAGE
        assert run["planted_step"] == (None if planted is None else 2 * (planted - 1))
        assert planted is None or f"We slipped a mistake into step {planted}" in PAGE
    assert next(on_page, None) is None
