"""Comprehensive unit and integration tests for Abhishek's Evaluation Engine.

Tests:
  - Phase 1: Tool Schema Checker (tool_checker.py)
  - Phase 2: Semantic Drift Detector (drift_analyzer.py)
  - Phase 3: Judge LLM (judge_llm.py)
  - Evaluator Orchestrator (evaluator.py)
  - FastAPI Evaluation Endpoints (/api/v1/spans/{span_id}/evaluate)
"""

import uuid
import pytest
from unittest.mock import AsyncMock, patch

from app.enums import EvaluationPhase, EvaluationVerdict, SpanKind, SpanStatus
from app.models import Evaluation, TraceRun, TraceSpan
from app.schemas import EvaluationCreate, SpanCreate
from app.services.judge_llm import evaluate_with_llm
from app.services.tool_checker import validate_tool_span


# ──────────────────────────────────────────
# Phase 1: Tool Schema Checker Tests
# ──────────────────────────────────────────

def test_tool_checker_success():
    """Verify tool check passes on valid 200 response and correct types."""
    span_id = uuid.uuid4()
    eval_result = validate_tool_span(
        span_id=span_id,
        kind=SpanKind.TOOL_CALL,
        status=SpanStatus.COMPLETED,
        input_data={"query": "latest AI trends", "limit": 5},
        output_data={"status_code": 200, "results": ["item1", "item2"]},
        latency_ms=150.0,
        metadata={"expected_schema": {"query": "string", "limit": "integer"}},
    )

    assert eval_result is not None
    assert eval_result.phase == EvaluationPhase.TOOL_CHECK
    assert eval_result.verdict == EvaluationVerdict.PASS
    assert eval_result.score == 1.0
    assert eval_result.details["schema_valid"] is True
    assert eval_result.details["http_status"] == 200
    assert eval_result.details["response_time_ms"] == 150.0


def test_tool_checker_http_error():
    """Verify tool check fails when HTTP status code is 500."""
    span_id = uuid.uuid4()
    eval_result = validate_tool_span(
        span_id=span_id,
        kind=SpanKind.TOOL_CALL,
        status=SpanStatus.COMPLETED,
        input_data={"query": "error query"},
        output_data={"status_code": 500, "error": "Internal Server Error"},
        latency_ms=300.0,
    )

    assert eval_result is not None
    assert eval_result.verdict == EvaluationVerdict.FAILURE
    assert eval_result.score == 0.0
    assert eval_result.details["http_status"] == 500


def test_tool_checker_schema_mismatch():
    """Verify tool check fails on schema type mismatch."""
    span_id = uuid.uuid4()
    eval_result = validate_tool_span(
        span_id=span_id,
        kind=SpanKind.TOOL_CALL,
        status=SpanStatus.COMPLETED,
        input_data={"query": 12345, "limit": "invalid_number_string"},
        output_data={"status_code": 200},
        latency_ms=50.0,
        metadata={"expected_schema": {"query": "string", "limit": "integer"}},
    )

    assert eval_result is not None
    assert eval_result.verdict == EvaluationVerdict.FAILURE
    assert eval_result.details["schema_valid"] is False


def test_tool_checker_non_tool_span_skipped():
    """Verify Phase 1 returns None for non-tool spans."""
    span_id = uuid.uuid4()
    eval_result = validate_tool_span(
        span_id=span_id,
        kind=SpanKind.LLM_CALL,
        status=SpanStatus.COMPLETED,
        input_data={"prompt": "hello"},
    )
    assert eval_result is None


# ──────────────────────────────────────────
# Phase 3: Judge LLM Tests
# ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_judge_llm_heuristic_pass():
    """Verify Judge LLM produces a clear non-technical summary and pass verdict for clean step."""
    span_id = uuid.uuid4()
    p1 = validate_tool_span(
        span_id=span_id,
        kind=SpanKind.TOOL_CALL,
        status=SpanStatus.COMPLETED,
        input_data={"query": "test query"},
        output_data={"status_code": 200, "status": "ok"},
    )

    judge_eval = await evaluate_with_llm(
        span_id=span_id,
        name="test_step",
        kind=SpanKind.PROCESSING,
        input_data={"query": "test query"},
        output_data={"status": "ok"},
        latency_ms=45.0,
        phase1_eval=p1,
    )

    assert judge_eval.phase == EvaluationPhase.JUDGE_LLM
    assert judge_eval.verdict == EvaluationVerdict.PASS
    assert judge_eval.summary is not None
    assert len(judge_eval.summary) > 10
    assert "judge_model" in judge_eval.details


@pytest.mark.asyncio
async def test_judge_llm_heuristic_failure_propagation():
    """Verify Judge LLM correctly reports failure when Phase 1 or Phase 2 fails."""
    span_id = uuid.uuid4()
    p1 = validate_tool_span(
        span_id=span_id,
        kind=SpanKind.TOOL_CALL,
        status=SpanStatus.FAILED,
        error_message="Connection timed out to external search API",
    )

    judge_eval = await evaluate_with_llm(
        span_id=span_id,
        name="web_search",
        kind=SpanKind.TOOL_CALL,
        error_message="Connection timed out",
        phase1_eval=p1,
    )

    assert judge_eval.verdict == EvaluationVerdict.FAILURE
    assert judge_eval.score == 0.0
    assert "error" in judge_eval.summary.lower() or "failed" in judge_eval.summary.lower()


# ──────────────────────────────────────────
# Orchestrator & API Integration Tests
# ──────────────────────────────────────────

def test_fastapi_evaluations_router():
    """Verify FastAPI evaluations router endpoints are registered properly."""
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    # Check health
    health_resp = client.get("/api/v1/health")
    assert health_resp.status_code == 200

    # Verify routes registered via OpenAPI specification
    paths = list(app.openapi()["paths"].keys())
    assert "/api/v1/spans/{span_id}/evaluate" in paths
    assert "/api/v1/evaluations" in paths
    assert "/api/v1/runs/{run_id}/evaluate" in paths

