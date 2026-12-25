"""
Freeing space on the disks without losing anything: identical copies inside one disk, and the trash.

- Identical copies (`duplicate_groups` / `remove_duplicates`): the same content at two or more paths of
  the same disk, usually a whole folder copied twice (`FaltanPCCurro/2018 Chequia` and
  `fotosHD/2018-Año/2018 Chequia`). They are shown by groups of folders; the user chooses the folder that
  keeps them and the other copies are moved to `_papelera/` on that disk. The photo itself is not
  discarded: it stays in the folder chosen, and on the other disks nothing changes.
- The trash (`trash_overview` / `empty_trash`): what is in `_papelera/` and `_originales_reemplazados/` of
  a disk is deleted for good only when that is safe: an identical copy is still in use on the same disk,
  or the user's decision (discard, reduced version) is already applied on every disk, so no disk keeps
  the content in use any more; an original replaced by its reduced version also waits until that reduced
  version is on at least MIN_COPIES disks. Anything else found there (put by hand, unknown) is left alone.
- Files gone from a disk (`gone_groups` / `forget_gone`): a scan keeps what it no longer finds as 'falta',
  so a photo lost by accident does not go unnoticed. What the user deleted on purpose (old things that were
  not photos) is forgotten here, by folders, saying first if any photo or video had no other copy.
"""

import os
import re
import stat
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from database import Asset, Copy, FolderReview, VideoReduction, Volume
from utils.catalog import (ASIDE_ORIGINALS, ASIDE_TRASH, OK, CatalogError, connected_roots, find_volume, is_aside,
                           is_marker, normalize_folder)
from utils.catalog_runs import ERROR as RUN_ERROR
from utils.catalog_runs import INTERRUPTED, WARNINGS, finish_run, start_run
from utils.catalog_runs import OK as RUN_OK
from utils.catalog_sync import CopyError, _close_abandoned_runs, _copy_lock, _move_aside, _resolve

IN_CHUNK = 900
SCAN_FROM = 5000   # looking up more contents than this one by one is slower than reading every copy once
SAMPLE = 6

# Folder names that say "a copy of something kept elsewhere": the other folder is suggested to keep the files
LOOSE_NAME = re.compile(r'copia|copy|nueva carpeta|new folder|sin colocar|recolocad|faltan|temp|tmp|backup|'
                        r'duplicad|estrella|favorit|mejores|selecci|best|nuevas?_|varias|otras', re.IGNORECASE)
# ...and those that say "a selection of the best ones": what is removed from them can be marked as favorites
FAVORITES_NAME = re.compile(r'estrella|favorit|mejores|selecci|best|top\b|imprimir', re.IGNORECASE)
# A file name that says "a second copy": «IMG_1 (2).jpg», «Copia de IMG_1.jpg», «IMG_1 - copia.jpg»
COPY_NAME = re.compile(r'\(\d+\)|copia|copy|^\._', re.IGNORECASE)


def _folder(rel_path: str) -> str:
    return rel_path.rpartition('/')[0]


def _in_use_rows(db: Session, volume: Volume) -> list:
    """(rel_path, sha256, size, asset_id) of the files of a disk in use: readable, not set aside, not empty"""
    return [(rel_path, sha, size, asset_id) for rel_path, sha, size, status, error, asset_id in
            db.query(Copy.rel_path, Copy.sha256, Copy.size, Copy.status, Copy.error, Copy.asset_id)
            .filter(Copy.volume_id == volume.id)
            if status == OK and size and sha and not is_aside(rel_path) and not is_marker(rel_path)]


# --- Identical copies inside a disk ---

@dataclass
class DuplicateGroup:
    folders: list            # the folders holding the same files, sorted
    files: int               # contents that are repeated
    extra: int               # copies that would go to the trash
    bytes: int               # space that frees
    keep: str                # the folder suggested to keep them
    favorites: bool          # a folder that loses them is named like a selection of the best photos
    own: dict = field(default_factory=dict)       # folder -> files it holds directly
    sample: list = field(default_factory=list)    # sha256 of a few of them (thumbnails)


