"""Rewinds: run a recorded agent again from one step on, with other inputs.

Only the agent's own process has its code, so the backend never re-runs anything itself.
It queues the request, the process running `fathom_sdk.serve_replays` claims it, and the
steps come back as ordinary spans marked with a `rewind_group_id`. History is never changed.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import ReplayJob, ReplayWorker, TraceRun, TraceSpan
from app.schemas import ClaimedReplay, ReplayClaim, ReplayFinish, ReplayState, RewindRequest

router = APIRouter(prefix="/api/v1/runs", tags=["Rewind"])
replay_router = APIRouter(prefix="/api/v1/replays", tags=["Rewind"])

# An idle worker asks for work every second.
_CONNECTED = timedelta(seconds=15)
_NOT_CONNECTED = (
    "No agent is connected for this run, so it cannot be run again. "
    "Keep it running with fathom_sdk.serve_replays(client, recordings), then try again."
)


@router.post(
    "/{run_id}/rewind",
    response_model=ReplayState,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ask the agent to run again from one step on",
)
async def rewind_run(run_id: UUID, payload: RewindRequest, db: AsyncSession = Depends(get_db)):
    """Queue a replay. Follow it with `GET /api/v1/replays/{id}`."""
    run = await db.get(TraceRun, run_id)
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Run {run_id} not found")
    span = await db.get(TraceSpan, payload.span_id)
    if not span or span.run_id != run_id:
        raise HTTPException(422, f"Step {payload.span_id} does not belong to run {run_id}")
    if run.status == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "This run is still running")
    if not await is_connected(run_id, db):
        raise HTTPException(status.HTTP_409_CONFLICT, _NOT_CONNECTED)

    job = ReplayJob(run_id=run_id, span_id=payload.span_id, input=payload.mutated_input, status="queued")
    db.add(job)
    await db.flush()
    return ReplayState(id=job.id, status=job.status)


@replay_router.get("/{job_id}", response_model=ReplayState, summary="Where a requested replay stands")
async def get_replay(job_id: UUID, db: AsyncSession = Depends(get_db)):
    job = await _job(job_id, db)
    if job.status == "queued" and not await is_connected(job.run_id, db):
        job.status, job.message = "failed", _NOT_CONNECTED
    first_step = None
    if job.rewind_group_id:
        first_step = await db.scalar(
            select(TraceSpan.id).where(
                TraceSpan.rewind_group_id == job.rewind_group_id, TraceSpan.origin_span_id == job.span_id
            )
        )
    return ReplayState(
        id=job.id,
        status=job.status,
        message=job.message,
        rewind_group_id=job.rewind_group_id,
        rewound_span_id=first_step,
    )


@replay_router.post("/claim", response_model=ClaimedReplay, summary="Take the next replay to run, if there is one")
async def claim_replay(payload: ReplayClaim, db: AsyncSession = Depends(get_db)):
    """Called by the agent's process. Also tells the UI that these runs can be replayed."""
    if not payload.run_ids:
        return ClaimedReplay(job=None)
    now = datetime.now(timezone.utc)
    stmt = pg_insert(ReplayWorker).values([{"run_id": run_id, "seen_at": now} for run_id in sorted(set(payload.run_ids))])
    await db.execute(stmt.on_conflict_do_update(index_elements=["run_id"], set_={"seen_at": now}))

    job = await db.scalar(
        select(ReplayJob)
        .where(ReplayJob.run_id.in_(payload.run_ids), ReplayJob.status == "queued")
        .order_by(ReplayJob.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if not job:
        return ClaimedReplay(job=None)
    job.status = "running"
    return ClaimedReplay(job={"id": job.id, "run_id": job.run_id, "span_id": job.span_id, "input": job.input})


@replay_router.post("/{job_id}/finish", status_code=status.HTTP_204_NO_CONTENT, summary="Report how a replay ended")
async def finish_replay(job_id: UUID, payload: ReplayFinish, db: AsyncSession = Depends(get_db)):
    job = await _job(job_id, db)
    job.status, job.message, job.rewind_group_id = payload.status, payload.message, payload.rewind_group_id


async def _job(job_id: UUID, db: AsyncSession) -> ReplayJob:
    job = await db.get(ReplayJob, job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Replay {job_id} not found")
    return job


async def is_connected(run_id: UUID, db: AsyncSession) -> bool:
    """Whether a process that can replay this run is asking for work."""
    worker = await db.get(ReplayWorker, run_id)
    return worker is not None and datetime.now(timezone.utc) - worker.seen_at < _CONNECTED
