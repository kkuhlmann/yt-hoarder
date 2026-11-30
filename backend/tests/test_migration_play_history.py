"""`add_play_history` seeds one imported play per played `playback_state` row."""

from sqlalchemy import create_engine, text

from tests.alembic_runner import run_alembic, scratch_database

SCRATCH_DB = 'migration_play_history_check'


def test_backfill_seeds_imported_plays_and_downgrades_cleanly(postgres_container, tmp_path):
    url = scratch_database(postgres_container, SCRATCH_DB)
    run_alembic(url, tmp_path, 'upgrade', 'drop_anonymous_web_client')

    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                'INSERT INTO users (id, username, password_hash, is_admin, is_approved, '
                "created_at, must_change_password) VALUES (1, 'u', 'x', true, true, now(), false)"
            )
        )
        conn.execute(
            text(
                'INSERT INTO media_details (id, url, media_type, title, channel, duration, '
                'status, created_at) VALUES '
                "(1, 'u://1', 'VIDEO', 'Watched', 'Chan', 60, 'COMPLETE', now()), "
                "(2, 'u://2', 'AUDIO', 'Opened only', 'Chan', 60, 'COMPLETE', now())"
            )
        )
        conn.execute(
            text(
                'INSERT INTO playback_state (user_id, media_details_id, playback_position, '
                "last_accessed, access_count) VALUES (1, 1, 30, '2025-06-01 12:00', 7), "
                '(1, 2, NULL, NULL, 0)'
            )
        )

    run_alembic(url, tmp_path, 'upgrade', 'head')
    with engine.connect() as conn:
        rows = conn.execute(text('SELECT * FROM play_sessions')).mappings().all()
        keep = conn.execute(text('SELECT keep_play_history FROM users')).scalar()
    assert keep is True
    assert len(rows) == 1  # access_count is not a play count; one row per played item
    play = rows[0]
    assert play['media_details_id'] == 1
    assert play['title'] == 'Watched'
    assert play['media_type'] == 'VIDEO'
    assert str(play['started_at']) == '2025-06-01 12:00:00'
    assert play['imported'] is True
    assert play['listened_seconds'] == 0
    assert play['start_position'] is None

    run_alembic(url, tmp_path, 'downgrade', 'drop_anonymous_web_client')
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT to_regclass('play_sessions')")).scalar()
    engine.dispose()
    assert exists is None
