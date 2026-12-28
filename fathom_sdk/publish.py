"""Show replays and proven causes in the Fathom UI, and run the replays the UI asks for.

    recording = record(agent, "order A1")
    publish_cause(client, recording, find_cause(recording, failed))
    serve_replays(client, [recording])     # keeps running; "Edit and rewind" in the UI now works

The agent's code lives in this process, so this is where replays run. The backend only
passes on what was asked for and what happened.
"""

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import asdict
from uuid import UUID, uuid4

from fathom_sdk.blame import SharedBlame
from fathom_sdk.cause import Cause
from fathom_sdk.client import FathomClient
from fathom_sdk.replay import Change, Recording, Replay, ReplayError, Stop, enclosing
from fathom_sdk.serialize import CUT, HIDDEN, to_jsonable
from fathom_sdk.survey import Survey
from fathom_sdk.tracer import make_span

logger = logging.getLogger("fathom_sdk")


def publish_replay(client: FathomClient, recording: Recording, replay: Replay) -> UUID:
    """Add a replay to the recorded run as a new version. Returns the version's id."""
    group = uuid4()
    ids = {call.path: uuid4() for call in replay.calls}
    start = recording.steps[replay.from_step].span_id if replay.from_step is not None else None
    for call in replay.calls:
        ended_early = {}
        if call.how == "stopped":
            ended_early = {"status": "pending", "output_data": {}}
        elif isinstance(call.error, Stop):  # it was waiting for the stopped call
            ended_early = {"status": "cancelled", "output_data": {}}
        span = make_span(
            call.step,
            to_jsonable(call.input),
            call.output,
            None if ended_early else call.error,
            id=ids[call.path],
            run_id=recording.run_id,
            parent_span_id=enclosing(call.path, ids),
            origin_span_id=call.recorded.span_id if call.recorded else None,
            rewind_group_id=group,
            started_at=call.started_at,
            latency_ms=call.latency_ms,
            metadata={**call.step.metadata, "replay": call.how, "replayed_from": str(start)},
            **ended_early,
        )
        client.buffer_span(span)
    return group


def publish_cause(client: FathomClient, recording: Recording, cause: Cause, shared: SharedBlame | None = None):
    """Show the outcome of `find_cause` on the recorded run. Add that of `share_blame` for a sharper view of each step's part."""
    restarts = {
        index: [a + b for a, b in zip(cause.restarts.get(index, (0, 0)), shared.restarts.get(index, (0, 0)))] if shared else counts
        for index, counts in {**(shared.restarts if shared else {}), **cause.restarts}.items()
    }
    client.post(
        f"/runs/{recording.run_id}/cause",
        {
            "span_id": str(cause.step.span_id) if cause.step else None,
            "proven": cause.proven,
            "confidence": cause.confidence,
            "p_value": cause.p_value,
            "fail_rate_redone": cause.fail_rate_redone,
            "fail_rate_kept": cause.fail_rate_kept,
            "replays": cause.replays,
            "blocked_by": cause.blocked_by,
            "explanation": cause.explanation,
            "restarts": {str(recording.steps[i].span_id): counts for i, counts in restarts.items()},
            "belief": {str(recording.steps[i].span_id): p for i, p in cause.belief.items() if i is not None},
            "blame": {str(recording.steps[i].span_id): part for i, part in (shared.by_step if shared else cause.blame).items()},
        },
    )


def publish_survey(client: FathomClient, survey: Survey, name: str = "Survey"):
    """Show the outcome of `survey_failures` in the overview of all runs."""
    client.post(
        "/surveys",
        {
            "name": name[:255],
            "failures": survey.failures,
            "repeat_rate": survey.repeat_rate,
            "ceiling": survey.ceiling(0.5),
            "ceiling_sure": survey.ceiling(0.5, sure=True),
            "replays": survey.replays,
            "explanation": survey.explanation,
            "by_step": [asdict(step) for step in survey.by_step],
        },
    )


def serve_replays(
    client: FathomClient,
    recordings: list[Recording],
    *,
    simulate: dict[str, Callable] | None = None,
    stop: threading.Event | None = None,
    poll_s: float = 1.0,
):
    """Run the replays that people ask for in the UI, until `stop` is set or Ctrl+C.

    Args:
        recordings: The runs that can be replayed.
        simulate: Stand-ins for steps that write, by step name.
    """
    stop = stop or threading.Event()
    by_run = {str(recording.run_id): recording for recording in recordings}
    reachable = True
    while not stop.is_set():
        try:
            job = client.request("/replays/claim", {"run_ids": list(by_run)}).get("job")
            reachable = True
        except Exception as error:  # the backend may be restarting
            if reachable:
                logger.warning("Fathom backend cannot be reached, trying again: %s", error)
            reachable, job = False, None
        if job:
            _run_job(client, by_run[job["run_id"]], job, simulate)
        else:
            stop.wait(poll_s)


def _run_job(client, recording, job, simulate):
    outcome = {"status": "failed", "message": None, "rewind_group_id": None}
    try:
        step = next((s for s in recording.steps if str(s.span_id) == job["span_id"]), None)
        if step is None:
            raise ReplayError("this step belongs to an earlier replay; only recorded steps can be replayed")
        replay = recording.replay(step.index, Change(input=_edits(step, job["input"])), simulate=simulate)
        outcome["rewind_group_id"] = str(publish_replay(client, recording, replay))
        outcome["status"] = "done"
        if replay.stopped_at:
            outcome["message"] = f"Stopped before '{replay.stopped_at.name}', which would change something for real."
    except ReplayError as error:
        outcome["message"] = str(error)
    except Exception as error:
        logger.exception("A replay asked for in the UI failed")
        outcome["message"] = f"{type(error).__name__}: {error}"
    client.post(f"/replays/{job['id']}/finish", outcome)
    client.flush()


def _edits(step, wanted: dict) -> dict:
    """The arguments that were really changed. The UI shows secrets hidden and long text cut."""
    shown = to_jsonable(step.input)
    edits = {name: value for name, value in wanted.items() if name not in shown or shown[name] != value}
    for name, value in edits.items():
        text = json.dumps(value)
        if HIDDEN in text or CUT in text:
            raise ReplayError(f"'{name}' holds a hidden or shortened value, so it cannot be edited here")
    return edits
