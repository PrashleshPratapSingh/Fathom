"""Regression checks for rewind propagation and depth tracking."""

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import Base
from app.models import TraceRun, TraceSpan
from app.routers.rewind import rewind_run
from app.schemas import RewindRequest


@pytest.mark.asyncio
async def test_rewind_depth_respects_re_execute():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as db:
            run = TraceRun(id=uuid4(), name="test")
            root, child, leaf, sibling = [
                TraceSpan(id=uuid4(), name=name, run_id=run.id, kind="processing",
                          latency_ms=1, error_message="failed")
                for name in ("root", "child", "leaf", "sibling")
            ]
            child.parent_span_id = root.id
            leaf.parent_span_id = child.id
            db.add_all([run, root, child, leaf, sibling])
            await db.commit()

            request = RewindRequest(span_id=root.id, mutated_input={}, re_execute=False)
            result = await rewind_run(run.id, request, db)
            assert result.downstream_re_executed == []
            assert (root.rewind_depth, child.rewind_depth) == (1, 0)

            request.re_execute = True
            result = await rewind_run(run.id, request, db)
            assert result.downstream_re_executed == [child.id, leaf.id]
            assert (root.rewind_depth, child.rewind_depth, leaf.rewind_depth) == (2, 1, 1)
            assert leaf.error_message is None
            assert sibling.rewind_depth == 0
    finally:
        await engine.dispose()