def _repeated(db: Session, volume: Volume) -> tuple[dict, dict]:
    by_sha, own = defaultdict(list), defaultdict(int)
    for rel_path, sha, size, asset_id in _in_use_rows(db, volume):
        by_sha[sha].append((rel_path, size, asset_id))
        own[_folder(rel_path)] += 1
    return {sha: copies for sha, copies in by_sha.items() if len(copies) > 1}, own


def _key(copies: list) -> tuple:
    return tuple(sorted({_folder(rel_path) for rel_path, _, _ in copies}))


def _name_score(rel_path: str) -> tuple:
    """Lower is better: a name without «(2)» or «copia», then the shorter one"""
    name = rel_path.rpartition('/')[2]
    return (bool(COPY_NAME.search(name)), len(name), name.lower())


def _suggest(folders: tuple, own: dict) -> str:
    """The folder that looks like the real place: not named like a copy, the most complete, the shorter path"""
    return min(folders, key=lambda f: (len(LOOSE_NAME.findall(f)), -own.get(f, 0), f.count('/'), f.lower()))


def duplicate_groups(db: Session, name: str, folder: str = '') -> list:
    """
    The groups of folders of a disk that hold the same files (with `folder`, only groups touching it),
    the largest space first. A content repeated inside one folder makes a group of that one folder.
    """
    volume = find_volume(db, name)
    folder = normalize_folder(folder)
    repeated, own = _repeated(db, volume)
    groups = {}
    for sha, copies in repeated.items():
        key = _key(copies)
        if folder and not any(f == folder or f.startswith(folder + '/') for f in key):
            continue
        group = groups.get(key)
        if group is None:
            keep = _suggest(key, own)
            group = groups[key] = DuplicateGroup(list(key), 0, 0, 0, keep,
                                                 any(FAVORITES_NAME.search(f) for f in key if f != keep),
                                                 {f: own[f] for f in key})
        group.files += 1
        group.extra += len(copies) - 1
        group.bytes += (len(copies) - 1) * copies[0][1]
        if len(group.sample) < SAMPLE:
            group.sample.append(sha)
    return sorted(groups.values(), key=lambda g: g.bytes, reverse=True)


def _root(db: Session, volume: Volume) -> Path:
    root = connected_roots(refresh=True).get(volume.serial)
    if root is None:
        raise CatalogError(f"Conecta el disco «{volume.name}»")
    return Path(root)


def _same_file(root: Path, rel_path: str, size: int) -> bool:
    path = _resolve(root, rel_path)
    return path.is_file() and path.stat().st_size == size


def _remove_empty_dirs(root: Path, folders) -> int:
    """Remove these folders, and their parents, if they were left with nothing at all inside"""
    removed = 0
    for folder in sorted(set(folders), key=lambda f: f.count('/'), reverse=True):
        while folder:
            try:
                os.rmdir(_resolve(root, folder))
            except OSError:   # not empty (or gone): leave it
                break
            removed += 1
            folder = _folder(folder)
    return removed


