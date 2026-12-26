"""Exported tests must run the real function, and must never run text taken from a trace."""

from uuid import uuid4

import pytest

from agents.regression_exporter import write_regression_test

pytest_plugins = "pytester"

PROJECT = '''
def divide(a, b):
    return {"value": a / b}

def fixed_divide(a, b):
    return {"value": a / b if b else None}

async def fetch(url):
    raise TimeoutError(url)
'''


def failed_span(function, inputs, name="divide", **fields):
    return {
        "id": str(uuid4()), "name": name, "status": "failed", "error_message": "ZeroDivisionError",
        "input_data": inputs, "output_data": {}, "evaluations": [],
        "metadata": {"code": f"agent_steps:{function}"} if function else {}, **fields,
    }


@pytest.fixture
def export_and_run(pytester, monkeypatch):
    """Export the spans, run the written file with pytest, and return what pytest printed."""
    monkeypatch.syspath_prepend(pytester.path)
    pytester.makeini("[pytest]\nasyncio_default_fixture_loop_scope = function")
    pytester.makepyfile(agent_steps=PROJECT)

    def go(*spans, run_name="nightly"):
        test_file = write_regression_test({"id": str(uuid4()), "name": run_name}, list(spans), pytester.path)
        return pytester.runpytest_inprocess("-q", "-rs", test_file).stdout.str()

    return go


def test_exported_test_fails_while_the_bug_is_there(export_and_run):
    out = export_and_run(failed_span("divide", {"a": 1, "b": 0}))
    assert "1 failed" in out and "ZeroDivisionError" in out


def test_exported_test_passes_once_the_bug_is_fixed(export_and_run):
    assert "1 passed" in export_and_run(failed_span("fixed_divide", {"a": 1, "b": 0}))


def test_async_steps_are_run_too(export_and_run):
    out = export_and_run(failed_span("fetch", {"url": "u"}))
    assert "1 failed" in out and "TimeoutError" in out


def test_step_that_cannot_be_run_is_skipped_with_a_reason_never_passed(export_and_run):
    out = export_and_run(
        failed_span(None, {"a": 1}, name="no-code"),
        failed_span("divide", {"a": 1, "b": "[hidden]"}, name="hidden-input"),
    )
    assert "2 skipped" in out and "passed" not in out


def test_text_from_a_trace_is_never_executed(export_and_run, pytester):
    marker = pytester.path / "hacked"
    attack = f'"""\nopen({str(marker)!r}, "w").close()\n"""'
    out = export_and_run(
        failed_span("fixed_divide", {"a": 1, "b": 0, }, name=attack, error_message=attack), run_name=attack
    )
    assert "1 passed" in out
    assert not marker.exists()


def test_healthy_run_has_nothing_to_export(tmp_path):
    healthy = failed_span("divide", {"a": 1, "b": 1}, status="completed", error_message=None)
    with pytest.raises(ValueError, match="no failed step"):
        write_regression_test({"id": str(uuid4()), "name": "ok"}, [healthy], tmp_path)
