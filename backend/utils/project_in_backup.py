"""
What the backup disks already have of a project, to look at each file beside its copy and take out of the
project the ones that are not needed there.

1. `find`: the project's files whose content is on some backup disk, in any folder and with any name, with
   where each copy is. Changes nothing.
2. `remove`: the chosen ones go to `cancellate/`, where nothing is lost and they are not sent. Each is
   looked for on the disks again first.
3. `restore`: puts them back.

This is not discarding: a discarded photo is offered to be discarded on the disks too, and here the disks
have the copy to keep. So the photos are marked (`photos.in_backup`), and what the gallery does not
show goes to its own folder, `cancellate/_ya_en_backup/`.

A file is offered only if nothing is lost with it. The video of a Live Photo moves with its photo, so both have
to be on the same disk; the edits of an iPhone photo (.AAE) go with it when the disks have them.
"""

import logging
import os
from collections import Counter
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from database import Photo
from utils.catalog import CatalogError, connected_roots, file_kind
from utils.catalog_favorites import set_favorite
from utils.catalog_sync import CopyError, _copy_lock, discarded_contents
from utils.live_photo import STILL_EXTENSIONS, live_video
from utils.photo_files import PhotoFileConflict, get_original_path, move_photo_variants
from utils.project_backup import Cancelled, Project, _asset_ids, _Share, disk_copies, read_project
from utils.project_videos import TRASH, _open, _rename

logger = logging.getLogger(__name__)

ASIDE_IN_BACKUP = '_ya_en_backup'
SIDECAR = '.aae'

# Why some files that are on the disks are not offered
LIVE = 'live'             # Live Photo with only the photo, or only the video, on the disks
EDITS = 'edits'           # .AAE whose photo stays in the project
DISCARDED = 'discarded'   # discarded in the archive: the disks' copy is on its way to the trash


def _key(relative: str) -> str:
    return os.path.normcase(relative)


def _stem(relative: str) -> str:
    return os.path.splitext(_key(relative))[0]


def _items(db: Session, project: Project, roots: dict) -> tuple[dict, Counter]:
    """({path: item to show}, {reason: files on the disks not offered})"""
    copies = {}   # sha256 -> its copies
    for volume, copy, sha256 in disk_copies(db, project.files, roots):
        copies.setdefault(sha256, []).append({
            'disk': volume.name, 'path': copy.rel_path, 'connected': volume.serial in roots, 'size': copy.size,
            'sha256': copy.sha256, 'reduced': copy.sha256 != sha256})
    discarded = discarded_contents(db)
    files = {_key(f.relative): f for f in project.files}
    photos = {_key(p.filename): p for p in db.query(Photo).filter(Photo.folder_id == project.folder.id,
                                                                  Photo.is_deleted.is_(False))}

    def on_disks(file) -> set:
        return set() if file.sha256 in discarded else {c['disk'] for c in copies.get(file.sha256, [])}

    videos, live = {}, set()   # key of a still -> the video of its Live Photo; the keys of those videos
    for key, file in files.items():
        beside = files.get(_stem(key) + '.mov')
        if (file.path.suffix.lower() in STILL_EXTENSIONS and beside is not None
                and (file.sha256 in copies or beside.sha256 in copies) and live_video(file.path) is not None):
            videos[key] = beside
            live.add(_key(beside.relative))
    stills = {_stem(key) for key, file in files.items() if file_kind(file.path) == 'photo'}

    items, left, with_photo = {}, Counter(), set()
    for key, file in files.items():
        is_edits = file.path.suffix.lower() == SIDECAR and _stem(key) in stills
        if key in live or is_edits:
            continue   # they go with their photo
        disks, video = on_disks(file), videos.get(key)
        if video is not None:
            disks &= on_disks(video)
        if not disks:
            if file.sha256 in discarded and file.sha256 in copies:
                left[DISCARDED] += 1
            elif video is not None:
                left[LIVE] += 1
            continue
        together = [file] if video is None else [file, video]
        edits = files.get(_stem(key) + SIDECAR)
        extra = None
        if file_kind(file.path) == 'photo' and edits is not None and on_disks(edits) and _stem(key) not in with_photo:
            with_photo.add(_stem(key))
            together.append(edits)
            extra = edits.relative
        # First, the copy to show beside it: one that can be opened now, and identical if there is one
        shown = sorted((c for c in copies[file.sha256] if c['disk'] in disks),
                       key=lambda c: (not c['connected'], c['reduced'], c['path'].lower()))
        photo = photos.get(key)
        items[file.relative] = {
            'path': file.relative, 'kind': file_kind(file.path), 'size': file.size,
            'total_size': sum(f.size for f in together), 'files': len(together), 'sha256': file.sha256,
            'photo_id': photo.id if photo else None, 'version': photo.phash if photo else None,
            'has_thumb': bool(photo and photo.has_thumb), 'favorite': file.favorite,
            'live': video is not None, 'edits': extra, 'disks': len(disks), 'copies': shown,
        }
    left[EDITS] = sum(1 for key, file in files.items() if file.path.suffix.lower() == SIDECAR
                      and _stem(key) in stills and _stem(key) not in with_photo and on_disks(file))
    return items, left


def _aside_files(root: Path) -> list:
    """(where it is, path it had in the project) of what the gallery does not show and was taken out"""
    aside = root / TRASH / ASIDE_IN_BACKUP
    return [(Path(directory) / name, (Path(directory) / name).relative_to(aside).as_posix())
            for directory, _, names in os.walk(aside) for name in names]


