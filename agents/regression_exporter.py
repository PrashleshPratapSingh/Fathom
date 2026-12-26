"""Turn the failed steps of a recorded run into a pytest file.

    python -m agents.regression_exporter --run-id <id> --output-dir tests

Each failed step is called again with its recorded input. The test fails while the
step still raises, or still returns the output that was judged wrong, and passes
once it is fixed.

Everything read from the trace goes into a JSON file next to the test. The Python
file itself is always the same, so text in a trace can never run as code.
"""

import argparse
import json
from pathlib import Path

import httpx

TEST_FILE = '''"""Steps that failed in a recorded Fathom run. The recording is in the JSON file next to this one."""

import asyncio
import importlib
import inspect
import json
from pathlib import Path

import pytest

STEPS = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))["steps"]


@pytest.mark.parametrize("step", STEPS, ids=range(1, len(STEPS) + 1))
def test_step_no_longer_fails(step):
    if step["cannot_run"]:
        pytest.skip(step["cannot_run"])

    module, _, path = step["code"].partition(":")
    function = importlib.import_module(module)
    for name in path.split("."):
        function = getattr(function, name)

    result = inspect.unwrap(function)(**step["input"])
    if inspect.isawaitable(result):
        result = asyncio.run(_wait(result))

    if step["wrong_output"] is not None:
        output = result if isinstance(result, dict) else {"result": result}
        assert output != step["wrong_output"], "the step still returns the output that was judged wrong"


async def _wait(awaitable):
    return await awaitable
'''


def write_regression_test(run: dict, spans: list[dict], output_dir: Path | str) -> Path:
    """Write `test_fathom_<run>.py` and its JSON data. Raises ValueError if no step failed."""
    steps = [_step(span) for span in spans if _failed(span)]
    if not steps:
        raise ValueError(f"run {run['id']} has no failed step to export")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    test_file = output_dir / f"test_fathom_{str(run['id']).replace('-', '')[:12]}.py"
    data = {"run_id": run["id"], "run_name": run["name"], "steps": steps}
    test_file.with_suffix(".json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    test_file.write_text(TEST_FILE, encoding="utf-8")
    return test_file


def _judged_wrong(span: dict) -> bool:
    return any(e.get("verdict") == "failure" for e in span.get("evaluations", []))


def _failed(span: dict) -> bool:
    return span.get("status") == "failed" or _judged_wrong(span)


def _step(span: dict) -> dict:
    code = (span.get("metadata") or {}).get("code")
    recorded = json.dumps(span["input_data"])
    cannot_run = None
    if not code or "<" in code or code.startswith("__main__:"):
        cannot_run = "the trace does not say which importable function this step ran"
    elif "[hidden]" in recorded or "[truncated]" in recorded:
        cannot_run = "part of the recorded input was hidden or cut, so the call cannot be repeated"
    raised = span.get("status") == "failed"
    return {
        "name": span["name"],
        "code": code,
        "input": span["input_data"],
        "wrong_output": None if raised else span["output_data"],
        "cannot_run": cannot_run,
    }


def main():
    parser = argparse.ArgumentParser(description="Export the failed steps of a Fathom run as a pytest file")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--endpoint", default="http://localhost:8000/api/v1", help="Fathom API endpoint")
    parser.add_argument("--output-dir", default="tests")
    args = parser.parse_args()

    response = httpx.get(f"{args.endpoint.rstrip('/')}/runs/{args.run_id}/dag", timeout=30)
    response.raise_for_status()
    dag = response.json()
    print(f"Wrote {write_regression_test(dag['run'], dag['spans'], args.output_dir)}")


if __name__ == "__main__":
    main()
