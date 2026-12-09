"""agent runs: questions answered in the background by the worker

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-09 15:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'agent_runs',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('user_id', sa.String(length=32), nullable=False),
        sa.Column('agent_id', sa.String(length=32), nullable=True),
        sa.Column('chat_id', sa.String(length=32), nullable=True),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('model', sa.String(length=120), nullable=True),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('error', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.Integer(), nullable=True),
        sa.Column('finished_at', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], name='fk_agent_runs_agent',
                                ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['chat_id'], ['chats.id'], name='fk_agent_runs_chat',
                                ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_agent_runs_status_created', 'agent_runs', ['status', 'created_at'])
    op.create_index('ix_agent_runs_user_created', 'agent_runs', ['user_id', 'created_at'])


def downgrade() -> None:
    op.drop_index('ix_agent_runs_user_created', table_name='agent_runs')
    op.drop_index('ix_agent_runs_status_created', table_name='agent_runs')
    op.drop_table('agent_runs')
