"""Run alembic against a scratch database, for tests that check migrations themselves."""

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / 'alembic.ini'
APP_DIR = BACKEND_DIR / 'app'


def scratch_database(postgres_container, name: str) -> str:
    """Create (or recreate) an empty database; return its psycopg URL."""
    admin_url = postgres_container.get_connection_url().replace(
        'postgresql+psycopg2://', 'postgresql+psycopg://'
    )
    admin_engine = create_engine(admin_url, isolation_level='AUTOCOMMIT')
    with admin_engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS {name}'))
        conn.execute(text(f'CREATE DATABASE {name}'))
    admin_engine.dispose()
    return admin_url.rsplit('/', 1)[0] + f'/{name}'


def run_alembic(url: str, cwd: Path, *args: str) -> None:
    """Run `alembic <args>` out of process against `url`, failing the test on error.

    Out of process because migrations/env.py overwrites sqlalchemy.url from
    `config.settings`, and config.py resolves config.yml relative to the CWD — so the
    only reliable way to aim it at a scratch database is a CWD with no config.yml above
    it, plus DATABASE__URL.
    """
    env = {
        **os.environ,
        'DATABASE__URL': url.replace('postgresql+psycopg://', 'postgresql://'),
        'PYTHONPATH': str(APP_DIR),
    }
    result = subprocess.run(
        [sys.executable, '-m', 'alembic', '-c', str(ALEMBIC_INI), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f'alembic {" ".join(args)} failed:\n{result.stderr}'
