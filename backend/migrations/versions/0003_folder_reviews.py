"""folder reviews: folders of a catalogued disk checked by hand

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21
"""
from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'folder_reviews',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('volume_id', sa.Integer(), nullable=False),
        sa.Column('rel_path', sa.String(), nullable=False),
        sa.Column('files', sa.Integer(), nullable=False),
        sa.Column('bytes', sa.BigInteger(), nullable=False),
        sa.Column('reviewed_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['volume_id'], ['volumes.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('volume_id', 'rel_path'),
    )


def downgrade():
    op.drop_table('folder_reviews')
