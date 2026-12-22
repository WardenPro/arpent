"""favourites: the purchase project's stage, note, visit and offer

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-22 09:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('favorites') as batch_op:
        # The favourites kept so far start at the first stage, « À étudier ».
        batch_op.add_column(sa.Column('stage', sa.String(length=16), server_default='to_review',
                                      nullable=False))
        batch_op.add_column(sa.Column('note', sa.Text(), server_default='', nullable=False))
        batch_op.add_column(sa.Column('visit_at', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('offer_amount', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('favorites') as batch_op:
        batch_op.drop_column('offer_amount')
        batch_op.drop_column('visit_at')
        batch_op.drop_column('note')
        batch_op.drop_column('stage')
