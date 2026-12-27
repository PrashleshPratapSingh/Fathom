"""The website must not claim anything that the recorded data does not say."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
PAGE = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
RESULTS = ROOT / "benchmarks" / "results"


def test_the_run_at_the_top_is_the_recorded_one():
    rows = [json.loads(line) for line in (ROOT / "benchmarks/data/runs.jsonl").read_text(encoding="utf-8").splitlines()]
    run = next(row for row in rows if row["seed"] == 1011)
    measured = [sum(failed for failed, *_ in run["replays"][start]) for start in sorted(run["replays"], key=int)]
    shown = [int(n) for n in re.findall(r"^    \['.*, (\d+)\],$", PAGE, re.M)]
    assert shown == measured
    assert all(len(replays) == 20 for replays in run["replays"].values())
    guilty = int(re.search(r"GUILTY = (\d+)", PAGE)[1])
    assert guilty * 2 == run["planted_step"]  # a step on the page is a model call and the tool it used
    assert set(run["judge"]) == {14} and "blamed step 8 each time" in PAGE


def test_the_bars_are_the_published_results():
    accuracy = (RESULTS / "accuracy.md").read_text(encoding="utf-8")
    (row,) = [line for line in accuracy.splitlines() if line.startswith("| unselected (") and "default" in line]
    natural = re.search(r"bars\('natural', \[(.*?)\]\);", PAGE, re.S)[1]
    shares = re.findall(r"', ([\d.]+)", natural)
    assert len(shares) == 3
    assert all(f"{share}%" in row for share in shares)

    real = (RESULTS / "real.md").read_text(encoding="utf-8")
    fathom, judge = re.search(r"bars\('judge', \[\[.*?, (\d+)\], \[.*?, (\d+), true\]\]\)", PAGE).groups()
    found = {cells[1].strip(): cells[3] for line in real.splitlines() if len(cells := line.split("|")) > 4}
    assert found["Fathom"].strip().startswith(f"{fathom}%")
    assert found["LLM judge"].strip().startswith(f"{judge}%")
