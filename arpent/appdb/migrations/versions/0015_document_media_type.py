"""documents: their media type, for the images pasted in a chat

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-18 12:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('documents') as batch_op:
        batch_op.add_column(sa.Column('media_type', sa.String(length=40),
                                      server_default='application/pdf', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('documents') as batch_op:
        batch_op.drop_column('media_type')
