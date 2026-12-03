"""entry transport preference and per-port probe results

Revision ID: b1f7c3d9e2a4
Revises: e9a4b7c2d5f1
Create Date: 2026-11-27 17:20:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'b1f7c3d9e2a4'
down_revision: str | None = 'e9a4b7c2d5f1'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('servers', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'preferred_variant',
                sa.String(length=32),
                nullable=False,
                server_default='tcp-vision',
            )
        )
        batch_op.add_column(sa.Column('entry_health_json', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('servers', schema=None) as batch_op:
        batch_op.drop_column('entry_health_json')
        batch_op.drop_column('preferred_variant')
