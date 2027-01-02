"""Add the UPLOAD token scope

Revision ID: add_upload_token_scope
Revises: add_playlist_media_source_index
Create Date: 2027-01-02

Alone in its revision: Postgres rejects any statement naming an enum value added in the
same transaction, and env.py runs each revision in its own (transaction_per_migration).

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'add_upload_token_scope'
down_revision: str | None = 'add_playlist_media_source_index'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE tokenscope ADD VALUE IF NOT EXISTS 'UPLOAD'")


def downgrade() -> None:
    # Postgres cannot drop a value from an enum type. The value is inert once no row uses it.
    pass
