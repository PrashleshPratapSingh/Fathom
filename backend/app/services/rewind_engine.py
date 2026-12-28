"""Rewind state and descendant traversal for a single trace run."""

from collections import defaultdict, deque
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.enums import SpanStatus
from app.models import TraceSpan


def mark_rewound(span: TraceSpan) -> None:
    span.status = SpanStatus.REWOUND.value
    span.error_message = None
    span.rewind_depth = (span.rewind_depth or 0) + 1


async def find_downstream_spans(
    db: AsyncSession, span_id: UUID, run_id: UUID
) -> list[TraceSpan]:
    """Load the run once and visit each descendant once, even for cyclic input."""
    spans = await db.scalars(select(TraceSpan).where(TraceSpan.run_id == run_id))
    children = defaultdict(list)
    for span in spans:
        children[span.parent_span_id].append(span)

    downstream = []
    seen = {span_id}
    queue = deque(children[span_id])
    while queue:
        child = queue.popleft()
        if child.id in seen:
            continue
        seen.add(child.id)
        downstream.append(child)
        queue.extend(children[child.id])
    return downstream
