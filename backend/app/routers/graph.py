"""Graph and Run Query Endpoints.

Provides endpoints to list agent runs and fetch complete causal DAGs
for visualization in React Flow. Includes root-cause attribution (F-01).

Owner: Abhishek (formerly Rushikesh)
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.database import get_db
from app.enums import EvaluationVerdict, SpanStatus
from app.models import Evaluation, RootCause, SpanLink, TraceRun, TraceSpan
from app.routers.rewind import is_connected
from app.schemas import (
    CauseCreate,
    DagResponse,
    EvaluationResponse,
    RootCauseAttribution,
    RunResponse,
    SpanLinkResponse,
    SpanResponse,
)
from app.utils.verdict import compute_effective_verdict

logger = logging.getLogger("fathom.graph")

router = APIRouter(prefix="/api/v1/runs", tags=["Graph & Runs"])


def _eval_to_response(evaluation: Evaluation) -> EvaluationResponse:
    """Convert an Evaluation ORM model to EvaluationResponse."""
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


def _is_flagged(span: SpanResponse) -> bool:
    return span.status == SpanStatus.FAILED or span.effective_verdict in (
        EvaluationVerdict.FAILURE,
        EvaluationVerdict.WARNING,
    )


def _cause_from_replays(cause: RootCause, spans: list[SpanResponse]) -> RootCauseAttribution:
    """Show what replays found, and mark the flagged steps that came after the cause."""
    origin = next((span for span in spans if span.id == cause.span_id), None)
    path = []
    if origin:
        origin.is_root_cause, origin.root_cause_type = True, "originating"
        start = origin.started_at or origin.created_at
        later = [
            span
            for span in spans
            if span is not origin
            and not span.rewind_group_id
            and _is_flagged(span)
            and (span.started_at or span.created_at) >= start
        ]
        later.sort(key=lambda span: span.started_at or span.created_at)
        for span in later:
            span.root_cause_type = "propagated"
        path = [origin.id, *(span.id for span in later)]
    return RootCauseAttribution(method="replay", span_id=cause.span_id, path=path, **cause.details)


def _suspect_first_flag(
    spans: list[SpanResponse],
    links: list[SpanLink],
) -> RootCauseAttribution | None:
    """Point at the first step that went wrong, judging only by what was recorded.

    This is a starting point, not a proof: it cannot tell a step that caused the
    failure from one that merely failed first, so it reports no confidence.

    A call that contains a failing call failed because of it, and a step that was
    fed by a failing step inherited its problem. Neither can be the origin.
    """

    def severity(span: SpanResponse) -> int:
        if span.status == SpanStatus.FAILED or span.effective_verdict == EvaluationVerdict.FAILURE:
            return 2
        return 1 if span.effective_verdict == EvaluationVerdict.WARNING else 0

    flagged = {span.id: span for span in spans if severity(span)}
    if not flagged:
        return None

    parents = {span.id: span.parent_span_id for span in spans}
    feeds: dict[UUID, list[UUID]] = {}
    for link in links:
        feeds.setdefault(link.from_span_id, []).append(link.to_span_id)

    explained: set[UUID] = set()  # flagged only because of another flagged step
    for span_id in flagged:
        seen = {span_id}
        ancestor = parents.get(span_id)
        while ancestor and ancestor not in seen:
            seen.add(ancestor)
            ancestor = parents.get(ancestor)
        waiting = list(feeds.get(span_id, []))
        while waiting:
            fed = waiting.pop()
            if fed not in seen:
                seen.add(fed)
                waiting.extend(feeds.get(fed, []))
        explained |= seen - {span_id}

    candidates = [span for span in flagged.values() if span.id not in explained] or list(flagged.values())
    origin = min(candidates, key=lambda span: (-severity(span), span.started_at or span.created_at))

    for span in flagged.values():
        span.root_cause_type = "propagated"
    origin.root_cause_type = "originating"
    origin.is_root_cause = True

    later = sorted(
        (span for span in flagged.values() if span.id != origin.id),
        key=lambda span: span.started_at or span.created_at,
    )
    return RootCauseAttribution(
        span_id=origin.id,
        path=[origin.id, *(span.id for span in later)],
        explanation=(
            f"'{origin.name}' is the first step that went wrong. "
            "This is a guess from the recording; it has not been tested by re-running the step."
        ),
    )


# ──────────────────────────────────────────
# GET /api/v1/runs — List runs with pagination
# ──────────────────────────────────────────


@router.get(
    "",
    response_model=list[RunResponse],
    summary="List agent runs with pagination and span counts",
)
async def list_runs(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """List runs ordered newest first with computed span_count in a single query.

    Avoids N+1 query overhead by using a correlated scalar subquery for span counting.
    """
    span_count_subq = (
        select(func.count(TraceSpan.id))
        .where(TraceSpan.run_id == TraceRun.id, TraceSpan.rewind_group_id.is_(None))
        .scalar_subquery()
    )

    query = (
        select(TraceRun, span_count_subq.label("span_count"))
        .order_by(TraceRun.created_at.desc())
        .offset(offset)
        .limit(limit)
    )

    result = await db.execute(query)
    rows = result.all()

    runs_response: list[RunResponse] = []
    for run, count in rows:
        runs_response.append(
            RunResponse(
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
                span_count=count or 0,
            )
        )

    return runs_response


# ──────────────────────────────────────────
# POST /api/v1/runs/{run_id}/cause — What replays showed
# ──────────────────────────────────────────


@router.post(
    "/{run_id}/cause",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Store the cause that replays found for a failed run",
)
async def store_cause(run_id: UUID, payload: CauseCreate, db: AsyncSession = Depends(get_db)):
    """Keep the outcome of the SDK's `find_cause`. A newer one replaces it."""
    run = await db.get(TraceRun, run_id)
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Run {run_id} not found")
    run.status = "failed"  # whoever searched for a cause judged the outcome bad
    if payload.span_id:
        span = await db.get(TraceSpan, payload.span_id)
        if not span or span.run_id != run_id:
            raise HTTPException(422, f"Step {payload.span_id} does not belong to run {run_id}")
    values = {"span_id": payload.span_id, "details": payload.model_dump(mode="json", exclude={"span_id"})}
    await db.execute(
        pg_insert(RootCause)
        .values(run_id=run_id, **values)
        .on_conflict_do_update(index_elements=["run_id"], set_=values)
    )


