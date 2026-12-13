"""tasks: an index for the admin pages' counts of finished and failed tasks

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_tasks_status_finished", "tasks", ["status", "finished_at"])


def downgrade() -> None:
    op.drop_index("ix_tasks_status_finished", table_name="tasks")
