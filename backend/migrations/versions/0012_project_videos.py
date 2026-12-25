"""reduced videos of a project of the PC, besides those of the disks

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-25
"""
from alembic import op
import sqlalchemy as sa


revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade():
    # Plain ADD COLUMN: the table is not rebuilt. NULL: read from a disk of the archive
    op.add_column('video_reductions', sa.Column('folder_id', sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table('video_reductions') as batch_op:
        batch_op.drop_column('folder_id')
