from alembic import command
from conftest import alembic_config


def test_models_match_migrations(engine):
    # Fails when a model changes without a matching Alembic migration.
    command.check(alembic_config())
