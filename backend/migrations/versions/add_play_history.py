"""Add per-user play history, and the switch that pauses it

`play_sessions` logs one row per play. It is seeded with one `imported` row per
`playback_state` row that has a `last_accessed`, so items already played show up in
history (and in "Watched date" folders) from day one. Those rows carry no listening time,
since `playback_state` never recorded any. Each carries the item's `access_count` (bumped once
per play session) as its `plays`, so per-item totals include plays from before history; the
row still has only one date, so per-day figures count it once.

Revision ID: add_play_history
Revises: drop_anonymous_web_client
Create Date: 2026-11-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'add_play_history'
down_revision: str | None = 'drop_anonymous_web_client'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

media_type = postgresql.ENUM('AUDIO', 'VIDEO', 'TRANSCRIPT', name='mediatype', create_type=False)


def upgrade() -> None:
    op.add_column(
        'users',
        sa.Column('keep_play_history', sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.alter_column('users', 'keep_play_history', server_default=None)
    op.add_column('users', sa.Column('play_history_cleared_at', sa.DateTime(), nullable=True))

    op.create_table(
        'play_sessions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('session_uuid', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('media_details_id', sa.Integer(), nullable=True),
        sa.Column('playlist_id', sa.Integer(), nullable=True),
        sa.Column('title', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('channel', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('media_type', media_type, nullable=False),
        sa.Column('duration', sa.Float(), nullable=True),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('ended_at', sa.DateTime(), nullable=False),
        sa.Column('listened_seconds', sa.Float(), nullable=False),
        sa.Column('media_seconds', sa.Float(), nullable=False),
        sa.Column('start_position', sa.Float(), nullable=True),
        sa.Column('end_position', sa.Float(), nullable=True),
        sa.Column('max_position', sa.Float(), nullable=True),
        sa.Column('completed', sa.Boolean(), nullable=False),
        sa.Column('source', sqlmodel.sql.sqltypes.AutoString(length=20), nullable=False),
        sa.Column('device', sqlmodel.sql.sqltypes.AutoString(length=10), nullable=True),
        sa.Column('offline', sa.Boolean(), nullable=False),
        sa.Column('imported', sa.Boolean(), nullable=False),
        sa.Column('plays', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['media_details_id'], ['media_details.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['playlist_id'], ['playlists.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('session_uuid', name='uq_play_sessions_session_uuid'),
    )
    op.create_index(
        'ix_play_sessions_user_started', 'play_sessions', ['user_id', 'started_at'], unique=False
    )
    op.create_index(
        'ix_play_sessions_user_media',
        'play_sessions',
        ['user_id', 'media_details_id'],
        unique=False,
    )
    op.create_index(
        'ix_play_sessions_media_details_id', 'play_sessions', ['media_details_id'], unique=False
    )

    op.execute(
        """
        INSERT INTO play_sessions (
            session_uuid, user_id, media_details_id, title, channel, media_type, duration,
            started_at, ended_at, listened_seconds, media_seconds, completed,
            source, offline, imported, plays
        )
        SELECT gen_random_uuid(), ps.user_id, ps.media_details_id, md.title, md.channel,
               md.media_type, md.duration, ps.last_accessed, ps.last_accessed, 0, 0, false,
               'imported', false, true, GREATEST(ps.access_count, 1)
        FROM playback_state ps
        JOIN media_details md ON md.id = ps.media_details_id
        WHERE ps.last_accessed IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index('ix_play_sessions_media_details_id', table_name='play_sessions')
    op.drop_index('ix_play_sessions_user_media', table_name='play_sessions')
    op.drop_index('ix_play_sessions_user_started', table_name='play_sessions')
    op.drop_table('play_sessions')
    op.drop_column('users', 'play_history_cleared_at')
    op.drop_column('users', 'keep_play_history')
