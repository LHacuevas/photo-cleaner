"""whether a project was scanned with its subfolders, to scan it again the same way

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-25
"""
from alembic import op
import sqlalchemy as sa


revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade():
    # Plain ADD COLUMN: the table is not rebuilt. NULL (scanned before): told by its photos
    op.add_column('folders', sa.Column('recursive', sa.Boolean(), nullable=True))


def downgrade():
    with op.batch_alter_table('folders') as batch_op:
        batch_op.drop_column('recursive')
