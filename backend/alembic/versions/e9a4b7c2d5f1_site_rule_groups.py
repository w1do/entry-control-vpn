"""site rules can be scoped to a settings group

Revision ID: e9a4b7c2d5f1
Revises: d8f3a2b6c1e4
Create Date: 2026-11-26 00:10:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'e9a4b7c2d5f1'
down_revision: str | None = 'd8f3a2b6c1e4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('site_rules', schema=None) as batch_op:
        batch_op.add_column(sa.Column('group_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            op.f('fk_site_rules_group_id_settings_groups'),
            'settings_groups', ['group_id'], ['id'], ondelete='CASCADE',
        )
        batch_op.create_index(op.f('ix_site_rules_group_id'), ['group_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('site_rules', schema=None) as batch_op:
        batch_op.drop_index(op.f('ix_site_rules_group_id'))
        batch_op.drop_constraint(
            op.f('fk_site_rules_group_id_settings_groups'), type_='foreignkey'
        )
        batch_op.drop_column('group_id')
