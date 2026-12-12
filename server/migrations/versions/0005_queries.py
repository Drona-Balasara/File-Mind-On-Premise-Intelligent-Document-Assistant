"""queries: question history with answers and sources

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TSTZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "queries",
        sa.Column("id", UUID, primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("answer", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("error", sa.Text),
        sa.Column("sources", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("search_mode", sa.Text),
        sa.Column("model", sa.Text),
        sa.Column("worker_id", UUID, sa.ForeignKey("workers.id", ondelete="SET NULL")),
        sa.Column("created_at", TSTZ, nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", TSTZ),
        sa.CheckConstraint(
            "status IN ('pending', 'answering', 'done', 'failed')", name="queries_status_check"
        ),
    )
    op.create_index("ix_queries_user_created", "queries", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_queries_user_created", "queries")
    op.drop_table("queries")
