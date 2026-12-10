"""usage: cache tokens, and the agent that made each model call

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-09 18:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('usage') as batch_op:
        batch_op.add_column(sa.Column('cache_read_tokens', sa.Integer(), server_default='0',
                                      nullable=False))
        batch_op.add_column(sa.Column('cache_write_tokens', sa.Integer(), server_default='0',
                                      nullable=False))
        batch_op.add_column(sa.Column('agent_id', sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('usage') as batch_op:
        batch_op.drop_column('agent_id')
        batch_op.drop_column('cache_write_tokens')
        batch_op.drop_column('cache_read_tokens')
