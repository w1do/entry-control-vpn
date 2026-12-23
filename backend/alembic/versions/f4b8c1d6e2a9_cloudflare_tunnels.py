"""cloudflare tunnels and panel token

Revision ID: f4b8c1d6e2a9
Revises: b1f7c3d9e2a4
Create Date: 2026-12-07 18:30:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'f4b8c1d6e2a9'
down_revision: str | None = 'b1f7c3d9e2a4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'cloudflare_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('api_token_enc', sa.Text(), nullable=True),
        sa.Column('api_token_last4', sa.String(length=4), nullable=True),
        sa.Column('zone_id', sa.String(length=64), nullable=True),
        sa.Column('zone_name', sa.String(length=255), nullable=True),
        sa.Column('account_id', sa.String(length=64), nullable=True),
        sa.Column('token_valid', sa.Boolean(), nullable=True),
        sa.Column('last_checked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cloudflare_settings')),
    )
    op.create_table(
        'cloudflare_servers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('server_id', sa.Integer(), nullable=False),
        sa.Column('cf_tunnel_id', sa.String(length=64), nullable=True),
        sa.Column('tunnel_name', sa.String(length=128), nullable=False),
        sa.Column('account_id', sa.String(length=64), nullable=True),
        sa.Column('token_enc', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['server_id'], ['servers.id'],
            name=op.f('fk_cloudflare_servers_server_id_servers'), ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cloudflare_servers')),
        sa.UniqueConstraint('cf_tunnel_id', name=op.f('uq_cloudflare_servers_cf_tunnel_id')),
    )
    op.create_index(
        'ix_cloudflare_servers_server_id', 'cloudflare_servers', ['server_id'], unique=True
    )
    op.create_table(
        'cloudflare_tunnels',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('server_id', sa.Integer(), nullable=False),
        sa.Column('cloudflare_server_id', sa.Integer(), nullable=True),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('slug', sa.String(length=64), nullable=False),
        sa.Column('hostname', sa.String(length=255), nullable=False),
        sa.Column('port', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('zone_id', sa.String(length=64), nullable=True),
        sa.Column('cf_dns_record_id', sa.String(length=64), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['server_id'], ['servers.id'],
            name=op.f('fk_cloudflare_tunnels_server_id_servers'), ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['cloudflare_server_id'], ['cloudflare_servers.id'],
            name=op.f('fk_cloudflare_tunnels_cloudflare_server_id_cloudflare_servers'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cloudflare_tunnels')),
        sa.UniqueConstraint('hostname', name=op.f('uq_cloudflare_tunnels_hostname')),
        sa.UniqueConstraint(
            'server_id', 'slug', name='uq_cloudflare_tunnels_server_id_slug'
        ),
    )
    op.create_index('ix_cloudflare_tunnels_status', 'cloudflare_tunnels', ['status'], unique=False)
    op.create_index(
        'ix_cloudflare_tunnels_server_id', 'cloudflare_tunnels', ['server_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index('ix_cloudflare_tunnels_server_id', table_name='cloudflare_tunnels')
    op.drop_index('ix_cloudflare_tunnels_status', table_name='cloudflare_tunnels')
    op.drop_table('cloudflare_tunnels')
    op.drop_index('ix_cloudflare_servers_server_id', table_name='cloudflare_servers')
    op.drop_table('cloudflare_servers')
    op.drop_table('cloudflare_settings')
