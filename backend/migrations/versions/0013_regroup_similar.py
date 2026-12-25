"""pending groups of similar photos are computed again

Data only: unreviewed groups are derived from the hashes, and the ones there were made with a
stricter threshold (5 bits instead of 8). The review page groups again when none are pending.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-25
"""
from alembic import op


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "DELETE FROM photo_similar_groups WHERE group_id IN "
        "(SELECT id FROM similar_groups WHERE is_reviewed = 0)"
    )
    op.execute("DELETE FROM similar_groups WHERE is_reviewed = 0")


def downgrade():
    pass  # nothing to restore: they are computed again