def remove_duplicates(db: Session, name: str, choices: list, task=None) -> dict:
    """
    For each choice {folders, keep, favorites}: of every content repeated in exactly those folders,
    keep one copy in `keep` (the best named one there) and move the others to `_papelera/` on the
    disk. With `favorites`, those contents are marked as favorites. The disk must be connected.
    """
    volume = find_volume(db, name)
    for choice in choices:
        if choice['keep'] not in choice['folders']:
            raise CatalogError(f"«{choice['keep']}» no es una de las carpetas del grupo")
    if not _copy_lock.acquire(blocking=False):
        raise CatalogError("Hay una copia en marcha: espera a que termine")
    _close_abandoned_runs(db)
    run_id = start_run(db, 'duplicados', [volume.name], None)
    result = {'moved': 0, 'bytes': 0, 'favorites': 0, 'folders_removed': 0, 'errors': [], 'cancelled': False}
    try:
        root = _root(db, volume)
        repeated, _ = _repeated(db, volume)
        wanted = {tuple(sorted(c['folders'])): c for c in choices}
        work = [(sha, copies, wanted[_key(copies)]) for sha, copies in repeated.items() if _key(copies) in wanted]
        favorites, emptied = set(), set()
        for done, (sha, copies, choice) in enumerate(work, start=1):
            if task is not None and task.is_cancelled:
                result['cancelled'] = True
                break
            kept = min((c for c in copies if _folder(c[0]) == choice['keep']), key=lambda c: _name_score(c[0]))
            try:
                if not _same_file(root, kept[0], kept[1]):
                    raise CopyError(f"la copia que se queda ({kept[0]}) ya no está o ha cambiado: vuelve a escanear")
                for rel_path, size, asset_id in copies:
                    if rel_path == kept[0]:
                        continue
                    if not _same_file(root, rel_path, size):
                        raise CopyError(f"{rel_path} ya no es el archivo que se catalogó: vuelve a escanear")
                    _move_aside(db, volume.id, root, rel_path, f"{ASIDE_TRASH}/{rel_path}")
                    emptied.add(_folder(rel_path))
                    result['moved'] += 1
                    result['bytes'] += size
                if choice.get('favorites') and kept[2] is not None:
                    favorites.add(kept[2])
            except (CopyError, CatalogError, OSError) as e:
                db.rollback()
                result['errors'].append({'path': kept[0], 'error': str(e)})
            if task is not None:
                task.set_progress(done, len(work))
        if favorites:
            from utils.catalog_favorites import set_favorite
            result['favorites'] = set_favorite(db, list(favorites), True)
        result['folders_removed'] = _remove_empty_dirs(root, emptied)
        outcome = INTERRUPTED if result['cancelled'] else WARNINGS if result['errors'] else RUN_OK
        finish_run(db, run_id, outcome, summary={'moved': result['moved'], 'bytes': result['bytes'],
                                                 'favorites': result['favorites'], 'failed': len(result['errors'])})
        result['error_count'] = len(result['errors'])
        result['errors'] = result['errors'][:100]
        return result
    except Exception as e:
        db.rollback()
        finish_run(db, run_id, RUN_ERROR, error=f"{type(e).__name__}: {e}"[:500])
        raise
    finally:
        _copy_lock.release()


# --- The trash ---

TRASH_DIRS = (ASIDE_TRASH, ASIDE_ORIGINALS)
DUPLICATE, DONE_EVERYWHERE, WAITING, UNKNOWN = 'duplicate', 'done', 'waiting', 'unknown'
MIN_COPIES = 2   # an original replaced by its reduced version goes only once that one is on 2 disks


@dataclass
class TrashItem:
    volume: str
    rel_path: str
    size: int
    sha256: str
    state: str                 # duplicate | done (can go) | waiting (another disk still uses it) | unknown (kept)
    waiting_on: list = field(default_factory=list)   # the disks still using it
    few_copies: bool = False   # an original whose reduced version is not yet on MIN_COPIES disks


def _readable_copies(db: Session, shas: set):
    """(sha256, rel_path, size, volume_id) of every readable copy, on any disk, of these contents"""
    query = db.query(Copy.sha256, Copy.rel_path, Copy.size, Copy.volume_id, Copy.status)
    if len(shas) > SCAN_FROM:
        yield from (row[:4] for row in query.filter(Copy.status == OK) if row[0] in shas)
        return
    wanted = list(shas)
    for start in range(0, len(wanted), IN_CHUNK):
        # The status is checked here: in the query, SQLite would go through every "ok" copy by its index
        yield from (row[:4] for row in query.filter(Copy.sha256.in_(wanted[start:start + IN_CHUNK])) if row[4] == OK)


