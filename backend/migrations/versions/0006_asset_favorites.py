"""asset favorites: favorite mark and favorites review on the content (valid on every disk)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('assets') as batch_op:
        batch_op.add_column(sa.Column('favorite', sa.Boolean(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('favorite_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('favorites_reviewed_at', sa.DateTime(), nullable=True))
        batch_op.create_index('ix_assets_favorite', ['favorite'])


def downgrade():
    with op.batch_alter_table('assets') as batch_op:
        batch_op.drop_index('ix_assets_favorite')
        batch_op.drop_column('favorites_reviewed_at')
        batch_op.drop_column('favorite_at')
        batch_op.drop_column('favorite')
