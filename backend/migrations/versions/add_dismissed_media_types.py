"""Remember which media types an owner removed from an item

An item now changes type in place, and a downgrade records the types it dropped so a
subscription can't bring them back. Existing rows have dropped nothing; the server default
backfills them and is then removed, since the app always writes the column itself.

Revision ID: add_dismissed_media_types
Revises: drop_playback_access_count
Create Date: 2026-12-01

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'add_dismissed_media_types'
down_revision: str | None = 'drop_playback_access_count'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'media_details',
        sa.Column(
            'dismissed_media_types',
            postgresql.ARRAY(sa.String()),
            nullable=False,
            server_default='{}',
        ),
    )
    op.alter_column('media_details', 'dismissed_media_types', server_default=None)


def downgrade() -> None:
    op.drop_column('media_details', 'dismissed_media_types')
