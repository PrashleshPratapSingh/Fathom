"""Pydantic request/response schemas — the API contract.

These schemas define the exact JSON shapes for all API communication.
Frontend TypeScript types, SDK payloads, and all backend code must match these.
See ARCHITECTURE.md Section 6 for the full contract.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.enums import (
    EvaluationPhase,
    EvaluationVerdict,
    RunStatus,
    SpanKind,
    SpanStatus,
)


# ──────────────────────────────────────────
# Request Schemas
# ──────────────────────────────────────────


class RunCreate(BaseModel):
    """Create a new trace run.

    The SDK chooses the `id`, so spans can be recorded before the backend answers.
    """

    id: UUID | None = None
    name: str = Field(..., max_length=255, examples=["Search-Summarize-Act Pipeline"])
    metadata: dict = Field(default_factory=dict)


class RunFinish(BaseModel):
    """Close a run once all its spans were sent."""

    status: Literal["completed", "failed"] = "completed"


class SpanCreate(BaseModel):
    """Create or upsert a single span.

    The `id` is client-generated (UUID4) for idempotency.
    If a span with this id already exists, it will be updated.
    """

    id: UUID
    run_id: UUID
    parent_span_id: UUID | None = None
    name: str = Field(..., max_length=255, examples=["web_search"])
    kind: SpanKind
    status: SpanStatus
    input_data: dict = Field(default_factory=dict)
    output_data: dict = Field(default_factory=dict)
    error_message: str | None = None
    latency_ms: float = Field(default=0.0, ge=0)
    token_count: int = Field(default=0, ge=0)
    model_name: str | None = Field(default=None, max_length=100)
    metadata: dict = Field(default_factory=dict)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    side_effects: str = Field(default="unknown", max_length=10)
    llm_request: dict | None = None
    cost_usd: float | None = None
    rewind_group_id: UUID | None = None  # set on the steps of a replay
    origin_span_id: UUID | None = None  # the recorded step it took the place of

    model_config = {"protected_namespaces": ()}  # allow the field name `model_name`


class SpanBatchCreate(BaseModel):
    """Batch create/upsert multiple spans (max 100 per request)."""

    spans: list[SpanCreate] = Field(..., max_length=100)


class EvaluationCreate(BaseModel):
    """Store an evaluation result for a span.

    Used by Abhishek's evaluation engine.
    """

    span_id: UUID
    phase: EvaluationPhase
    verdict: EvaluationVerdict
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    details: dict = Field(default_factory=dict)
    summary: str | None = None
    evaluator_version: str | None = None
    evaluator_model: str | None = None
    prompt_hash: str | None = None
    error_message: str | None = None


class RewindRequest(BaseModel):
    """Ask for a replay from one step on, with other inputs."""

    span_id: UUID
    mutated_input: dict


class ReplayClaim(BaseModel):
    """An agent process offers to replay these runs."""

    run_ids: list[UUID] = Field(..., max_length=1000)


class ReplayFinish(BaseModel):
    """How a claimed replay ended."""

    status: Literal["done", "failed"]
    message: str | None = None
    rewind_group_id: UUID | None = None


class CauseCreate(BaseModel):
    """The outcome of the SDK's `find_cause`."""

    span_id: UUID | None  # empty: no single step decides the outcome
    proven: bool
    confidence: float = Field(..., ge=0, le=1)
    p_value: float | None = Field(default=None, ge=0, le=1)
    fail_rate_redone: float | None = Field(default=None, ge=0, le=1)
    fail_rate_kept: float | None = Field(default=None, ge=0, le=1)
    replays: int = Field(..., ge=0)
    blocked_by: str | None = None  # a step that writes, where replays had to stop
    explanation: str
    belief: dict[UUID, float] = Field(default_factory=dict)
    restarts: dict[UUID, tuple[int, int]] = Field(default_factory=dict)  # (failed, all) replays from each step
    blame: dict[UUID, float] = Field(default_factory=dict)  # how much each step raised the chance of failing


class StepBlame(BaseModel):
    """How much one kind of step contributed to many failures, with the 95% interval."""

    name: str
    blame: float
    low: float
    high: float
    p_value: float
    runs: int


class SurveyCreate(BaseModel):
    """The outcome of the SDK's `survey_failures`."""

    name: str = Field(..., max_length=255)
    failures: int = Field(..., ge=1)
    repeat_rate: float = Field(..., ge=0, le=1)  # share of failed runs that failed again when started over
    ceiling: float = Field(..., ge=0, le=1)  # most failures that one step can have decided, as an estimate
    ceiling_sure: float = Field(..., ge=0, le=1)  # the same with 95% confidence
    replays: int = Field(..., ge=0)
    explanation: str
    by_step: list[StepBlame] = Field(default_factory=list)


