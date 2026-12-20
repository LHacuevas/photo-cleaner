"""archive catalog: volumes, assets, copies

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20
"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'volumes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('serial', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('label', sa.String(), nullable=True),
        sa.Column('role', sa.String(), nullable=False),
        sa.Column('total_bytes', sa.BigInteger(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('last_seen', sa.DateTime(), nullable=True),
        sa.Column('last_scanned', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('serial'),
        sa.UniqueConstraint('name'),
    )
    op.create_table(
        'assets',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uuid', sa.String(), nullable=False),
        sa.Column('sha256', sa.String(), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=True),
        sa.Column('kind', sa.String(), nullable=False),
        sa.Column('format', sa.String(), nullable=True),
        sa.Column('width', sa.Integer(), nullable=True),
        sa.Column('height', sa.Integer(), nullable=True),
        sa.Column('date_taken', sa.DateTime(), nullable=True),
        sa.Column('date_offset', sa.String(), nullable=True),
        sa.Column('camera_make', sa.String(), nullable=True),
        sa.Column('camera_model', sa.String(), nullable=True),
        sa.Column('lens_model', sa.String(), nullable=True),
        sa.Column('gps_latitude', sa.Float(), nullable=True),
        sa.Column('gps_longitude', sa.Float(), nullable=True),
        sa.Column('gps_altitude', sa.Float(), nullable=True),
        sa.Column('phash', sa.String(), nullable=True),
        sa.Column('dhash', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('uuid'),
        sa.UniqueConstraint('sha256'),
    )
    with op.batch_alter_table('assets') as batch_op:
        batch_op.create_index('ix_assets_kind', ['kind'])
        batch_op.create_index('ix_assets_date_taken', ['date_taken'])
        batch_op.create_index('ix_assets_phash', ['phash'])

    op.create_table(
        'copies',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('volume_id', sa.Integer(), nullable=False),
        sa.Column('asset_id', sa.Integer(), nullable=True),
        sa.Column('rel_path', sa.String(), nullable=False),
        sa.Column('variant', sa.String(), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=True),
        sa.Column('mtime_ns', sa.BigInteger(), nullable=True),
        sa.Column('sha256', sa.String(), nullable=True),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('error', sa.String(), nullable=True),
        sa.Column('first_seen', sa.DateTime(), nullable=True),
        sa.Column('last_seen', sa.DateTime(), nullable=True),
        sa.Column('verified_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['volume_id'], ['volumes.id']),
        sa.ForeignKeyConstraint(['asset_id'], ['assets.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('volume_id', 'rel_path'),
    )
    with op.batch_alter_table('copies') as batch_op:
        batch_op.create_index('ix_copies_asset_id', ['asset_id'])
        batch_op.create_index('ix_copies_sha256', ['sha256'])
        batch_op.create_index('ix_copies_status', ['status'])


def downgrade():
    op.drop_table('copies')
    op.drop_table('assets')
    op.drop_table('volumes')
