"""discarded contents, and photo reductions kept with the video ones

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('assets') as batch_op:
        batch_op.add_column(sa.Column('discarded', sa.Boolean(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('discarded_at', sa.DateTime(), nullable=True))
        batch_op.create_index('ix_assets_discarded', ['discarded'])
    with op.batch_alter_table('video_reductions') as batch_op:
        batch_op.add_column(sa.Column('kind', sa.String(), nullable=False, server_default='video'))


def downgrade():
    with op.batch_alter_table('video_reductions') as batch_op:
        batch_op.drop_column('kind')
    with op.batch_alter_table('assets') as batch_op:
        batch_op.drop_index('ix_assets_discarded')
        batch_op.drop_column('discarded_at')
        batch_op.drop_column('discarded')
