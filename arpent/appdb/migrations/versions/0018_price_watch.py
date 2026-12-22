"""the favourites' price drops by e-mail; the re-reading of prices by the worker

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-22 12:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users') as batch_op:
        batch_op.add_column(sa.Column('favorites_email', sa.Boolean(),
                                      server_default=sa.false(), nullable=False))
    op.create_table(
        'price_readings',
        sa.Column('target', sa.String(64), primary_key=True),
        sa.Column('user_id', sa.String(32),
                  sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('tried_at', sa.Integer(), nullable=False),
        sa.Column('misses', sa.Integer(), nullable=False),
        sa.Column('alone_until', sa.Integer(), nullable=True),
    )
    op.create_index('ix_price_readings_user_id', 'price_readings', ['user_id'])
    op.create_table(
        'price_watch_days',
        sa.Column('day', sa.String(10), primary_key=True),
        sa.Column('usd', sa.Float(), nullable=False),
        sa.Column('favorites', sa.Integer(), nullable=False),
        sa.Column('areas', sa.Integer(), nullable=False),
        sa.Column('last_pass_at', sa.Integer(), nullable=False),
        sa.Column('ceiling_usd', sa.Float(), nullable=False),
        sa.Column('stopped', sa.String(20), nullable=True),
        sa.Column('paused_until', sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('price_watch_days')
    op.drop_index('ix_price_readings_user_id', table_name='price_readings')
    op.drop_table('price_readings')
    with op.batch_alter_table('users') as batch_op:
        batch_op.drop_column('favorites_email')
