"""Drop `playback_state.access_count`: play history is the only play counter

`add_play_history` carried each item's `access_count` into its imported row's `plays`, and
every play since is a `play_sessions` row, so the column only duplicates history. The
downgrade rebuilds it from that history.

Revision ID: drop_playback_access_count
Revises: add_stream_media_type
Create Date: 2026-11-30

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'drop_playback_access_count'
down_revision: str | None = 'add_stream_media_type'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column('playback_state', 'access_count')


def downgrade() -> None:
    op.add_column(
        'playback_state',
        sa.Column('access_count', sa.Integer(), nullable=False, server_default='0'),
    )
    op.alter_column('playback_state', 'access_count', server_default=None)
    op.execute(
        """
        UPDATE playback_state ps
        SET access_count = totals.plays
        FROM (
            SELECT user_id, media_details_id, SUM(plays) AS plays
            FROM play_sessions
            WHERE media_details_id IS NOT NULL
            GROUP BY user_id, media_details_id
        ) totals
        WHERE totals.user_id = ps.user_id AND totals.media_details_id = ps.media_details_id
        """
    )
