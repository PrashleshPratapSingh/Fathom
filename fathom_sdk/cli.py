"""The `fathom` command."""

import argparse
import json
import sys
from pathlib import Path

import httpx

from fathom_sdk.client import FathomClient
from fathom_sdk.importer import import_langfuse, import_trace


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fathom", description="Find the step that made an AI agent fail.")
    commands = parser.add_subparsers(required=True, metavar="command")

    load = commands.add_parser("import", help="show traces from OpenTelemetry or Langfuse in Fathom")
    load.add_argument("files", nargs="*", type=Path, help="JSON or JSON Lines, from OTLP or Langfuse")
    load.add_argument("--langfuse", action="append", default=[], metavar="TRACE_ID", help="fetch this trace; reads LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY")
    load.add_argument("--endpoint", default="http://localhost:8000/api/v1", help="the Fathom server (default: %(default)s)")
    load.set_defaults(run=_import)

    options = parser.parse_args(arguments)
    try:
        return options.run(options)
    except (ValueError, OSError, httpx.HTTPError) as error:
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


def _load(file: Path):
    text = file.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except ValueError:  # one object per line, as the OpenTelemetry collector writes it
        return [json.loads(line) for line in text.splitlines() if line.strip()]
