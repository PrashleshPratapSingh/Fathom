"""replays, root causes and background checks

Revision ID: b41d7c0a9e52
Revises: 76c608de25f8
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b41d7c0a9e52"
down_revision = "76c608de25f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The server creates missing tables when it starts, so they may be here already.
    run = lambda: sa.ForeignKey("trace_runs.id", ondelete="CASCADE")
    op.create_table(
        "root_causes",
        sa.Column("run_id", sa.UUID(), run(), primary_key=True),
        sa.Column("span_id", sa.UUID(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    op.create_table(
        "replay_jobs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("run_id", sa.UUID(), run(), nullable=False),
        sa.Column("span_id", sa.UUID(), nullable=False),
        sa.Column("input", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("rewind_group_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    op.create_index(
        "idx_replay_jobs_open", "replay_jobs", ["run_id"], postgresql_where=sa.text("status = 'queued'"), if_not_exists=True
    )
    op.create_table(
        "replay_workers",
        sa.Column("run_id", sa.UUID(), primary_key=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    op.create_table(
        "check_jobs",
        sa.Column("run_id", sa.UUID(), run(), primary_key=True),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("checked", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )


def downgrade() -> None:
    for table in ("check_jobs", "replay_workers", "replay_jobs", "root_causes"):
        op.drop_table(table)
