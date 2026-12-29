from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'e3a7c9f1b2d4'
down_revision: str | Sequence[str] | None = 'c5e9a2b7d4f1'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'mcp_keys',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('key_hash', sa.String(length=64), nullable=False),
        sa.Column('scopes', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_mcp_keys')),
    )
    op.create_index(op.f('ix_mcp_keys_key_hash'), 'mcp_keys', ['key_hash'], unique=True)
    op.create_table(
        'mcp_idempotency',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('key', sa.String(length=128), nullable=False),
        sa.Column('key_id', sa.Integer(), nullable=False),
        sa.Column('tool', sa.String(length=64), nullable=False),
        sa.Column('args_hash', sa.String(length=64), nullable=False),
        sa.Column('result_json', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['key_id'],
            ['mcp_keys.id'],
            name=op.f('fk_mcp_idempotency_key_id_mcp_keys'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_mcp_idempotency')),
        sa.UniqueConstraint(
            'key_id',
            'key',
            'tool',
            name='uq_mcp_idempotency_key_id_key_tool',
        ),
    )


def downgrade() -> None:
    op.drop_table('mcp_idempotency')
    op.drop_index(op.f('ix_mcp_keys_key_hash'), table_name='mcp_keys')
    op.drop_table('mcp_keys')
