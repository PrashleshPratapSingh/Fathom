"""Fathom: record an AI agent, replay it from any step, and prove which step made it fail.

    client = FathomClient(endpoint="http://localhost:8000/api/v1")

    @fathom_trace(client=client, kind="llm_call")
    def plan(request): ...

    recording = record(agent, "order A1")
    survey = survey_failures(recordings, failed=lambda run: run.result != "refund")
    cause = find_cause(recording, failed=lambda run: run.result != "refund")
    fix = prove_fix(recording, failed, agent=improved_agent)
"""

from fathom_sdk.blame import SharedBlame, share_blame, share_blame_async
from fathom_sdk.cause import find_cause, find_cause_async
from fathom_sdk.client import FathomClient
from fathom_sdk.context import current_run_id, current_span_id
from fathom_sdk.check import Check
from fathom_sdk.estimate import CostEstimate, estimate_cost
from fathom_sdk.fix import Fix, fail_rate, prove_fix, prove_fix_async
from fathom_sdk.model import trace_model
from fathom_sdk.publish import publish_cause, publish_replay, publish_survey, serve_replays
from fathom_sdk.replay import Change, Recording, ReplayError, record, record_async
from fathom_sdk.suggest import Suggestion, suggest_fix, suggest_fix_async
from fathom_sdk.survey import Survey, survey_failures, survey_failures_async
from fathom_sdk.tracer import fathom_trace
from fathom_sdk.types import SpanData

__all__ = [
    "FathomClient",
    "fathom_trace",
    "trace_model",
    "current_run_id",
    "current_span_id",
    "SpanData",
    "Change",
    "Recording",
    "ReplayError",
    "record",
    "record_async",
    "find_cause",
    "find_cause_async",
    "SharedBlame",
    "share_blame",
    "share_blame_async",
    "CostEstimate",
    "estimate_cost",
    "Check",
    "Suggestion",
    "suggest_fix",
    "suggest_fix_async",
    "Survey",
    "survey_failures",
    "survey_failures_async",
    "Fix",
    "fail_rate",
    "prove_fix",
    "prove_fix_async",
    "publish_cause",
    "publish_replay",
    "publish_survey",
    "serve_replays",
]
