"""settings groups

Revision ID: c7e2a1f4b9d0
Revises: b5369679d39a
Create Date: 2026-11-25 21:00:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'c7e2a1f4b9d0'
down_revision: str | None = 'b5369679d39a'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'settings_groups',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('color', sa.String(length=16), nullable=False),
        sa.Column('tags_json', sa.JSON(), nullable=False),
        sa.Column('entry_server_id', sa.Integer(), nullable=True),
        sa.Column('exit_ids_json', sa.JSON(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['entry_server_id'], ['servers.id'],
            name=op.f('fk_settings_groups_entry_server_id_servers'), ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_settings_groups')),
    )
    op.create_index(op.f('ix_settings_groups_name'), 'settings_groups', ['name'], unique=True)
    op.create_index(
        'ix_settings_groups_entry_server_id', 'settings_groups', ['entry_server_id'], unique=False
    )
    with op.batch_alter_table('clients', schema=None) as batch_op:
        batch_op.add_column(sa.Column('group_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            op.f('fk_clients_group_id_settings_groups'),
            'settings_groups', ['group_id'], ['id'], ondelete='SET NULL',
        )
        batch_op.create_index(op.f('ix_clients_group_id'), ['group_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('clients', schema=None) as batch_op:
        batch_op.drop_index(op.f('ix_clients_group_id'))
        batch_op.drop_constraint(
            op.f('fk_clients_group_id_settings_groups'), type_='foreignkey'
        )
        batch_op.drop_column('group_id')
    op.drop_index('ix_settings_groups_entry_server_id', table_name='settings_groups')
    op.drop_index(op.f('ix_settings_groups_name'), table_name='settings_groups')
    op.drop_table('settings_groups')
