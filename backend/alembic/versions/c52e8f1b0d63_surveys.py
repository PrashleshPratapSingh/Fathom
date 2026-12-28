"""surveys of many failed runs

Revision ID: c52e8f1b0d63
Revises: b41d7c0a9e52
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c52e8f1b0d63"
down_revision = "b41d7c0a9e52"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The server creates missing tables when it starts, so it may be here already.
    op.create_table(
        "surveys",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_table("surveys")
