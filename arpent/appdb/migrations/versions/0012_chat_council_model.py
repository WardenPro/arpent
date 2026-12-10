"""chats: the model the general agent's specialists run on

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-09 20:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('chats') as batch_op:
        batch_op.add_column(sa.Column('council_model', sa.String(length=120), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('chats') as batch_op:
        batch_op.drop_column('council_model')
