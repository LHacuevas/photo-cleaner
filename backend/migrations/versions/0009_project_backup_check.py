"""last comparison of each project with the backup disks, shown on its card

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25
"""
from alembic import op
import sqlalchemy as sa


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade():
    # Plain ADD COLUMN: the table is not rebuilt
    op.add_column('folders', sa.Column('backup_check', sa.Text(), nullable=True))
    op.add_column('folders', sa.Column('backup_checked_at', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('folders') as batch_op:
        batch_op.drop_column('backup_checked_at')
        batch_op.drop_column('backup_check')
