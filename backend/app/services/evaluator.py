"""Checks recorded steps: deterministic tool checks first, then the judge.

There is no text-similarity check. We measured one (MiniLM embeddings of input and output): it
flagged 13 of 20 correct answers and could not tell right from wrong ones (AUC 0.46).
"""

import asyncio
import logging
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session_factory
from app.models import CheckJob, Evaluation, TraceSpan
from app.schemas import EvaluationCreate
from app.services.judge_llm import evaluate_with_llm
from app.services.tool_checker import validate_tool_span

logger = logging.getLogger("fathom.evaluator")

_AT_ONCE = 4  # steps checked at the same time, so that a judge with rate limits keeps up
_running: set[asyncio.Task] = set()  # asyncio itself only keeps weak references


async def evaluate_span(span: TraceSpan, db: AsyncSession) -> list[Evaluation]:
    """Check one step, store the results and return them."""
    eval_creates: list[EvaluationCreate] = []
    tool_check = validate_tool_span(
        span_id=span.id,
        kind=span.kind,
        status=span.status,
        input_data=span.input_data or {},
        output_data=span.output_data or {},
        error_message=span.error_message,
        latency_ms=span.latency_ms,
        metadata=span.metadata_ or {},
    )
    if tool_check is not None:
        eval_creates.append(tool_check)
    eval_creates.append(
        await evaluate_with_llm(
            span_id=span.id,
            name=span.name,
            kind=span.kind,
            input_data=span.input_data or {},
            output_data=span.output_data or {},
            error_message=span.error_message,
            latency_ms=span.latency_ms,
            phase1_eval=tool_check,
        )
    )

    # ─── Persist evaluations with UPSERT on (span_id, phase) ───
    saved_evaluations: list[Evaluation] = []

    for eval_create in eval_creates:
        stmt = pg_insert(Evaluation).values(
            span_id=eval_create.span_id,
            phase=eval_create.phase.value,
            verdict=eval_create.verdict.value,
            score=eval_create.score,
            details=eval_create.details,
            summary=eval_create.summary,
            evaluator_version=eval_create.evaluator_version,
            evaluator_model=eval_create.evaluator_model,
            prompt_hash=eval_create.prompt_hash,
            error_message=eval_create.error_message,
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

    # Query back the saved evaluation rows
    result = await db.execute(
        select(Evaluation).where(Evaluation.span_id == span.id).order_by(Evaluation.created_at)
    )
    saved_evaluations = list(result.scalars().all())

    return saved_evaluations


def check_in_background(run_id: UUID, span_ids: list[UUID]):
    """Check steps without making anyone wait. Progress is kept in the run's `CheckJob`."""
    task = asyncio.create_task(_check(run_id, span_ids))
    _running.add(task)
    task.add_done_callback(_running.discard)


async def _check(run_id: UUID, span_ids: list[UUID]):
    slots = asyncio.Semaphore(_AT_ONCE)

    async def one(span_id: UUID):
        async with slots:
            failed = 0
            try:
                async with async_session_factory() as db:  # stored step by step, so results show up early
                    await evaluate_span(await db.get(TraceSpan, span_id), db)
                    await db.commit()
            except Exception:
                logger.exception("Could not check step %s", span_id)
                failed = 1
            async with async_session_factory() as db:
                await db.execute(
                    update(CheckJob)
                    .where(CheckJob.run_id == run_id)
                    .values(checked=CheckJob.checked + 1, failed=CheckJob.failed + failed, updated_at=func.now())
                )
                await db.commit()

    await asyncio.gather(*map(one, span_ids))
