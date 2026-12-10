"""documents memory: knowledge base

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-09 09:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Documents already sent stay out of memory: nobody chose to put them there.
    with op.batch_alter_table('documents', schema=None) as batch_op:
        batch_op.add_column(sa.Column('memory', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('category', sa.String(length=20), server_default='autre', nullable=False))
        batch_op.add_column(sa.Column('note', sa.String(length=200), server_default='', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('documents', schema=None) as batch_op:
        batch_op.drop_column('note')
        batch_op.drop_column('category')
        batch_op.drop_column('memory')