def _in_use_on(db: Session, shas: set) -> dict:
    """{sha256: names of the disks where that content is in use}"""
    names = dict(db.query(Volume.id, Volume.name))
    found = defaultdict(set)
    for sha, rel_path, size, volume_id in _readable_copies(db, shas):
        if size and not is_aside(rel_path):
            found[sha].add(names[volume_id])
    return found


def _trash_rows(db: Session, names: Optional[list]) -> list:
    """(disk, rel_path, size, sha256, asset_id) of the files in the trash folders of the disks"""
    rows = []
    for volume_id, name in db.query(Volume.id, Volume.name).order_by(Volume.id).all():
        if names is not None and name not in names:
            continue
        for folder in TRASH_DIRS:   # a range of the (volume_id, rel_path) index; "0" is the character after "/"
            rows += [(name, *row) for row in
                     db.query(Copy.rel_path, Copy.size, Copy.sha256, Copy.asset_id)
                     .filter(Copy.volume_id == volume_id, Copy.status == OK,
                             Copy.rel_path >= f"{folder}/", Copy.rel_path < f"{folder}0")]
    return rows


def trash_items(db: Session, names: Optional[list] = None) -> list:
    """Every file in the trash folders of the disks (only `names`, if given), with whether it can go"""
    from utils.video_reduce import ACCEPTED, DISCARDED   # it imports catalog_sync, as this module does
    rows = _trash_rows(db, names)
    if not rows:
        return []
    shas = {sha for _, _, _, sha, _ in rows if sha}
    reductions = {r.original_sha256: r for r in db.query(VideoReduction)
                  .filter(VideoReduction.status.in_((ACCEPTED, DISCARDED)))}
    # The versions of what the user threw away (each content: the original and its reduced file):
    # videos deleted in Reduce videos, and contents discarded from the folder viewer
    thrown = {}
    for row in reductions.values():
        if row.status == DISCARDED:
            both = {s for s in (row.original_sha256, row.reduced_sha256) if s}
            thrown.update(dict.fromkeys(both, both))
    discarded = {}
    for asset in db.query(Asset).filter(Asset.discarded.is_(True)):
        row = reductions.get(asset.sha256)
        discarded[asset.id] = {asset.sha256} | ({row.reduced_sha256} if row is not None and row.reduced_sha256 else set())
    related = set(shas) | {r.reduced_sha256 for r in reductions.values() if r.reduced_sha256}
    related |= {sha for group in (*thrown.values(), *discarded.values()) for sha in group}
    used = _in_use_on(db, related)

    items = []
    for name, rel_path, size, sha, asset_id in rows:
        where = rel_path.partition('/')[0]
        item = TrashItem(name, rel_path, size or 0, sha, UNKNOWN)
        row = reductions.get(sha)
        if sha and name in used.get(sha, ()):
            item.state = DUPLICATE   # the same content is still in use on this disk
        elif where == ASIDE_ORIGINALS and row is not None and row.status == ACCEPTED and row.reduced_sha256 \
                and name in used.get(row.reduced_sha256, ()):
            item.waiting_on = sorted(used.get(sha, ()))   # disks where the original is not yet replaced
            item.few_copies = len(used[row.reduced_sha256]) < MIN_COPIES
            item.state = WAITING if item.waiting_on or item.few_copies else DONE_EVERYWHERE
        elif where == ASIDE_TRASH and (asset_id in discarded or sha in thrown):
            versions = discarded.get(asset_id) or thrown[sha]
            item.waiting_on = sorted({disk for s in versions for disk in used.get(s, ())})
            item.state = WAITING if item.waiting_on else DONE_EVERYWHERE
        items.append(item)
    return items


