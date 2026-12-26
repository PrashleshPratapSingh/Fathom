"""Evaluation API endpoints.

Handles triggering evaluation runs on spans and runs, and storing evaluations.

Owner: Abhishek
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import CheckJob, Evaluation, TraceRun, TraceSpan
from app.routers.ingest import _eval_to_response
from app.schemas import CheckProgress, EvaluationCreate, EvaluationResponse
from app.services.evaluator import check_in_background, evaluate_span

router = APIRouter(prefix="/api/v1", tags=["Evaluations"])


@router.post(
    "/evaluations",
    response_model=EvaluationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Store an evaluation result",
)
async def create_evaluation(
    payload: EvaluationCreate,
    db: AsyncSession = Depends(get_db),
):
    """Store an evaluation result for a span.

    Uses upsert on (span_id, phase) — each span gets at most one
    evaluation per phase. Re-evaluations overwrite previous results.
    """
    # Verify the span exists
    span = await db.get(TraceSpan, payload.span_id)
    if not span:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Span {payload.span_id} not found",
        )

    stmt = pg_insert(Evaluation).values(
        span_id=payload.span_id,
        phase=payload.phase.value,
        verdict=payload.verdict.value,
        score=payload.score,
        details=payload.details,
        summary=payload.summary,
        evaluator_version=payload.evaluator_version,
        evaluator_model=payload.evaluator_model,
        prompt_hash=payload.prompt_hash,
        error_message=payload.error_message,
    )

    stmt = stmt.on_conflict_do_update(
        constraint="uq_eval_span_phase",
        set_={
            "verdict": stmt.excluded.verdict,
            "score": stmt.excluded.score,
            "details": stmt.excluded.details,
            "summary": stmt.excluded.summary,
            "evaluator_version": stmt.excluded.evaluator_version,
            "evaluator_model": stmt.excluded.evaluator_model,
            "prompt_hash": stmt.excluded.prompt_hash,
            "error_message": stmt.excluded.error_message,
        },
    )

    await db.execute(stmt)
    await db.flush()

    # Fetch the upserted evaluation
    result = await db.execute(
        select(Evaluation).where(
            Evaluation.span_id == payload.span_id,
            Evaluation.phase == payload.phase.value,
        )
    )
    evaluation = result.scalar_one()

    return _eval_to_response(evaluation)


@router.post(
    "/spans/{span_id}/evaluate",
    response_model=list[EvaluationResponse],
    status_code=status.HTTP_200_OK,
    summary="Trigger all 3 evaluation phases for a span",
)
async def trigger_span_evaluation(
    span_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    """Trigger Phase 1, Phase 2, and Phase 3 evaluation for a given span.

    Saves results to the database and returns all generated evaluation records.
    """
    span = await db.get(TraceSpan, span_id)
    if not span:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Span {span_id} not found",
        )

    evaluations = await evaluate_span(span, db)
    await db.commit()

    return [_eval_to_response(e) for e in evaluations]


@router.post(
    "/runs/{run_id}/evaluate",
    response_model=CheckProgress,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Check all steps of a run in the background",
)
async def check_run(run_id: UUID, db: AsyncSession = Depends(get_db)):
    """Start the checks and answer at once. Follow them with `GET` on the same address."""
    await _run_or_404(run_id, db, lock=True)  # so that two requests cannot both start the checks
    job = await db.get(CheckJob, run_id)
    if job and _is_running(job):
        return _progress(job)

    ran = select(TraceSpan.id).where(TraceSpan.run_id == run_id, TraceSpan.status.in_(("completed", "failed")))
    span_ids = list(await db.scalars(ran))
    if not job:
        job = CheckJob(run_id=run_id)
        db.add(job)
    job.total, job.checked, job.failed, job.updated_at = len(span_ids), 0, 0, datetime.now(timezone.utc)
    progress = _progress(job)
    await db.commit()
    check_in_background(run_id, span_ids)
    return progress


@router.get("/runs/{run_id}/evaluate", response_model=CheckProgress, summary="How far the checks of a run have come")
async def check_progress(run_id: UUID, db: AsyncSession = Depends(get_db)):
    await _run_or_404(run_id, db)
    job = await db.get(CheckJob, run_id)
    return _progress(job) if job else CheckProgress(running=False, checked=0, total=0, failed=0)


async def _run_or_404(run_id: UUID, db: AsyncSession, lock: bool = False) -> TraceRun:
    run = await db.get(TraceRun, run_id, with_for_update=lock)
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Run {run_id} not found")
    return run


def _is_running(job: CheckJob) -> bool:
    # A server that was stopped half-way leaves the count unfinished, but it no longer moves.
    return job.checked < job.total and datetime.now(timezone.utc) - job.updated_at < timedelta(minutes=2)


def _progress(job: CheckJob) -> CheckProgress:
    return CheckProgress(running=_is_running(job), checked=job.checked, total=job.total, failed=job.failed)
