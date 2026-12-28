"""The first thing people see must work, and must say something true."""

import re
from pathlib import Path

from fathom_sdk.cli import main
from fathom_sdk.demo import run_demo


def test_the_demo_finds_the_step_that_really_goes_wrong():
    causes = [run_demo(show=lambda text: None, seed=seed) for seed in range(20)]
    assert sum(cause.proven and cause.step.name == "choose_hotel" for cause in causes) >= 17


def test_the_command_tells_the_story(capsys):
    assert main(["demo"]) == 0
    said = capsys.readouterr().out
    assert "Lutetia is booked." in said and "What the search will cost: Usually" in said and "choose_hotel" in said
    heading = re.search(r"Fathom#([\w-]+)", said)[1]
    headings = re.findall(r"^#+ (.+)$", (Path(__file__).parents[2] / "README.md").read_text(encoding="utf-8"), re.M)
    assert heading in {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in headings}
