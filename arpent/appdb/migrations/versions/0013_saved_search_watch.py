"""saved searches: the « veille IA » switch, its rhythm and its last live run

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-10 09:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('saved_searches') as batch_op:
        batch_op.add_column(sa.Column('watch', sa.Boolean(), server_default=sa.false(),
                                      nullable=False))
        batch_op.add_column(sa.Column('watch_every_h', sa.Integer(), server_default='24',
                                      nullable=False))
        batch_op.add_column(sa.Column('watched_at', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('saved_searches') as batch_op:
        batch_op.drop_column('watched_at')
        batch_op.drop_column('watch_every_h')
        batch_op.drop_column('watch')