def _removed_photos(db: Session, folder_id: int) -> list:
    return db.query(Photo).filter(Photo.folder_id == folder_id, Photo.is_deleted.is_(True),
                                  Photo.in_backup.is_(True)).order_by(Photo.filename).all()


def _removed(db: Session, folder_id: int, root: Path) -> dict:
    """What was taken out of the project this way and is still in its `cancellate/`, taking up space"""
    count = size = 0
    for path in [get_original_path(p) for p in _removed_photos(db, folder_id)] + [p for p, _ in _aside_files(root)]:
        try:
            size += path.stat().st_size
            count += 1
        except OSError:
            continue   # emptied by hand
    return {'files': count, 'bytes': size}


def find(db: Session, folder_id: int, task=None) -> dict:
    """The files of the project that are already on some backup disk"""
    try:
        project = read_project(db, folder_id, task)
    except Cancelled:
        return {'cancelled': True}
    items, left = _items(db, project, connected_roots(refresh=True))
    return {'cancelled': False, 'files': len(project.files), 'items': list(items.values()),
            'left_out': {reason: count for reason, count in left.items() if count},
            'removed': _removed(db, project.folder.id, project.root)}


def _move(source: Path, target: Path):
    if target.exists():
        raise PhotoFileConflict(f"{target} ya existe")
    target.parent.mkdir(parents=True, exist_ok=True)
    _rename(source, target)


def _outcome(moved: list, errors: list, cancelled: bool, removed: dict) -> dict:
    return {'moved': moved, 'errors': errors[:50], 'error_count': len(errors), 'cancelled': cancelled, 'removed': removed}


def remove(db: Session, folder_id: int, paths: list, task=None) -> dict:
    """Take these files out of the project, to `cancellate/`: only those a backup disk still has now"""
    # The same lock as copying to the disks: the project must not change while it is being sent
    if not _copy_lock.acquire(blocking=False):
        raise CatalogError("Hay una copia en marcha: espera a que termine")
    try:
        try:
            project = read_project(db, folder_id, _Share(task, 0, 2) if task else None)
        except Cancelled:
            _, root = _open(db, folder_id)
            return _outcome([], [], True, _removed(db, folder_id, root))
        items, _ = _items(db, project, connected_roots(refresh=True))
        wanted = list(dict.fromkeys(paths))
        # The archive takes over the favorites, as when a project is sent
        favorites = {f.relative: f for f in project.files if f.favorite}
        chosen = [favorites[path] for path in wanted if path in items and path in favorites]
        if chosen:
            set_favorite(db, sorted(set(_asset_ids(db, chosen).values())), True)

        aside, root = project.root / TRASH / ASIDE_IN_BACKUP, project.root
        moved, errors, cancelled = [], [], False
        for done, path in enumerate(wanted, 1):
            if task is not None and task.is_cancelled:
                cancelled = True
                break
            item = items.get(path)
            try:
                if item is None:
                    raise CopyError("ya no está en el proyecto o ningún disco de backup lo tiene entero")
                if item['photo_id'] is None:
                    _move(root / path, aside / path)
                else:
                    photo = db.get(Photo, item['photo_id'])
                    move_photo_variants(photo, True)
                    photo.in_backup = True
                    db.commit()   # one by one: a photo moved without its mark would pass for a discarded one
                moved.append(path)
                if item['edits']:
                    _move(root / item['edits'], aside / item['edits'])
            except (CopyError, PhotoFileConflict, OSError) as e:
                db.rollback()
                errors.append({'path': path, 'error': str(e)})
            if task is not None:
                _Share(task, 1, 2).set_progress(done, len(wanted))
        return _outcome(moved, errors, cancelled, _removed(db, folder_id, root))
    finally:
        _copy_lock.release()


def restore(db: Session, folder_id: int, paths: Optional[list] = None, task=None) -> dict:
    """Put back in the project what `remove` took out of it: these files, or all of them"""
    if not _copy_lock.acquire(blocking=False):
        raise CatalogError("Hay una copia en marcha: espera a que termine")
    try:
        _, root = _open(db, folder_id)
        keys = None if paths is None else {_key(path) for path in paths}
        stems = None if paths is None else {_stem(path) for path in paths}
        photos = [p for p in _removed_photos(db, folder_id) if keys is None or _key(p.filename) in keys]
        others = [(path, relative) for path, relative in _aside_files(root)
                  if keys is None or _key(relative) in keys
                  or (path.suffix.lower() == SIDECAR and _stem(relative) in stems)]
        moved, errors, cancelled = [], [], False
        for done, entry in enumerate([*photos, *others], 1):
            if task is not None and task.is_cancelled:
                cancelled = True
                break
            is_photo = isinstance(entry, Photo)
            relative = Path(entry.filename).as_posix() if is_photo else entry[1]
            try:
                if is_photo:
                    if not get_original_path(entry).exists():
                        raise CopyError("ya no está en cancellate: recupérala de un disco de backup")
                    move_photo_variants(entry, False)
                    db.commit()
                else:
                    _move(entry[0], root / relative)
                moved.append(relative)
            except (CopyError, PhotoFileConflict, OSError) as e:
                db.rollback()
                errors.append({'path': relative, 'error': str(e)})
            if task is not None:
                task.set_progress(done, len(photos) + len(others))
        return _outcome(moved, errors, cancelled, _removed(db, folder_id, root))
    finally:
        _copy_lock.release()


def project_file(db: Session, folder_id: int, relative: str) -> Path:
    """A file of the project, to show it"""
    _, root = _open(db, folder_id)
    root = root.resolve()
    path = (root / relative).resolve()
    if root not in path.parents or not path.is_file():
        raise CatalogError(f"«{relative}» no está en el proyecto")
    return path
