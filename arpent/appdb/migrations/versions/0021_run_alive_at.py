"""agent runs: when the process answering one last gave a sign of life

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-23 12:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('agent_runs') as batch_op:
        batch_op.add_column(sa.Column('alive_at', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('agent_runs') as batch_op:
        batch_op.drop_column('alive_at')
