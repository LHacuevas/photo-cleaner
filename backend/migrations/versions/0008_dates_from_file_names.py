"""date taken from the file name for photos and videos without one (WhatsApp removes the EXIF date)

Data only: fills date_taken where it is empty and the file name has a date
(see utils/filename_dates.py). New scans do the same as they go.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-25
"""
import os

from alembic import op
import sqlalchemy as sa

from utils.filename_dates import date_from_filename


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


# Stored as the app stores dates (SQLAlchemy's DateTime format), so they sort and filter alike
_UPDATE = "UPDATE {} SET date_taken = :date WHERE id = :id"


def _update(bind, table, rows):
    if rows:
        statement = sa.text(_UPDATE.format(table)).bindparams(sa.bindparam('date', type_=sa.DateTime()))
        bind.execute(statement, rows)


def _modified(path):
    try:
        return os.stat(path).st_mtime
    except (OSError, ValueError):
        return None  # a disk that is not connected: a WhatsApp name then gives the day only


def upgrade():
    bind = op.get_bind()

    photo_dates = []
    for photo_id, filename, filepath in bind.execute(sa.text(
            "SELECT id, filename, filepath FROM photos WHERE date_taken IS NULL")):
        name = (filename or '').replace('\\', '/').rsplit('/', 1)[-1]
        date = date_from_filename(name, _modified(filepath) if filepath else None)
        if date:
            photo_dates.append({'id': photo_id, 'date': date})
    _update(bind, 'photos', photo_dates)

    # An archive file takes the date of the first of its copies whose name has one (originals first)
    asset_dates = {}
    for asset_id, rel_path, mtime_ns in bind.execute(sa.text(
            "SELECT copies.asset_id, copies.rel_path, copies.mtime_ns FROM copies "
            "JOIN assets ON assets.id = copies.asset_id "
            "WHERE assets.date_taken IS NULL AND assets.kind IN ('photo', 'video') "
            "ORDER BY copies.asset_id, copies.variant != 'original', copies.id")):
        if asset_id in asset_dates:
            continue
        date = date_from_filename(rel_path.rsplit('/', 1)[-1], mtime_ns / 1e9 if mtime_ns else None)
        if date:
            asset_dates[asset_id] = date
    _update(bind, 'assets', [{'id': asset_id, 'date': date} for asset_id, date in asset_dates.items()])


def downgrade():
    pass  # dates read from names cannot be told apart from EXIF ones: they are kept
