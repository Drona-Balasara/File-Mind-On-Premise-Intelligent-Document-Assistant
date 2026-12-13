"""queries: a stopped status, for questions the asker stopped

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "status IN ('pending', 'answering', 'done', 'failed')"
NEW = "status IN ('pending', 'answering', 'done', 'failed', 'stopped')"


def upgrade() -> None:
    op.drop_constraint("queries_status_check", "queries", type_="check")
    op.create_check_constraint("queries_status_check", "queries", NEW)


def downgrade() -> None:
    # The old schema has no stopped status: keep those questions as failed, saying why.
    op.execute(
        "UPDATE queries SET status = 'failed', error = 'Stopped by the asker'"
        " WHERE status = 'stopped'"
    )
    op.drop_constraint("queries_status_check", "queries", type_="check")
    op.create_check_constraint("queries_status_check", "queries", OLD)
