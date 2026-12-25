"""projects taken off the list of the home page, without losing their favorites and discards

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-25
"""
from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade():
    # Plain ADD COLUMN: the table is not rebuilt
    op.add_column('folders', sa.Column('hidden', sa.Boolean(), nullable=False, server_default='0'))


def downgrade():
    with op.batch_alter_table('folders') as batch_op:
        batch_op.drop_column('hidden')
