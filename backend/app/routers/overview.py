"""Many runs together: what decided each failure, and what the failures have in common."""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import RootCause, Survey, TraceRun, TraceSpan
from app.schemas import CauseSummary, SurveyCreate, SurveyResponse

router = APIRouter(prefix="/api/v1", tags=["Overview"])


@router.get("/causes", response_model=list[CauseSummary], summary="What replays found, for the newest examined runs")
async def list_causes(limit: int = Query(default=200, ge=1, le=1000), db: AsyncSession = Depends(get_db)):
    found = await db.execute(
        select(RootCause, TraceRun.name, TraceSpan.name)
        .join(TraceRun, TraceRun.id == RootCause.run_id)
        .outerjoin(TraceSpan, TraceSpan.id == RootCause.span_id)
        .order_by(RootCause.created_at.desc())
        .limit(limit)
    )
    return [
        CauseSummary(
            run_id=cause.run_id, name=run, step=step, proven=cause.details["proven"], confidence=cause.details["confidence"]
        )
        for cause, run, step in found
    ]


@router.post("/surveys", status_code=status.HTTP_204_NO_CONTENT, summary="Store the outcome of the SDK's survey_failures")
async def store_survey(payload: SurveyCreate, db: AsyncSession = Depends(get_db)):
    db.add(Survey(name=payload.name, details=payload.model_dump(mode="json", exclude={"name"})))


@router.get("/surveys", response_model=list[SurveyResponse], summary="Surveys, newest first")
async def list_surveys(limit: int = Query(default=10, ge=1, le=100), db: AsyncSession = Depends(get_db)):
    found = await db.scalars(select(Survey).order_by(Survey.created_at.desc()).limit(limit))
    return [SurveyResponse(id=one.id, name=one.name, created_at=one.created_at, **one.details) for one in found]
