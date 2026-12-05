"""`add_play_history` seeds one imported row per played `playback_state` row, carrying its
`access_count` as `plays`; `drop_playback_access_count` then drops that column."""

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
                "(2, 'u://2', 'AUDIO', 'Never played', 'Chan', 60, 'COMPLETE', now()), "
                "(3, 'u://3', 'AUDIO', 'Played, uncounted', 'Chan', 60, 'COMPLETE', now())"
            )
        )
        conn.execute(
            text(
                'INSERT INTO playback_state (user_id, media_details_id, playback_position, '
                "last_accessed, access_count) VALUES (1, 1, 30, '2025-06-01 12:00', 7), "
                "(1, 2, NULL, NULL, 0), (1, 3, NULL, '2025-06-02 12:00', 0)"
            )
        )

    run_alembic(url, tmp_path, 'upgrade', 'head')
    with engine.connect() as conn:
        rows = (
            conn.execute(text('SELECT * FROM play_sessions ORDER BY media_details_id'))
            .mappings()
            .all()
        )
        keep = conn.execute(text('SELECT keep_play_history FROM users')).scalar()
        access_count_left = conn.execute(
            text(
                'SELECT count(*) FROM information_schema.columns '
                "WHERE table_name = 'playback_state' AND column_name = 'access_count'"
            )
        ).scalar()
    assert keep is True
    assert access_count_left == 0
    assert [(r['media_details_id'], r['plays']) for r in rows] == [(1, 7), (3, 1)]
    play = rows[0]
    assert play['media_details_id'] == 1
    assert play['title'] == 'Watched'
    assert play['media_type'] == 'VIDEO'
    assert str(play['started_at']) == '2025-06-01 12:00:00'
    assert play['imported'] is True
    assert play['listened_seconds'] == 0
    assert play['start_position'] is None

    run_alembic(url, tmp_path, 'downgrade', 'add_stream_media_type')
    with engine.connect() as conn:
        restored = conn.execute(
            text('SELECT media_details_id, access_count FROM playback_state ORDER BY 1')
        ).all()
    assert [tuple(r) for r in restored] == [(1, 7), (2, 0), (3, 1)]

    run_alembic(url, tmp_path, 'downgrade', 'drop_anonymous_web_client')
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT to_regclass('play_sessions')")).scalar()
    engine.dispose()
    assert exists is None
