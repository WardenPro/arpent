"""user quotas

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08 06:40:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable: an existing account keeps the site's default quota.
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('quota_usd', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('quota_tokens', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('quota_tokens')
        batch_op.drop_column('quota_usd')
