"""agent runs: one answer being written per conversation, enforced by the database

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-28 18:00:00
"""
from __future__ import annotations

import time

import sqlalchemy as sa
from alembic import op

revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None

PENDING = ('queued', 'running')
ONLY_PENDING = "status IN ('queued', 'running')"
DOUBLED = "une autre réponse était déjà en cours dans cette conversation"


def upgrade() -> None:
    # Two requests arriving together could both begin an answer in one conversation.
    # Of such runs still pending, the latest stays (the one the page shows as being
    # written, `turns.pending`); the others are ended, or the index could not be made.
    runs = sa.table('agent_runs', sa.column('id', sa.String()), sa.column('chat_id', sa.String()),
                    sa.column('status', sa.String()), sa.column('error', sa.String()),
                    sa.column('created_at', sa.Integer()), sa.column('finished_at', sa.Integer()))
    later = runs.alias('later')
    op.execute(runs.update().where(
        runs.c.status.in_(PENDING),
        sa.exists().where(
            later.c.chat_id == runs.c.chat_id,  # never true of a run without a conversation
            later.c.status.in_(PENDING),
            sa.or_(later.c.created_at > runs.c.created_at,
                   sa.and_(later.c.created_at == runs.c.created_at, later.c.id > runs.c.id))))
        .values(status='error', error=DOUBLED, finished_at=int(time.time())))
    op.create_index('uq_agent_runs_chat_pending', 'agent_runs', ['chat_id'], unique=True,
                    sqlite_where=sa.text(ONLY_PENDING), postgresql_where=sa.text(ONLY_PENDING))


def downgrade() -> None:
    op.drop_index('uq_agent_runs_chat_pending', table_name='agent_runs')
