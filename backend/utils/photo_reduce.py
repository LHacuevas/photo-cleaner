"""
Minimizing a folder, and discarding photos: the user's decisions on the archive, applied later on every disk.

- `minimize_folder`: once a folder is reviewed, its photos that are not favorites (nor discarded) get a
  smaller JPEG version (at most MAX_SIDE px, quality QUALITY, with their EXIF, date and GPS), made on
  the PC from a connected disk. They are kept as photo rows of `video_reductions`, already accepted, so
  `video_reduce.apply_reductions` puts them in place of the originals on every disk, exactly as it does
  with videos (the originals go to `_originales_reemplazados/`), and Copy/Sync copy the reduced ones.
- `set_discarded`: a discarded content is moved to `_papelera/` on every disk when the changes are applied.

Until it is applied on a disk, either decision can be undone.
"""

import logging
import os
import shutil
import threading
from pathlib import Path, PurePosixPath
from typing import Optional

from PIL import Image
from sqlalchemy.orm import Session

from database import VideoReduction, utcnow
from utils.catalog import CatalogError, sha256_file, thumb_path
from utils.catalog_favorites import _assets, _media_rows
from utils.video_reduce import (ACCEPTED, FAILED, NOT_WORTH, NOT_WORTH_RATIO, REJECTED, WORK_DIR, _applied_somewhere,
                                _in_trash, _root, work_file)

logger = logging.getLogger(__name__)

MAX_SIDE = 3000          # chosen by the user: prints up to about 25 x 20 cm, the same on a screen
QUALITY = 85
MIN_SIZE = 300 * 1024    # smaller photos (WhatsApp, old cameras) are not worth it
REDUCIBLE_PHOTOS = {'.jpg', '.jpeg'}
MADE_WITH = f"pillow {MAX_SIDE}px q{QUALITY}"
PHOTO = 'photo'

_minimize_lock = threading.Lock()


def reduce_photo(source: Path, output: Path):
    """A smaller JPEG with the same EXIF (date, GPS, orientation) and colour profile"""
    with Image.open(source) as image:
        exif, icc = image.info.get('exif'), image.info.get('icc_profile')
        image.load()
        smaller = image.copy()
    if max(smaller.size) > MAX_SIDE:
        smaller.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    if smaller.mode not in ('RGB', 'L'):
        smaller = smaller.convert('RGB')
    options = {'quality': QUALITY, 'optimize': True}
    if exif:
        options['exif'] = exif
    if icc:
        options['icc_profile'] = icc
    smaller.save(output, 'JPEG', **options)


def _reduction(db: Session, sha256: str) -> Optional[VideoReduction]:
    return db.query(VideoReduction).filter(VideoReduction.original_sha256 == sha256).first()


def to_minimize(db: Session, name: str, path: str = '', recursive: bool = False) -> list:
    """(rel_path, size, asset) of the photos of the folder that minimizing would reduce, one per content"""
    found = {}
    for rel_path, size, sha256, asset in _media_rows(db, name, path, recursive):
        if (asset.kind != PHOTO or asset.favorite or asset.discarded or sha256 != asset.sha256
                or PurePosixPath(rel_path).suffix.lower() not in REDUCIBLE_PHOTOS or (size or 0) < MIN_SIZE
                or asset.id in found):
            continue
        row = _reduction(db, asset.sha256)
        if row is not None and row.status not in (REJECTED, FAILED):
            continue   # already reduced (or not worth it)
        found[asset.id] = (rel_path, size, asset)
    return list(found.values())


