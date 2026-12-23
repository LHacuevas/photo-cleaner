"""video reductions: smaller versions of catalogued videos, and the user's choice

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'video_reductions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('original_sha256', sa.String(), nullable=False),
        sa.Column('reduced_sha256', sa.String(), nullable=True),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('volume', sa.String(), nullable=True),
        sa.Column('rel_path', sa.String(), nullable=True),
        sa.Column('original_size', sa.BigInteger(), nullable=True),
        sa.Column('reduced_size', sa.BigInteger(), nullable=True),
        sa.Column('duration', sa.Float(), nullable=True),
        sa.Column('width', sa.Integer(), nullable=True),
        sa.Column('height', sa.Integer(), nullable=True),
        sa.Column('codec', sa.String(), nullable=True),
        sa.Column('encoder', sa.String(), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('original_sha256'),
    )
    with op.batch_alter_table('video_reductions') as batch_op:
        batch_op.create_index('ix_video_reductions_reduced_sha256', ['reduced_sha256'])
        batch_op.create_index('ix_video_reductions_status', ['status'])


def downgrade():
    op.drop_table('video_reductions')