# ──────────────────────────────────────────
# GET /api/v1/runs/{run_id}/dag — Full causal DAG
# ──────────────────────────────────────────


@router.get(
    "/{run_id}/dag",
    response_model=DagResponse,
    summary="Get full causal DAG tree with evaluations for a run",
)
async def get_run_dag(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    """Fetch complete causal execution tree for rendering in React Flow.

    - Excludes heavy vector embeddings from serialization.
    - Resolves root nodes (handling potential out-of-order parent ingestion).
    - Computes effective verdict per span (Section 15.4).
    - Computes root-cause attribution (F-01).
    - Returns 404 if run not found.
    """
    # 1. Fetch Run + Span Count
    span_count_subq = (
        select(func.count(TraceSpan.id))
        .where(TraceSpan.run_id == TraceRun.id, TraceSpan.rewind_group_id.is_(None))
        .scalar_subquery()
    )

    run_result = await db.execute(
        select(TraceRun, span_count_subq.label("span_count")).where(TraceRun.id == run_id)
    )
    run_row = run_result.first()
    if not run_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run {run_id} not found",
        )
    run, count = run_row

    # 2. Fetch Spans with evaluations (deferring embedding to save bandwidth)
    spans_result = await db.execute(
        select(TraceSpan)
        .where(TraceSpan.run_id == run_id)
        .options(
            defer(TraceSpan.embedding),
            selectinload(TraceSpan.evaluations),
        )
        .order_by(TraceSpan.created_at.asc())
    )
    spans = list(spans_result.scalars().all())

    # 3. Fetch Span Links (data-flow edges)
    links_result = await db.execute(
        select(SpanLink).where(SpanLink.run_id == run_id)
    )
    links = list(links_result.scalars().all())

    # 4. Convert spans to response models and compute effective verdicts
    span_ids_set = {span.id for span in spans}
    span_responses: list[SpanResponse] = []

    for span in spans:
        eval_resps = [_eval_to_response(e) for e in span.evaluations] if span.evaluations else []
        eff_verdict = compute_effective_verdict(eval_resps) if eval_resps else None

        span_responses.append(
            SpanResponse(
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
                evaluations=eval_resps,
                effective_verdict=eff_verdict,
            )
        )

    # 5. Compute root spans (parent is None OR parent was not ingested)
    root_span_ids = [
        span.id
        for span in spans
        if span.parent_span_id is None or span.parent_span_id not in span_ids_set
    ]

    # 6. Root cause (F-01): what replays showed, or else a first guess from the recording
    found = await db.get(RootCause, run_id)
    if found:
        root_cause = _cause_from_replays(found, span_responses)
    else:
        root_cause = _suspect_first_flag([s for s in span_responses if not s.rewind_group_id], links)

    return DagResponse(
        can_replay=await is_connected(run.id, db),
        run=RunResponse(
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
            span_count=count or 0,
        ),
        spans=span_responses,
        root_span_ids=root_span_ids,
        links=[
            SpanLinkResponse(
                id=link.id,
                run_id=link.run_id,
                from_span_id=link.from_span_id,
                to_span_id=link.to_span_id,
                link_type=link.link_type,
            )
            for link in links
        ],
        root_cause=root_cause,
    )
