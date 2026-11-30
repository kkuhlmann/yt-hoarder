"""The `app_settings` row is INSERTed by the baseline migration, not by the SQLModel
field defaults, so `models.py`'s defaults are documentation until something checks them.
This is the check: the seeded row must equal APP_SETTINGS_DEFAULTS."""

import pytest
from sqlalchemy import create_engine, text

from models import APP_SETTINGS_DEFAULTS
from tests.alembic_runner import run_alembic, scratch_database

SCRATCH_DB = 'migration_defaults_check'

# Every settings column, since the baseline seeds them all with literals. Derived from
# the constant rather than listed, so a new column is covered the moment it is added to
# APP_SETTINGS_DEFAULTS — the migration then has to seed it or this test fails.
SEEDED_COLUMNS = tuple(APP_SETTINGS_DEFAULTS)


@pytest.fixture(scope='module')
def migrated_settings_row(postgres_container, tmp_path_factory):
    scratch_url = scratch_database(postgres_container, SCRATCH_DB)
    run_alembic(scratch_url, tmp_path_factory.mktemp('alembic-cwd'), 'upgrade', 'head')

    engine = create_engine(scratch_url)
    with engine.connect() as conn:
        columns = ', '.join(SEEDED_COLUMNS)
        query = text(f'SELECT {columns} FROM app_settings WHERE id = 1')  # noqa: S608 — literals
        row = conn.execute(query).mappings().one()
    engine.dispose()
    return dict(row)


@pytest.mark.parametrize('column', SEEDED_COLUMNS)
def test_migrated_row_matches_the_model_default(migrated_settings_row, column):
    assert migrated_settings_row[column] == APP_SETTINGS_DEFAULTS[column]