# ──────────────────────────────────────────
# Response Schemas
# ──────────────────────────────────────────


class EvaluationResponse(BaseModel):
    """Evaluation result returned to clients."""

    id: UUID
    span_id: UUID
    phase: EvaluationPhase
    verdict: EvaluationVerdict
    score: float | None
    details: dict
    summary: str | None
    evaluator_version: str | None = None
    evaluator_model: str | None = None
    prompt_hash: str | None = None
    error_message: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class SpanResponse(BaseModel):
    """Span data returned to clients, with nested evaluations."""

    id: UUID
    run_id: UUID
    parent_span_id: UUID | None
    name: str
    kind: SpanKind
    status: SpanStatus
    input_data: dict
    output_data: dict
    error_message: str | None
    latency_ms: float
    token_count: int
    model_name: str | None
    metadata: dict
    started_at: datetime | None = None
    ended_at: datetime | None = None
    rewind_group_id: UUID | None = None
    rewind_depth: int = 0
    origin_span_id: UUID | None = None
    side_effects: str = "unknown"
    cost_usd: float | None = None
    created_at: datetime
    updated_at: datetime
    evaluations: list[EvaluationResponse] = []

    # Computed fields for graph UI & analysis (15.4, F-01)
    effective_verdict: EvaluationVerdict | None = None
    is_root_cause: bool = False
    root_cause_type: str | None = None  # "originating" | "propagated"

    model_config = {"from_attributes": True, "protected_namespaces": ()}


class RunResponse(BaseModel):
    """Run data returned to clients."""

    id: UUID
    name: str
    status: RunStatus
    total_tokens: int
    total_latency_ms: float
    metadata: dict
    has_rewinds: bool = False
    active_group_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
    span_count: int = 0

    model_config = {"from_attributes": True}


class SpanLinkResponse(BaseModel):
    """Data-flow edge between spans (Section 13.3)."""

    id: UUID
    run_id: UUID
    from_span_id: UUID
    to_span_id: UUID
    link_type: str = "data"

    model_config = {"from_attributes": True}


class RootCauseAttribution(BaseModel):
    """Which step is suspected or proven to have caused the failure.

    `first_flag` only points at the first step that was flagged, so the numbers stay empty.
    `replay` comes from running the agent again; an empty `span_id` then means that no
    single step decides the outcome.
    """

    span_id: UUID | None
    method: Literal["first_flag", "replay"] = "first_flag"
    proven: bool = False
    confidence: float | None = None
    p_value: float | None = None
    fail_rate_redone: float | None = None
    fail_rate_kept: float | None = None
    replays: int = 0
    blocked_by: str | None = None
    belief: dict[UUID, float] = Field(default_factory=dict)
    restarts: dict[UUID, tuple[int, int]] = Field(default_factory=dict)  # (failed, all) replays from each step
    blame: dict[UUID, float] = Field(default_factory=dict)  # how much each step raised the chance of failing
    path: list[UUID] = Field(default_factory=list)
    explanation: str


class SurveyResponse(SurveyCreate):
    id: UUID
    created_at: datetime


class CauseSummary(BaseModel):
    """What replays found about one run, in short. No step means that no single one decided the failure."""

    run_id: UUID
    name: str
    step: str | None
    proven: bool
    confidence: float


class DagResponse(BaseModel):
    """Full DAG for a run — what the frontend consumes.

    Spans are a flat list. The frontend reconstructs the tree
    using parent_span_id references and span_links.
    """

    run: RunResponse
    spans: list[SpanResponse]
    root_span_ids: list[UUID]
    links: list[SpanLinkResponse] = Field(default_factory=list)
    root_cause: RootCauseAttribution | None = None
    can_replay: bool = False  # an agent process is connected that can run it again


class ReplayState(BaseModel):
    """Where a requested replay stands."""

    id: UUID
    status: Literal["queued", "running", "done", "failed"]
    message: str | None = None
    rewind_group_id: UUID | None = None
    rewound_span_id: UUID | None = None


class ReplayWork(BaseModel):
    """One replay for the agent process to run."""

    id: UUID
    run_id: UUID
    span_id: UUID
    input: dict


class ClaimedReplay(BaseModel):
    job: ReplayWork | None


class CheckProgress(BaseModel):
    """How far the background checks of a run have come."""

    running: bool
    checked: int
    total: int
    failed: int
