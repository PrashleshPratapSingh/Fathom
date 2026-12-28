"""The `fathom` command."""

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

import httpx

from fathom_sdk.check import Check, compare, load_baseline, save_baseline
from fathom_sdk.client import FathomClient
from fathom_sdk.demo import run_demo
from fathom_sdk.importer import import_langfuse, import_trace
from fathom_sdk.replay import ReplayError


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fathom", description="Find the step that made an AI agent fail.")
    commands = parser.add_subparsers(required=True, metavar="command")

    demo = commands.add_parser("demo", help="watch Fathom find a mistake, without a server or an API key")
    demo.set_defaults(run=lambda options: run_demo() and 0)

    load = commands.add_parser("import", help="show traces from OpenTelemetry or Langfuse in Fathom")
    load.add_argument("files", nargs="*", type=Path, help="JSON or JSON Lines, from OTLP or Langfuse")
    load.add_argument("--langfuse", action="append", default=[], metavar="TRACE_ID", help="fetch this trace; reads LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY")
    load.add_argument("--endpoint", default="http://localhost:8000/api/v1", help="the Fathom server (default: %(default)s)")
    load.set_defaults(run=_import)

    check = commands.add_parser("check", help="find out whether the agent has become worse, for pull requests")
    check.add_argument("file", type=Path, help="a Python file that defines one or more fathom_sdk.Check")
    check.add_argument("--save", action="store_true", help="store the result as what later checks compare with")
    check.set_defaults(run=_check)

    options = parser.parse_args(arguments)
    try:
        return options.run(options)
    except (ValueError, OSError, httpx.HTTPError, ReplayError) as error:
        print(f"fathom: {error}", file=sys.stderr)
        return 1


def _import(options) -> int:
    if not options.files and not options.langfuse:
        raise ValueError("name a file, or a trace with --langfuse")
    client = FathomClient(options.endpoint)
    runs = [run for file in options.files for run in import_trace(client, _load(file))]
    runs += [import_langfuse(client, trace) for trace in options.langfuse]
    if not client.flush():
        raise ValueError(f"the Fathom server at {options.endpoint} cannot be reached")
    client.shutdown()
    print(f"Imported {len(runs)} {'run' if len(runs) == 1 else 'runs'}.")
    return 0


def _check(options) -> int:
    folder = options.file.resolve().parent
    checks = _checks_in(options.file)
    stored, measured, worse, report = load_baseline(folder), {}, False, []
    for name, check in checks.items():
        measured[name] = check.measure(folder)
        verdict = compare(stored.get(name, {}), measured[name])
        worse |= verdict.is_worse
        report.append(f"### {name}\n\n{verdict.summary()}\n\n{verdict.table()}")
    text = "\n\n".join(report)
    print(text)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as page:
            page.write(f"## Fathom\n\n{text}\n")
    if options.save:
        save_baseline(folder, {**stored, **measured})
        print("\nSaved. Commit fathom-baseline.json, so that changes are compared with it.")
        return 0
    return int(worse)


def _checks_in(file: Path) -> dict[str, Check]:
    if not file.exists():
        raise ValueError(f"{file} does not exist")
    for folder in (str(file.resolve().parent), os.getcwd()):  # so that it can import the agent
        if folder not in sys.path:
            sys.path.insert(0, folder)
    spec = importlib.util.spec_from_file_location(file.stem, file)
    module = importlib.util.module_from_spec(spec)
    # Not exec_module: it may run an old compiled copy if the file changed twice within a second.
    exec(compile(file.read_bytes(), str(file), "exec"), module.__dict__)
    checks = {name: value for name, value in vars(module).items() if isinstance(value, Check)}
    if not checks:
        raise ValueError(f"{file} defines no Check")
    return checks


def _load(file: Path):
    text = file.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except ValueError:  # one object per line, as the OpenTelemetry collector writes it
        return [json.loads(line) for line in text.splitlines() if line.strip()]
