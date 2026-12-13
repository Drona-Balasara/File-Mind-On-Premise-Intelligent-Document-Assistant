"""model_config: the embedding and chat model tags an admin chose for the cluster

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_config",
        sa.Column("capability", sa.Text, primary_key=True),
        sa.Column("tag", sa.Text, nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("updated_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.CheckConstraint(
            "capability IN ('EMBED', 'GENERATE')", name="model_config_capability_check"
        ),
    )


def downgrade() -> None:
    op.drop_table("model_config")
