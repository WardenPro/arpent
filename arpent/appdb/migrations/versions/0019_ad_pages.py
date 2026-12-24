"""what members' questions spent reading the pages of ads stored in part

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-24 10:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'ad_page_days',
        sa.Column('day', sa.String(10), primary_key=True),
        sa.Column('user_id', sa.String(32),
                  sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('pages', sa.Integer(), nullable=False),
        sa.Column('usd', sa.Float(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('ad_page_days')
