"""remotely-managed cloudflare tunnels and extra connectors

Revision ID: c5e9a2b7d4f1
Revises: f4b8c1d6e2a9
Create Date: 2026-12-08 03:10:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'c5e9a2b7d4f1'
down_revision: str | Sequence[str] | None = 'f4b8c1d6e2a9'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('cloudflare_servers', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'config_src', sa.String(length=16), nullable=False, server_default='local'
            )
        )
        batch_op.add_column(sa.Column('connector_token_enc', sa.Text(), nullable=True))
        batch_op.alter_column('server_id', existing_type=sa.Integer(), nullable=True)
    with op.batch_alter_table('cloudflare_tunnels', schema=None) as batch_op:
        batch_op.add_column(sa.Column('origin_url', sa.String(length=512), nullable=True))
        batch_op.add_column(sa.Column('connections', sa.Integer(), nullable=True))
        batch_op.alter_column('server_id', existing_type=sa.Integer(), nullable=True)
    op.create_table(
        'cloudflare_connectors',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('cf_server_id', sa.Integer(), nullable=False),
        sa.Column('server_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['cf_server_id'], ['cloudflare_servers.id'],
            name=op.f('fk_cloudflare_connectors_cf_server_id_cloudflare_servers'),
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['server_id'], ['servers.id'],
            name=op.f('fk_cloudflare_connectors_server_id_servers'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cloudflare_connectors')),
        sa.UniqueConstraint(
            'cf_server_id', 'server_id', name='uq_cloudflare_connectors_cf_server_id_server_id'
        ),
    )
    op.create_index(
        'ix_cloudflare_connectors_cf_server_id',
        'cloudflare_connectors',
        ['cf_server_id'],
        unique=False,
    )
    op.create_index(
        'ix_cloudflare_connectors_server_id',
        'cloudflare_connectors',
        ['server_id'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index('ix_cloudflare_connectors_server_id', table_name='cloudflare_connectors')
    op.drop_index('ix_cloudflare_connectors_cf_server_id', table_name='cloudflare_connectors')
    op.drop_table('cloudflare_connectors')
    with op.batch_alter_table('cloudflare_tunnels', schema=None) as batch_op:
        batch_op.alter_column('server_id', existing_type=sa.Integer(), nullable=False)
        batch_op.drop_column('connections')
        batch_op.drop_column('origin_url')
    with op.batch_alter_table('cloudflare_servers', schema=None) as batch_op:
        batch_op.alter_column('server_id', existing_type=sa.Integer(), nullable=False)
        batch_op.drop_column('connector_token_enc')
        batch_op.drop_column('config_src')
