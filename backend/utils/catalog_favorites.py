"""
Favorites in the archive catalog: the mark, and the folders already looked at in search of them.

Both marks are on the content (the asset), never on a path and never in the files: a photo marked
while looking at one disk is a favorite on every disk that has it, whatever its folder is called
there. Marking a folder as reviewed marks its photos and videos; any folder on any disk then shows
how much of it has been looked at. Nothing is written to the disks.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from database import Asset, Copy, VideoReduction, utcnow
from utils.catalog import (MEDIA_KINDS, CatalogError, find_volume, folder_tree, is_media_copy, normalize_folder)
from utils.whatsapp import has_exif, is_whatsapp

FOLDER_FILES_LIMIT = 5000
IN_CHUNK = 900   # ids per IN (...): SQLite limits the variables of a statement


def _assets(db: Session, ids):
    ids = list(ids)
    for start in range(0, len(ids), IN_CHUNK):
        yield from db.query(Asset).filter(Asset.id.in_(ids[start:start + IN_CHUNK]))


@dataclass
class FolderFile:
    rel_path: str
    sha256: str              # of this file: its thumbnail in the central cache
    asset_id: int            # what the marks are on
    kind: str
    size: Optional[int]
    date_taken: Optional[datetime]
    favorite: bool
    reviewed: bool           # looked at in search of favorites
    discarded: bool = False  # goes to the trash of every disk when the changes are applied
    reduced: str = ''        # '' | 'pending' (minimized, not yet on this disk) | 'applied' (this file is the smaller one)
    #                          | 'rescued' (what could be saved of a damaged photo)
    similar: int = 0         # photos taken one after another that look alike share a number (0: none)
    # What the photo-by-photo review shows in its info panel (from the catalogued content)
    width: Optional[int] = None
    height: Optional[int] = None
    camera_model: Optional[str] = None
    lens_model: Optional[str] = None
    gps_latitude: Optional[float] = None
    gps_longitude: Optional[float] = None
    is_whatsapp: bool = False
    has_exif: bool = False   # what the camera wrote (WhatsApp removes it)


def _media_rows(db: Session, name: str, path: str, recursive: bool):
    volume = find_volume(db, name)
    path = normalize_folder(path)
    under = path + '/' if path else ''
    query = (
        db.query(Copy.rel_path, Copy.status, Copy.size, Copy.error, Copy.sha256, Asset)
        .join(Asset, Copy.asset_id == Asset.id)
        .filter(Copy.volume_id == volume.id, Copy.status == 'ok', Asset.kind.in_(MEDIA_KINDS))
    )
    if under:
        query = query.filter(func.substr(Copy.rel_path, 1, len(under)) == under)
    for rel_path, status, size, error, sha256, asset in query:
        rest = rel_path[len(under):]
        if not recursive and '/' in rest:
            continue
        if is_media_copy(rel_path, status, size, error):
            yield rel_path, size, sha256, asset


SIMILAR_DISTANCE = 12      # phash bits: shots of the same scene (a burst, a repeated pose)
SIMILAR_SECONDS = 15 * 60  # ...taken close in time


def _mark_similar(files: list, phash: dict):
    """Number the runs of consecutive photos (in date order, within a folder) that look alike"""
    def alike(a, b) -> bool:
        if not (phash.get(a.asset_id) and phash.get(b.asset_id)):
            return False
        if a.rel_path.rpartition('/')[0] != b.rel_path.rpartition('/')[0]:
            return False
        if bin(int(phash[a.asset_id], 16) ^ int(phash[b.asset_id], 16)).count('1') > SIMILAR_DISTANCE:
            return False
        return (a.date_taken is None or b.date_taken is None
                or abs((a.date_taken - b.date_taken).total_seconds()) <= SIMILAR_SECONDS)

    group, previous = 0, None
    for f in files:
        if f.kind == 'photo' and previous is not None and alike(previous, f):
            if not previous.similar:
                group += 1
                previous.similar = group
            f.similar = previous.similar
        previous = f if f.kind == 'photo' else None


def folder_files(db: Session, name: str, path: str = '', recursive: bool = False) -> list:
    """
    The photos and videos of a folder of a disk (with `recursive`, also of its subfolders), by date,
    with the marks of their content and whether they have been minimized
    """
    from utils.video_reduce import ACCEPTED   # (it imports this module's neighbours)
    rows = list(_media_rows(db, name, path, recursive))
    reduced = {r.original_sha256: (r.reduced_sha256, r.kind) for r in
               db.query(VideoReduction.original_sha256, VideoReduction.reduced_sha256, VideoReduction.kind)
               .filter(VideoReduction.status == ACCEPTED)}
    files, phash = [], {}
    for rel_path, size, sha256, asset in rows:
        state = ''
        if asset.sha256 in reduced:
            new_sha, kind = reduced[asset.sha256]
            state = ('rescued' if kind == 'rescue' else 'applied') if sha256 == new_sha else 'pending'
        files.append(FolderFile(rel_path, sha256, asset.id, asset.kind, size, asset.date_taken, asset.favorite,
                                asset.favorites_reviewed_at is not None, asset.discarded, state,
                                width=asset.width, height=asset.height, camera_model=asset.camera_model,
                                lens_model=asset.lens_model, gps_latitude=asset.gps_latitude,
                                gps_longitude=asset.gps_longitude, is_whatsapp=is_whatsapp(rel_path),
                                has_exif=has_exif(asset)))
        phash[asset.id] = asset.phash
    files.sort(key=lambda f: (f.rel_path.rpartition('/')[0].lower(), f.date_taken or datetime.max, f.rel_path.lower()))
    files = files[:FOLDER_FILES_LIMIT]
    _mark_similar(files, phash)
    return files


def set_favorite(db: Session, asset_ids: list, favorite: bool) -> int:
    """
    Mark (or unmark) contents as favorites, on every disk at once. Returns how many changed.
    A favorite is kept as it is: no longer discarded, and its minimizing not yet on a disk is undone.
    """
    from utils import photo_reduce   # it builds on this module
    if favorite:
        discarded = [a.id for a in _assets(db, asset_ids) if a.discarded]
        if discarded:
            photo_reduce.set_discarded(db, discarded, False)
        photo_reduce.cancel_reductions(db, [a.sha256 for a in _assets(db, asset_ids)])
    changed = 0
    for asset in _assets(db, asset_ids):
        if asset.favorite != favorite:
            asset.favorite = favorite
            asset.favorite_at = utcnow() if favorite else None
            changed += 1
    db.commit()
    return changed


def set_favorites_reviewed(db: Session, name: str, path: str, reviewed: bool, recursive: bool = False) -> int:
    """
    Mark the photos and videos of a folder (with `recursive`, and of its subfolders) as looked at in
    search of favorites, or not. They count as such in every folder of every disk that has them.
    """
    ids = {asset.id for _, _, _, asset in _media_rows(db, name, path, recursive)}
    if not ids:
        raise CatalogError(f"«{normalize_folder(path) or '/'}» no tiene fotos ni vídeos propios: "
                           "marca sus subcarpetas o todo lo que hay dentro")
    now, changed = utcnow(), 0
    for asset in _assets(db, ids):
        if (asset.favorites_reviewed_at is not None) != reviewed:
            asset.favorites_reviewed_at = now if reviewed else None
            changed += 1
    db.commit()
    return changed


def next_pending_folder(db: Session, name: str, after: Optional[str] = None) -> Optional[str]:
    """
    The next folder of the disk, in tree order after `after` (from the start if None or last),
    with photos or videos of its own not yet looked at in search of favorites
    """
    folders = folder_tree(db, name).folders
    pending = [f.path for f in folders if f.own_media > f.own_fav_reviewed]
    if not pending:
        return None
    if after is not None:
        order = {f.path: i for i, f in enumerate(folders)}
        position = order.get(normalize_folder(after), -1)
        later = [p for p in pending if order[p] > position]
        if later:
            return later[0]
    return pending[0]