def trash_overview(db: Session) -> dict:
    """{disk: what its trash folders hold, what can be deleted now and what waits for another disk}"""
    roots = connected_roots()
    result = {volume.name: {'connected': volume.serial in roots, 'files': 0, 'bytes': 0, 'can_go': 0,
                            'can_go_bytes': 0, 'waiting': 0, 'waiting_bytes': 0, 'waiting_on': {}, 'few_copies': 0,
                            'unknown': 0, 'unknown_bytes': 0}
              for volume in db.query(Volume).order_by(Volume.name)}
    for item in trash_items(db):
        entry = result[item.volume]
        entry['files'] += 1
        entry['bytes'] += item.size
        if item.state in (DUPLICATE, DONE_EVERYWHERE):
            entry['can_go'] += 1
            entry['can_go_bytes'] += item.size
        elif item.state == WAITING:
            entry['waiting'] += 1
            entry['waiting_bytes'] += item.size
            for name in item.waiting_on:
                entry['waiting_on'][name] = entry['waiting_on'].get(name, 0) + 1
            entry['few_copies'] += item.few_copies
        else:
            entry['unknown'] += 1
            entry['unknown_bytes'] += item.size
    return {name: entry for name, entry in result.items() if entry['files']}


def _delete(path: Path) -> None:
    """Delete a file, also when it is marked read-only (Windows refuses those); if it still fails, the mark goes back"""
    try:
        os.remove(path)
    except PermissionError:
        mode = path.stat().st_mode
        if mode & stat.S_IWRITE:   # not read-only: a real permission problem, or a file in use
            raise
        os.chmod(path, mode | stat.S_IWRITE)
        try:
            os.remove(path)
        except OSError:
            os.chmod(path, mode)
            raise


def empty_trash(db: Session, name: str, task=None) -> dict:
    """
    Delete for good, on a connected disk, what its trash folders hold that can go (see trash_items).
    Each file is checked first (same size as catalogued; for a duplicate, the copy in use is still there).
    """
    volume = find_volume(db, name)
    if not _copy_lock.acquire(blocking=False):
        raise CatalogError("Hay una copia en marcha: espera a que termine")
    _close_abandoned_runs(db)
    run_id = start_run(db, 'vaciar', [volume.name], None)
    result = {'deleted': 0, 'bytes': 0, 'kept': 0, 'errors': [], 'cancelled': False}
    try:
        root = _root(db, volume)
        items = trash_items(db, [volume.name])
        going = [i for i in items if i.state in (DUPLICATE, DONE_EVERYWHERE)]
        result['kept'] = len(items) - len(going)
        in_use_here = defaultdict(list)
        for rel_path, sha, size, _ in _in_use_rows(db, volume):
            in_use_here[sha].append((rel_path, size))
        folders = set()
        for done, item in enumerate(going, start=1):
            if task is not None and task.is_cancelled:
                result['cancelled'] = True
                break
            try:
                if not _same_file(root, item.rel_path, item.size):
                    raise CopyError("ya no es el archivo que se catalogó: vuelve a escanear el disco")
                if item.state == DUPLICATE and not any(_same_file(root, p, s) for p, s in in_use_here[item.sha256]):
                    raise CopyError("la otra copia de este disco ya no está: no se borra")
                _delete(_resolve(root, item.rel_path))
                db.query(Copy).filter(Copy.volume_id == volume.id, Copy.rel_path == item.rel_path).delete()
                db.commit()
                folders.add(_folder(item.rel_path))
                result['deleted'] += 1
                result['bytes'] += item.size
            except (CopyError, OSError) as e:
                db.rollback()
                result['errors'].append({'path': item.rel_path, 'error': str(e)})
            if task is not None:
                task.set_progress(done, len(going))
        _remove_empty_dirs(root, folders)
        outcome = INTERRUPTED if result['cancelled'] else WARNINGS if result['errors'] else RUN_OK
        finish_run(db, run_id, outcome, summary={'deleted': result['deleted'], 'bytes': result['bytes'],
                                                 'kept': result['kept'], 'failed': len(result['errors'])})
        result['error_count'] = len(result['errors'])
        result['errors'] = result['errors'][:100]
        return result
    except Exception as e:
        db.rollback()
        finish_run(db, run_id, RUN_ERROR, error=f"{type(e).__name__}: {e}"[:500])
        raise
    finally:
        _copy_lock.release()