def minimize_folder(db: Session, name: str, path: str = '', recursive: bool = False, task=None) -> dict:
    """
    Make the smaller version of every photo of the folder that is not a favorite, ready to be put on
    the disks. The disk must be connected (the originals are read from it); nothing is written on it.
    """
    if not _minimize_lock.acquire(blocking=False):
        raise CatalogError("Ya se está minimizando una carpeta: espera a que termine")
    try:
        volume, root = _root(db, name)
        photos = to_minimize(db, name, path, recursive)
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        result = {'reduced': 0, 'not_worth': 0, 'failed': 0, 'saved_bytes': 0, 'cancelled': False}
        for done, (rel_path, size, asset) in enumerate(photos, start=1):
            if task is not None and task.is_cancelled:
                result['cancelled'] = True
                break
            row = _reduction(db, asset.sha256) or VideoReduction(original_sha256=asset.sha256)
            row.kind, row.volume, row.rel_path, row.original_size = PHOTO, volume.name, rel_path, size
            row.width, row.height, row.codec, row.encoder = asset.width, asset.height, 'jpeg', MADE_WITH
            row.error, row.reduced_sha256, row.reduced_size, row.created_at = None, None, None, utcnow()
            db.add(row)
            output = work_file(row)
            temp = output.with_name(f"{output.stem}.tmp{output.suffix}")
            try:
                reduce_photo(root / rel_path, temp)
                os.replace(temp, output)
                row.reduced_size = output.stat().st_size
                if row.reduced_size > NOT_WORTH_RATIO * size:
                    row.status = NOT_WORTH
                    output.unlink()
                    result['not_worth'] += 1
                else:
                    row.status, row.decided_at = ACCEPTED, utcnow()
                    row.reduced_sha256 = sha256_file(output)
                    if thumb_path(asset.sha256).exists():   # the same picture: the same thumbnail
                        thumb = thumb_path(row.reduced_sha256)
                        thumb.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(thumb_path(asset.sha256), thumb)
                    result['reduced'] += 1
                    result['saved_bytes'] += size - row.reduced_size
            except (OSError, ValueError, Image.DecompressionBombError) as e:
                row.status, row.error = FAILED, str(e)[:1000]
                result['failed'] += 1
                logger.warning("No se ha podido reducir %s: %s", rel_path, e)
            finally:
                temp.unlink(missing_ok=True)
            db.commit()
            if task is not None:
                task.set_progress(done, len(photos))
        return result
    finally:
        _minimize_lock.release()


def cancel_reductions(db: Session, shas: list) -> int:
    """Undo the minimizing of these photos where it is not yet on any disk. Returns how many."""
    cancelled = 0
    for sha in shas:
        row = _reduction(db, sha)
        if row is None or row.kind != PHOTO or row.status != ACCEPTED or _applied_somewhere(db, row):
            continue
        row.status, row.decided_at = REJECTED, utcnow()
        work_file(row).unlink(missing_ok=True)
        cancelled += 1
    db.commit()
    return cancelled


def unminimize_folder(db: Session, name: str, path: str = '', recursive: bool = False) -> int:
    """Undo the minimizing of a folder, for the photos whose reduced version is not yet on any disk"""
    return cancel_reductions(db, list({asset.sha256 for _, _, _, asset in _media_rows(db, name, path, recursive)}))


def set_discarded(db: Session, asset_ids: list, discarded: bool) -> int:
    """
    Discard contents (or take them back): on applying the changes they go to `_papelera/` on every
    disk. A discarded photo stops being a favorite, and its reduction not yet on a disk is undone.
    """
    assets = list(_assets(db, asset_ids))
    if not discarded:
        in_trash = [a for a in assets if a.discarded
                    and _in_trash(db, _reduction(db, a.sha256) or VideoReduction(original_sha256=a.sha256))]
        if in_trash:
            raise CatalogError("Ya está en la papelera de un disco: sácala de allí a mano y vuelve a escanear")
    changed = 0
    for asset in assets:
        if asset.discarded == discarded:
            continue
        asset.discarded = discarded
        asset.discarded_at = utcnow() if discarded else None
        if discarded:
            asset.favorite, asset.favorite_at = False, None
        changed += 1
    db.commit()
    if discarded:
        cancel_reductions(db, [a.sha256 for a in assets])
    return changed


def pending_changes(db: Session) -> dict:
    """
    {disk: what applying the changes would do there}: reduced photos and videos to put in place of
    their originals (and what that saves), rescued photos in place of damaged ones, and contents to
    move to the trash; also for unplugged disks
    """
    from database import Volume
    from utils.catalog import connected_roots
    from utils.video_reduce import DISCARDED, pending_work
    connected = connected_roots()
    every = {volume.serial: None for volume in db.query(Volume)}
    result = {}
    for row, copy, volume in pending_work(db, every):
        entry = result.setdefault(volume.name, {'reduce': 0, 'saves': 0, 'trash': 0, 'trash_bytes': 0, 'rescue': 0,
                                                'connected': volume.serial in connected})
        if row is None or row.status == DISCARDED:
            entry['trash'] += 1
            entry['trash_bytes'] += copy.size or 0
        elif row.kind == 'rescue':
            entry['rescue'] += 1   # a damaged photo replaced by what could be rescued of it
        else:
            entry['reduce'] += 1
            entry['saves'] += (copy.size or 0) - (row.reduced_size or 0)
    return result
