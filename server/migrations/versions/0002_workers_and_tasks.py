"""workers and tasks

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TSTZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "workers",
        sa.Column("id", UUID, primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("name", sa.Text, nullable=False, unique=True),
        sa.Column("token_hash", sa.Text, nullable=False, unique=True),
        sa.Column(
            "capabilities",
            ARRAY(sa.Text),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("state", sa.Text, nullable=False, server_default="active"),
        sa.Column("last_heartbeat", TSTZ),
        sa.Column("metrics", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", TSTZ, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "state IN ('active', 'draining', 'disabled')", name="workers_state_check"
        ),
    )

    op.create_table(
        "tasks",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="queued"),
        sa.Column("priority", sa.Integer, nullable=False, server_default=sa.text("10")),
        sa.Column("payload", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("result", JSONB),
        sa.Column("error", sa.Text),
        sa.Column("worker_id", UUID, sa.ForeignKey("workers.id", ondelete="SET NULL")),
        sa.Column("lease_until", TSTZ),
        sa.Column("attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer, nullable=False, server_default=sa.text("3")),
        sa.Column("created_at", TSTZ, nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", TSTZ),
        sa.Column("finished_at", TSTZ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'dead')", name="tasks_status_check"
        ),
        sa.CheckConstraint(
            "type IN ('EXTRACT', 'OCR', 'EMBED', 'GENERATE', 'SUMMARIZE')",
            name="tasks_type_check",
        ),
    )
    op.create_index("ix_tasks_worker_id", "tasks", ["worker_id"])
    op.create_index(
        "ix_tasks_claimable",
        "tasks",
        ["type", "priority", "id"],
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "ix_tasks_running_lease",
        "tasks",
        ["lease_until"],
        postgresql_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    op.drop_table("tasks")
    op.drop_table("workers")
