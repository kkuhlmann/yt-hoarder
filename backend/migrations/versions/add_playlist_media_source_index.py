"""Remember each auto-added playlist track's index in its YouTube playlist

Videos of a downloaded playlist are added to the app playlist by parallel jobs that finish
in any order, so a track's place is taken from its YouTube index, not its arrival. Existing
rows have none and stay where they are.

Revision ID: add_playlist_media_source_index
Revises: add_dismissed_media_types
Create Date: 2026-12-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'add_playlist_media_source_index'
down_revision: str | None = 'add_dismissed_media_types'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('playlist_media', sa.Column('source_index', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('playlist_media', 'source_index')
