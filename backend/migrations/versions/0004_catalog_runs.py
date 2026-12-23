"""catalog runs: history of catalog.py scans, comparisons and coverage reports

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-21
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'catalog_runs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('command', sa.String(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('outcome', sa.String(), nullable=False),
        sa.Column('volumes', sa.Text(), nullable=True),
        sa.Column('target', sa.String(), nullable=True),
        sa.Column('summary', sa.Text(), nullable=True),
        sa.Column('report', sa.String(), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('catalog_runs') as batch_op:
        batch_op.create_index('ix_catalog_runs_started_at', ['started_at'])


def downgrade():
    op.drop_table('catalog_runs')
