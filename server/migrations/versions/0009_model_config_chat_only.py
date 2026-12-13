"""model_config: only the chat model; the embedding model is FILEMIND_EMBEDDING_MODEL again

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # An EMBED row is no longer read: the model comes from the server's .env.
    op.execute("DELETE FROM model_config WHERE capability = 'EMBED'")
    op.drop_constraint("model_config_capability_check", "model_config", type_="check")
    op.create_check_constraint(
        "model_config_capability_check", "model_config", "capability IN ('GENERATE')"
    )


def downgrade() -> None:
    op.drop_constraint("model_config_capability_check", "model_config", type_="check")
    op.create_check_constraint(
        "model_config_capability_check", "model_config", "capability IN ('EMBED', 'GENERATE')"
    )