# --- Files gone from a disk (deleted by hand) ---

@dataclass
class GoneGroup:
    path: str           # the folder: the highest one left with nothing at all, or one that still has other files
    whole: bool         # the folder (and everything inside) is gone; else only some of its own files
    files: int
    bytes: int
    media: int          # photos and videos among them
    lost: int           # photos and videos whose content no disk has any more: this was the only copy
    sample: list = field(default_factory=list)   # a few of the file names


def _gone_rows(db: Session, volume: Volume) -> tuple[list, set]:
    """(gone copies, folders that still hold something, with all their parents)"""
    from utils.catalog import MISSING
    gone = db.query(Copy).filter(Copy.volume_id == volume.id, Copy.status == MISSING).all()
    alive = set()
    for (rel_path,) in db.query(Copy.rel_path).filter(Copy.volume_id == volume.id, Copy.status != MISSING):
        folder = _folder(rel_path)
        while folder not in alive:
            alive.add(folder)
            if not folder:
                break
            folder = _folder(folder)
    return gone, alive


def _group_of(folder: str, alive: set) -> tuple[str, bool]:
    """The group a gone file belongs to: its folder if that still has files, else its highest emptied parent"""
    if folder in alive:
        return folder, False
    while folder and _folder(folder) not in alive:
        folder = _folder(folder)
    return folder, True


def gone_groups(db: Session, name: str) -> list:
    """What a disk had at the last scans and is no longer there, by folder, the largest first"""
    volume = find_volume(db, name)
    gone, alive = _gone_rows(db, volume)
    if not gone:
        return []
    # contents with a copy on some disk (in use or set aside)
    still_there = {sha for sha, _, _, _ in _readable_copies(db, {c.sha256 for c in gone if c.sha256})}
    kinds = dict(db.query(Asset.id, Asset.kind).filter(Asset.id.in_({c.asset_id for c in gone if c.asset_id})))
    groups = {}
    for copy in gone:
        path, whole = _group_of(_folder(copy.rel_path), alive)
        group = groups.get(path)
        if group is None:
            group = groups[path] = GoneGroup(path, whole, 0, 0, 0, 0)
        group.files += 1
        group.bytes += copy.size or 0
        if kinds.get(copy.asset_id) in ('photo', 'video'):
            group.media += 1
            group.lost += copy.sha256 not in still_there
        if len(group.sample) < SAMPLE:
            group.sample.append(copy.rel_path[len(path):].lstrip('/'))
    return sorted(groups.values(), key=lambda g: g.bytes, reverse=True)


def forget_gone(db: Session, name: str, paths: list) -> dict:
    """
    Forget, in the catalog, the files of these groups (see gone_groups) that are no longer on the disk:
    deleted on purpose. The disk is not touched (they are not there). Their folders' review marks go too.
    """
    volume = find_volume(db, name)
    gone, alive = _gone_rows(db, volume)
    wanted = set(paths)
    groups = {c.id: _group_of(_folder(c.rel_path), alive) for c in gone}
    chosen = [c for c in gone if groups[c.id][0] in wanted]
    run_id = start_run(db, 'olvidar', [volume.name], None)
    result = {'files': len(chosen), 'bytes': sum(c.size or 0 for c in chosen), 'folders': len(wanted)}
    for copy in chosen:
        db.delete(copy)
    for path in {groups[c.id][0] for c in chosen if groups[c.id][1]}:   # whole folders gone: their marks too
        query = db.query(FolderReview).filter(FolderReview.volume_id == volume.id)
        if path:
            query = query.filter((FolderReview.rel_path == path) | FolderReview.rel_path.startswith(path + '/'))
        query.delete(synchronize_session=False)
    db.commit()
    finish_run(db, run_id, RUN_OK, summary=result)
    return result
