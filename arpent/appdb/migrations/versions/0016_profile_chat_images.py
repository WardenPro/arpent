"""the person's profile; the images pasted in a chat leave the Documents page

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-20 12:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users') as batch_op:
        batch_op.add_column(sa.Column('profile', sa.Text(), server_default='', nullable=False))
        batch_op.add_column(sa.Column('profile_updated_at', sa.Integer(), nullable=True))
    with op.batch_alter_table('documents') as batch_op:
        batch_op.add_column(sa.Column('chat_only', sa.Boolean(), server_default=sa.false(),
                                      nullable=False))
    # The Documents page only ever sent PDFs: every image there was pasted in a chat.
    op.execute("UPDATE documents SET chat_only = TRUE WHERE media_type LIKE 'image/%'")


def downgrade() -> None:
    with op.batch_alter_table('documents') as batch_op:
        batch_op.drop_column('chat_only')
    with op.batch_alter_table('users') as batch_op:
        batch_op.drop_column('profile_updated_at')
        batch_op.drop_column('profile')
