"""photos taken out of a project because the backup disks already had them

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-26
"""
from alembic import op
import sqlalchemy as sa


revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade():
    # Plain ADD COLUMN: the table is not rebuilt
    op.add_column('photos', sa.Column('in_backup', sa.Boolean(), nullable=False, server_default='0'))


def downgrade():
    with op.batch_alter_table('photos') as batch_op:
        batch_op.drop_column('in_backup')
