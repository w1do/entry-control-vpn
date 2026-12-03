"""settings groups: server membership

Revision ID: d8f3a2b6c1e4
Revises: c7e2a1f4b9d0
Create Date: 2026-11-25 23:50:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'd8f3a2b6c1e4'
down_revision: str | None = 'c7e2a1f4b9d0'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('settings_groups', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('server_ids_json', sa.JSON(), nullable=False, server_default=sa.text("'[]'"))
        )


def downgrade() -> None:
    with op.batch_alter_table('settings_groups', schema=None) as batch_op:
        batch_op.drop_column('server_ids_json')
