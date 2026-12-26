"""Telemetry ingestion endpoints.

Handles creation and upsert of trace runs and spans.
These are the first endpoints the SDK calls to ship telemetry data.

Owner: Prashlesh
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, func, not_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.database import get_db
from app.models import Evaluation, TraceRun, TraceSpan
from app.schemas import (
    EvaluationResponse,
    RunCreate,
    RunFinish,
    RunResponse,
    SpanBatchCreate,
    SpanCreate,
    SpanResponse,
)
from app.utils.verdict import compute_effective_verdict

router = APIRouter(prefix="/api/v1/traces", tags=["Telemetry Ingestion"])


# ──────────────────────────────────────────
# Helper: convert ORM model → Pydantic response
# ──────────────────────────────────────────


def _run_to_response(run: TraceRun, span_count: int = 0) -> RunResponse:
    """Convert a TraceRun ORM instance to a RunResponse."""
    return RunResponse(
        id=run.id,
        name=run.name,
        status=run.status,
        total_tokens=run.total_tokens,
        total_latency_ms=run.total_latency_ms,
        metadata=run.metadata_ or {},
        has_rewinds=run.has_rewinds,
        active_group_id=run.active_group_id,
        created_at=run.created_at,
        updated_at=run.updated_at,
        span_count=span_count,
    )


def _eval_to_response(evaluation: Evaluation) -> EvaluationResponse:
    """Convert an Evaluation ORM instance to an EvaluationResponse."""
    return EvaluationResponse(
        id=evaluation.id,
        span_id=evaluation.span_id,
        phase=evaluation.phase,
        verdict=evaluation.verdict,
        score=evaluation.score,
        details=evaluation.details or {},
        summary=evaluation.summary,
        evaluator_version=evaluation.evaluator_version,
        evaluator_model=evaluation.evaluator_model,
        prompt_hash=evaluation.prompt_hash,
        error_message=evaluation.error_message,
        created_at=evaluation.created_at,
    )


def _span_to_response(span: TraceSpan) -> SpanResponse:
    """Convert a TraceSpan ORM instance to a SpanResponse."""
    eval_responses = [_eval_to_response(e) for e in span.evaluations] if span.evaluations else []
    eff_verdict = compute_effective_verdict(eval_responses) if eval_responses else None

    return SpanResponse(
        id=span.id,
        run_id=span.run_id,
        parent_span_id=span.parent_span_id,
        name=span.name,
        kind=span.kind,
        status=span.status,
        input_data=span.input_data or {},
        output_data=span.output_data or {},
        error_message=span.error_message,
        latency_ms=span.latency_ms,
        token_count=span.token_count,
        model_name=span.model_name,
        metadata=span.metadata_ or {},
        started_at=span.started_at,
        ended_at=span.ended_at,
        rewind_group_id=span.rewind_group_id,
        rewind_depth=span.rewind_depth or 0,
        origin_span_id=span.origin_span_id,
        side_effects=span.side_effects or "unknown",
        cost_usd=float(span.cost_usd) if span.cost_usd is not None else None,
        created_at=span.created_at,
        updated_at=span.updated_at,
        evaluations=eval_responses,
        effective_verdict=eff_verdict,
    )


# ──────────────────────────────────────────
# POST /api/v1/traces/runs — Create a new run
# ──────────────────────────────────────────


@router.post(
    "/runs",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new trace run",
)
async def create_run(
    payload: RunCreate,
    db: AsyncSession = Depends(get_db),
):
    """Create a new trace run.

    A run is the top-level container for all spans (steps) in a single
    agent execution. The SDK calls this once at the start of a pipeline.
    """
    values = {"name": payload.name, "metadata_": payload.metadata}
    if payload.id:
        values["id"] = payload.id
    stmt = pg_insert(TraceRun).values(**values)
    # Spans may arrive first and create a placeholder run, so fill that one in.
    stmt = stmt.on_conflict_do_update(
        index_elements=["id"],
        set_={"name": stmt.excluded.name, "metadata": stmt.excluded.metadata},
    ).returning(TraceRun)
    run = (await db.execute(stmt)).scalar_one()

    return _run_to_response(run, span_count=0)


# ──────────────────────────────────────────
# POST /api/v1/traces/runs/{run_id}/finish — Close a run
# ──────────────────────────────────────────


@router.post(
    "/runs/{run_id}/finish",
    response_model=RunResponse,
    summary="Mark a run as completed or failed and compute its totals",
)
async def finish_run(
    run_id: UUID,
    payload: RunFinish,
    db: AsyncSession = Depends(get_db),
):
    """Set the final status and add up tokens and wall-clock time of the original steps."""
    run = await db.get(TraceRun, run_id)
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Run {run_id} not found")

    elapsed = func.max(TraceSpan.ended_at) - func.min(TraceSpan.started_at)
    count, tokens, seconds = (
        await db.execute(
            select(func.count(), func.coalesce(func.sum(TraceSpan.token_count), 0), func.extract("epoch", elapsed))
            .where(TraceSpan.run_id == run_id, TraceSpan.rewind_group_id.is_(None))
        )
    ).one()

    run.status = payload.status
    run.total_tokens = tokens
    run.total_latency_ms = float(seconds or 0) * 1000
    await db.flush()
    await db.refresh(run)

    return _run_to_response(run, span_count=count)


# ──────────────────────────────────────────
# POST /api/v1/traces/spans — Upsert a single span
# ──────────────────────────────────────────


_TERMINAL = ("completed", "failed", "cancelled", "rewound", "skipped")


async def _upsert_spans(spans: list[SpanCreate], db: AsyncSession) -> list[TraceSpan]:
    """Insert or update spans in a fixed number of queries. Safe to repeat.

    - A child may arrive before its parent, and a span before its run (S-01, S-02).
    - A late "running" update never overwrites a finished span (S-03).
    """
    latest: dict[UUID, SpanCreate] = {}
    for span in spans:
        known = latest.get(span.id)
        if known and known.status.value in _TERMINAL and span.status.value == "running":
            continue
        latest[span.id] = span
    if not latest:
        return []

    run_ids = {span.run_id for span in latest.values()}
    await db.execute(
        pg_insert(TraceRun)
        .values([{"id": run_id, "name": f"Run {str(run_id)[:8]}"} for run_id in run_ids])
        .on_conflict_do_nothing(index_elements=["id"])
    )

    stmt = pg_insert(TraceSpan).values(
        [
            {**span.model_dump(exclude={"metadata"}, mode="python"), "metadata_": span.metadata,
             "kind": span.kind.value, "status": span.status.value}
            for span in latest.values()
        ]
    )
    updated = (
        "status", "output_data", "error_message", "latency_ms", "token_count", "metadata", "model_name",
        "started_at", "ended_at", "side_effects", "llm_request", "cost_usd", "rewind_group_id",
        "origin_span_id", "updated_at",
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["id"],
        set_={column: stmt.excluded[column] for column in updated},
        where=not_(and_(TraceSpan.status.in_(_TERMINAL), stmt.excluded.status == "running")),
    )
    await db.execute(stmt)
    if replayed := {span.run_id for span in latest.values() if span.rewind_group_id}:
        await db.execute(update(TraceRun).where(TraceRun.id.in_(replayed)).values(has_rewinds=True))

    stored = await db.execute(
        select(TraceSpan)
        .where(TraceSpan.id.in_(latest))
        .options(defer(TraceSpan.embedding), selectinload(TraceSpan.evaluations))
        .execution_options(populate_existing=True)
    )
    by_id = {span.id: span for span in stored.scalars()}
    return [by_id[span_id] for span_id in latest]


@router.post(
    "/spans",
    response_model=SpanResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create or update a single span",
)
async def create_span(
    payload: SpanCreate,
    db: AsyncSession = Depends(get_db),
):
    """Upsert a single span.

    Idempotent: if a span with the given ID already exists, it will be
    updated with the new data. This handles network retries gracefully.
    """
    (span,) = await _upsert_spans([payload], db)
    return _span_to_response(span)


# ──────────────────────────────────────────
# POST /api/v1/traces/spans/batch — Upsert up to 100 spans
# ──────────────────────────────────────────


@router.post(
    "/spans/batch",
    response_model=list[SpanResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Batch create or update spans (max 100)",
)
async def create_spans_batch(
    payload: SpanBatchCreate,
    db: AsyncSession = Depends(get_db),
):
    """Batch upsert multiple spans in a single request.

    Accepts up to 100 spans and stores them together.
    This is the primary endpoint the SDK uses for efficient telemetry shipping.
    """
    return [_span_to_response(span) for span in await _upsert_spans(payload.spans, db)]
