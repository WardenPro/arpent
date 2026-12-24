"""users: the subscription, a quota of questions, the free offer price's ad

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-24 11:30:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users') as batch_op:
        batch_op.add_column(sa.Column('subscribed', sa.Boolean(), server_default=sa.false(),
                                      nullable=False))
        batch_op.add_column(sa.Column('quota_questions', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('offer_listing_id', sa.String(length=64), nullable=True))
    # The accounts invited before there was an offer keep everything they had.
    users = sa.table('users', sa.column('subscribed', sa.Boolean()))
    op.execute(users.update().values(subscribed=True))


def downgrade() -> None:
    with op.batch_alter_table('users') as batch_op:
        batch_op.drop_column('offer_listing_id')
        batch_op.drop_column('quota_questions')
        batch_op.drop_column('subscribed')
