"""agent schedules: a question an agent answers at a fixed rhythm

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-09 18:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'agent_schedules',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('user_id', sa.String(length=32), nullable=False),
        sa.Column('agent_id', sa.String(length=32), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('model', sa.String(length=120), nullable=True),
        sa.Column('days', sa.String(length=13), nullable=False),
        sa.Column('at_time', sa.String(length=5), nullable=False),
        sa.Column('tz', sa.String(length=64), nullable=False),
        sa.Column('active', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column('next_run_at', sa.Integer(), nullable=True),
        sa.Column('last_fired_at', sa.Integer(), nullable=True),
        sa.Column('last_run_id', sa.String(length=32), nullable=True),
        sa.Column('skipped', sa.String(length=120), nullable=True),
        sa.Column('created_at', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], name='fk_agent_schedules_agent',
                                ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_agent_schedules_due', 'agent_schedules', ['active', 'next_run_at'])
    op.create_index('ix_agent_schedules_user', 'agent_schedules', ['user_id'])
    with op.batch_alter_table('agent_runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('schedule_id', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('scheduled_for', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_agent_runs_schedule', 'agent_schedules', ['schedule_id'],
                                    ['id'], ondelete='SET NULL')
    op.create_index('uq_agent_runs_occurrence', 'agent_runs', ['schedule_id', 'scheduled_for'],
                    unique=True)


def downgrade() -> None:
    op.drop_index('uq_agent_runs_occurrence', table_name='agent_runs')
    with op.batch_alter_table('agent_runs', schema=None) as batch_op:
        batch_op.drop_constraint('fk_agent_runs_schedule', type_='foreignkey')
        batch_op.drop_column('scheduled_for')
        batch_op.drop_column('schedule_id')
    op.drop_index('ix_agent_schedules_user', table_name='agent_schedules')
    op.drop_index('ix_agent_schedules_due', table_name='agent_schedules')
    op.drop_table('agent_schedules')
