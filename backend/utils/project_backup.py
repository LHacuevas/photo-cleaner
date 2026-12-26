"""
Sending a project (a folder of the PC reviewed in the gallery) to the backup disks.

Same rules as `catalog_sync`: nothing on the disks is overwritten or deleted, every copy is read
back and checked, and each one is recorded in the catalog as it is made, so the disk does not have
to be scanned afterwards. On the PC, files are only read.

What is sent is everything in the project's folder (also videos and files the gallery does not show)
but the app's working subfolders: the discarded photos (cancellate/) stay behind. What a disk already
has, in whatever folder, is not copied again. The project's favorites become favorites of the archive.

A photo discarded after the project was sent is still on the disks (and so is the video of a Live
Photo, which is discarded with it). Sending never removes it: the user is
told (`find_discards`) and may discard it there too (`discard_on_disks`), which marks its content as
discarded in the archive and moves it to `_papelera/` on each disk; nothing is deleted.
"""

import json
import os
import shutil
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from backup import _walk_files as walk_project
from database import Asset, CatalogRun, Copy, Folder, Photo, Volume, utcnow
from utils import catalog
from utils.catalog import (ASIDE_DIRS, EMPTY_SHA256, OK, SKIP_FILES, CatalogError, FileEntry, ScanResult, _record,
                           analyze_file, connected_roots, file_kind, find_volume, is_aside, is_flagged, is_marker,
                           normalize_folder, reduced_assets, sha256_file, thumb_path)
from utils.catalog_favorites import IN_CHUNK, set_favorite
from utils.catalog_sync import (COPY, FREE_SPACE_MARGIN, INVALID_NAME, CopyAction, CopyError, CopyPlan, CopyResult,
                                _copy_verified, _free_name, _join, _resolve, _run_plans, _under, discarded_contents)
from utils.live_photo import live_video
from utils.photo_files import get_original_path
from utils.photo_reduce import set_discarded
from utils.video_reduce import apply_reductions

REGISTER = 'register'    # already at its place on the disk (copied outside the app): only the catalog lacks it
SAME_TIME_NS = 2 * 10 ** 9
HASH_WORKERS = 4

DISCARDED = 'descartada en el archivo: no se envía'
EMPTY_FILE = 'archivo vacío (0 bytes)'
REPEATED = 'repetido dentro del proyecto (se copia una vez)'
UNREADABLE_FILE = 'no se puede leer en el PC'

# Runs of the catalog that take no good copy away from a disk: they only read or add, or empty the trash.
# After any other (a scan may find files missing), the last check of a project is not to be trusted.
HARMLESS_RUNS = ('comparar', 'cobertura', 'copiar', 'sincronizar', 'enviar', 'renombrar', 'vaciar')

# {path: (size, mtime_ns, sha256)}: looking at the plan again, or copying after it, does not read
# the whole project again. The copy itself checks the bytes against the hash.
_hashes = {}
_hashes_lock = threading.Lock()


class Cancelled(Exception):
    pass


@dataclass
class ProjectFile:
    path: Path
    relative: str            # inside the project, with '/'
    size: int
    mtime_ns: int
    sha256: str
    favorite: bool = False


@dataclass
class Project:
    folder: Folder
    root: Path
    files: list = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)   # reason -> files that cannot go to any disk
    other_projects: list = field(default_factory=list)  # projects inside this folder: they are sent on their own
    photos: list = field(default_factory=list)          # its photos in the gallery when it was read (see _photos_of)
    discarded: list = field(default_factory=list)       # ProjectFile of each photo in its trash (cancellate/)
    discarded_videos: int = 0                           # how many of those are the video of a Live Photo
    lost_discards: int = 0                              # discarded photos no longer in cancellate/: unknown content


@dataclass
class ProjectPlan(CopyPlan):
    present: int = 0         # files the disk already has, in any folder


def hash_of(path: Path, stat) -> Optional[str]:
    key = os.path.normcase(path)
    with _hashes_lock:
        known = _hashes.get(key)
    if known and known[:2] == (stat.st_size, stat.st_mtime_ns):
        return known[2]
    try:
        sha256 = sha256_file(path)
    except OSError:
        return None
    with _hashes_lock:
        _hashes[key] = (stat.st_size, stat.st_mtime_ns, sha256)
    return sha256


def _photos_of(db: Session, folder_id: int) -> list:
    """[how many, bytes] of the gallery's photos not discarded: if it changes, so has the project"""
    return list(db.query(func.count(Photo.id), func.coalesce(func.sum(Photo.size), 0))
                .filter(Photo.folder_id == folder_id, Photo.is_deleted.is_(False)).one())


def other_projects(db: Session, folder: Folder) -> dict:
    """
    {normcased path: name} of the other projects. One off the list cannot be sent on its own: it is
    left out, so that its files go with the project that contains it.
    """
    own = os.path.normcase(folder.path)
    return {os.path.normcase(f.path): f.name for f in db.query(Folder).filter(Folder.hidden.is_(False))
            if os.path.normcase(f.path) != own}


def read_project(db: Session, folder_id: int, task=None) -> Project:
    """The files of the project that would be sent, identified by their content"""
    folder = db.get(Folder, folder_id)
    if folder is None:
        raise CatalogError("Ese proyecto no existe")
    root = Path(folder.path)
    if not root.is_dir():
        raise CatalogError(f"No existe la carpeta del proyecto: {folder.path}")
    project = Project(folder, root, photos=_photos_of(db, folder.id))

    own, others = os.path.normcase(folder.path), other_projects(db, folder)
    project.other_projects = sorted(name for path, name in others.items() if path.startswith(own.rstrip(os.sep) + os.sep))
    favorites = {os.path.normcase(name) for (name,) in db.query(Photo.filename).filter(
        Photo.folder_id == folder.id, Photo.is_favorite.is_(True), Photo.is_deleted.is_(False))}

    found = []
    for path in walk_project(root, set(others)):
        if path.name.lower() in SKIP_FILES or path.name.startswith('._') or is_marker(path.name):
            continue
        try:
            stat = path.stat()
        except OSError:
            project.skipped[UNREADABLE_FILE] += 1
            continue
        if stat.st_size == 0:
            project.skipped[EMPTY_FILE] += 1
            continue
        found.append((path, stat))
    # Of a repeated file, the one copied is the first: the least buried
    found.sort(key=lambda item: (len(item[0].parts), str(item[0]).lower()))

    # Taken out because the disks already have them: they are not unwanted, nor is the video they share
    backed_up = {os.path.normcase(os.path.splitext(name)[0]) for (name,) in db.query(Photo.filename).filter(
        Photo.folder_id == folder.id, Photo.is_deleted.is_(True), Photo.in_backup.is_(True))}
    thrown = {}   # path in cancellate/ -> path inside the project it had
    for photo in db.query(Photo).filter(Photo.folder_id == folder.id, Photo.is_deleted.is_(True),
                                        Photo.in_backup.is_(False)):
        path = get_original_path(photo)
        try:
            stat = path.stat()
        except OSError:
            project.lost_discards += 1
            continue
        if stat.st_size and path not in thrown:
            thrown[path] = Path(photo.filename).as_posix()
            found.append((path, stat))
        if os.path.normcase(os.path.splitext(photo.filename)[0]) in backed_up:
            continue
        video = live_video(path)
        if video is not None and video not in thrown:
            thrown[video] = Path(photo.filename).with_name(video.name).as_posix()
            found.append((video, video.stat()))
            project.discarded_videos += 1

    total, done = sum(stat.st_size for _, stat in found), 0
    with ThreadPoolExecutor(HASH_WORKERS) as pool:
        def read(item):
            return None if task is not None and task.is_cancelled else hash_of(*item)

        for (path, stat), sha256 in zip(found, pool.map(read, found)):
            if task is not None:
                if task.is_cancelled:
                    raise Cancelled()
                done += stat.st_size
                task.set_progress(done, total)
            if path in thrown:
                if sha256 is None:
                    project.lost_discards += 1
                else:
                    project.discarded.append(ProjectFile(path, thrown[path], stat.st_size, stat.st_mtime_ns, sha256))
                continue
            if sha256 is None or sha256 == EMPTY_SHA256:
                project.skipped[UNREADABLE_FILE] += 1
                continue
            relative = path.relative_to(root).as_posix()
            project.files.append(ProjectFile(path, relative, stat.st_size, stat.st_mtime_ns, sha256,
                                             os.path.normcase(relative) in favorites))
    return project


def _asset_ids(db: Session, contents) -> dict:
    """{sha256: asset id} of those contents (project files or plan actions) the catalog knows"""
    wanted = {c.sha256 for c in contents}
    shas, ids = sorted(wanted), {}
    for start in range(0, len(shas), IN_CHUNK):
        ids.update(tuple(row) for row in db.query(Asset.sha256, Asset.id)
                   .filter(Asset.sha256.in_(shas[start:start + IN_CHUNK])))
    ids.update({sha: asset_id for sha, asset_id in reduced_assets(db).items() if sha in wanted})
    return ids


def disk_copies(db: Session, files: list, roots: dict):
    """
    (volume, copy, sha256 of the project file) of every copy the backup disks have of the contents of these
    project files, as they are or in the reduced version the user chose. On a connected disk, only the
    files still there.
    """
    ids = _asset_ids(db, files)
    shas_of = {}
    for sha256, asset_id in ids.items():
        shas_of.setdefault(asset_id, []).append(sha256)
    volumes = {v.id: v for v in db.query(Volume).filter(Volume.role != 'trabajo')}
    asset_ids = sorted(shas_of)
    for start in range(0, len(asset_ids), IN_CHUNK):
        for copy in db.query(Copy).filter(Copy.asset_id.in_(asset_ids[start:start + IN_CHUNK]), Copy.status == OK):
            volume = volumes.get(copy.volume_id)
            if volume is None or is_aside(copy.rel_path):
                continue
            root = roots.get(volume.serial)
            if root is not None:
                try:
                    if (Path(root) / copy.rel_path).stat().st_size != copy.size:
                        continue
                except OSError:
                    continue   # deleted by hand since the last scan
            for sha256 in shas_of[copy.asset_id]:
                if copy.sha256 == sha256 or not is_flagged(copy):
                    yield volume, copy, sha256


def _copies_by_volume(db: Session, files: list, roots: dict) -> dict:
    """{volume name: {sha256: [paths]}} of the copies on every backup disk (see disk_copies)"""
    result = {name: {} for (name,) in db.query(Volume.name).filter(Volume.role != 'trabajo')}
    for volume, copy, sha256 in disk_copies(db, files, roots):
        result[volume.name].setdefault(sha256, []).append(copy.rel_path)
    return result


def coverage(project: Project, copies: dict) -> dict:
    """On how many backup disks the project's files are: with two or more, the PC's copy can go"""
    counts = Counter(min(2, sum(1 for on_disk in copies.values() if f.sha256 in on_disk)) for f in project.files)
    unreadable = project.skipped[UNREADABLE_FILE]
    return {'files': len(project.files), 'none': counts[0], 'one': counts[1], 'two_or_more': counts[2],
            'unreadable': unreadable,
            'disks': {name: sum(f.sha256 in on_disk for f in project.files) for name, on_disk in copies.items()},
            'safe': bool(project.files) and counts[2] == len(project.files) and not unreadable
            and not project.other_projects}   # deleting the folder would take those with it


def _kept_in_projects(db: Session, project: Project) -> set:
    """
    Contents of the discarded photos that are also in a photo not discarded, of this project or another, or in
    one taken out of its project because the disks already had it
    """
    kept = {f.sha256 for f in project.files}
    sizes = sorted({f.size for f in project.discarded})
    for start in range(0, len(sizes), IN_CHUNK):
        for photo in db.query(Photo).filter(
                or_(and_(Photo.folder_id != project.folder.id, Photo.is_deleted.is_(False)), Photo.in_backup.is_(True)),
                Photo.size.in_(sizes[start:start + IN_CHUNK])):
            path = get_original_path(photo)
            try:
                kept.add(hash_of(path, path.stat()))
            except OSError:
                continue   # that project is not on the PC any more
    return kept


def find_discards(db: Session, project: Project, copies: dict, roots: dict) -> dict:
    """
    The photos discarded in the project that the backup disks still have in the project's folder, and may
    be discarded there too. A mark on a content reaches all its copies, so these are left alone, and only
    counted: one identical to a photo kept in a project, a favorite of the archive, and one that is also
    in other folders of a disk (it may have been kept there on purpose).
    """
    on_disks = _copies_by_volume(db, project.discarded, roots)
    ids = _asset_ids(db, project.discarded)
    kept = _kept_in_projects(db, project) if any(on_disks.values()) else set()
    favorites = {asset_id for (asset_id,) in db.query(Asset.id).filter(Asset.favorite.is_(True))}
    marked = {asset_id for (asset_id,) in db.query(Asset.id).filter(Asset.discarded.is_(True))}
    places = {name: suggest_folder(db, project, name, copies.get(name, {})) for name, found in on_disks.items() if found}

    result = {'discarded': len(project.discarded) + project.lost_discards, 'unknown': project.lost_discards,
              'videos': project.discarded_videos, 'kept': 0, 'favorites': 0, 'elsewhere': 0}
    chosen = {}   # sha256 -> asset id
    for sha256 in {f.sha256 for f in project.discarded}:
        paths = {name: found[sha256] for name, found in on_disks.items() if sha256 in found}
        if not paths:
            continue
        if sha256 in kept:
            result['kept'] += 1
        elif ids[sha256] in favorites:
            result['favorites'] += 1
        elif any(not _under(path.lower(), places[name].lower()) for name, found in paths.items() for path in found):
            result['elsewhere'] += 1
        else:
            chosen[sha256] = ids[sha256]
    result['on_disks'] = len(chosen)
    result['marked'] = sum(asset_id in marked for asset_id in chosen.values())   # already decided: waiting for a disk
    result['disks'] = {name: count for name, found in on_disks.items() if (count := sum(sha in found for sha in chosen))}
    result['asset_ids'] = sorted(set(chosen.values()))
    return result


def _check(db: Session, project: Project, copies: dict, roots: dict, checked_at) -> tuple:
    """The project's coverage and discards, kept to show them on its card without reading the project again"""
    covered, discards = coverage(project, copies), find_discards(db, project, copies, roots)
    shown = {key: value for key, value in discards.items() if key != 'asset_ids'}
    project.folder.backup_check = json.dumps({'coverage': covered, 'discards': shown, 'photos': project.photos},
                                             ensure_ascii=False)
    project.folder.backup_checked_at = checked_at
    db.commit()
    return covered, shown


def last_checks(db: Session) -> dict:
    """
    {folder id: {coverage, discards, checked_at, outdated}} of the projects compared with the disks some time.
    `outdated`: the project has changed since, or a disk with files of it may have lost some.
    """
    checks, disks = {}, {name for (name,) in db.query(Volume.name)}
    for folder in db.query(Folder).filter(Folder.backup_check.isnot(None)):
        check, since = json.loads(folder.backup_check), folder.backup_checked_at
        holders = {name for name, count in check['coverage']['disks'].items() if count}
        # Finished at the very time of the check: before it. The Windows clock moves in steps, and a
        # task that ends with a check often has the same time as it
        runs = db.query(CatalogRun.volumes).filter(
            CatalogRun.command.notin_(HARMLESS_RUNS),
            or_(CatalogRun.finished_at > since,
                and_(CatalogRun.finished_at.is_(None), CatalogRun.started_at >= since)))
        outdated = (check['photos'] != _photos_of(db, folder.id) or not holders <= disks
                    or any(holders & set(json.loads(volumes or '[]')) for (volumes,) in runs))
        checks[folder.id] = {'coverage': check['coverage'], 'discards': check.get('discards'),
                             'checked_at': since.isoformat(), 'outdated': outdated}
    return checks


def suggest_folder(db: Session, project: Project, name: str, on_disk: dict) -> str:
    """
    Where the project goes on a disk: where it already is (a folder with its name, or with at least
    half of its files); otherwise a folder with its name inside the top folder with most files.
    """
    places = Counter()
    for file in project.files:
        ending = '/' + file.relative.lower()
        places.update({path[:-len(ending)] for path in on_disk.get(file.sha256, []) if path.lower().endswith(ending)})
    project_name = project.root.name or f"proyecto_{project.folder.id}"
    for place, count in places.most_common():
        if place.rpartition('/')[2].lower() == project_name.lower() or count * 2 >= len(project.files):
            return place

    volume = find_volume(db, name)
    tops = Counter(path.partition('/')[0] for (path,) in
                   db.query(Copy.rel_path).filter(Copy.volume_id == volume.id, Copy.status == OK)
                   if '/' in path and not is_aside(path))
    return _join(tops.most_common(1)[0][0] if tops else '', project_name)


def _check_folder(path: str) -> str:
    folder = normalize_folder(path.strip())
    parts = folder.split('/')
    if any(not p.strip() or p in ('.', '..') or p != p.rstrip(' .') or INVALID_NAME.search(p) for p in parts):
        raise CatalogError(f"«{path}» no es una carpeta válida: escribe la ruta dentro del disco, sin la letra")
    if parts[0].lower() in ASIDE_DIRS:
        raise CatalogError(f"«{parts[0]}» es una carpeta de la aplicación: elige otra")
    return folder


def plan_project(db: Session, project: Project, name: str, folder: Optional[str], copies: dict, roots: dict) -> ProjectPlan:
    """What sending the project to a folder of a disk would do (by default, the suggested one). Changes nothing."""
    volume = find_volume(db, name)
    if volume.role == 'trabajo':
        raise CatalogError(f"«{name}» es el disco de trabajo, no un backup")
    if volume.serial not in roots:
        raise CatalogError(f"Conecta el disco «{name}»")
    if catalog.volume_info(project.root, size=False).serial == volume.serial:
        raise CatalogError(f"El proyecto está en el propio disco «{name}»: eso no sería una copia de seguridad")
    disk = Path(roots[volume.serial])
    on_disk = copies[name]
    folder = _check_folder(folder) if folder and folder.strip() else suggest_folder(db, project, name, on_disk)

    plan = ProjectPlan(project.folder.name, name, folder, skipped=Counter(project.skipped))
    discarded = discarded_contents(db)
    catalogued = {path.lower() for (path,) in db.query(Copy.rel_path).filter(Copy.volume_id == volume.id,
                                                                             Copy.status == OK)}
    planned, shas, new_folders = set(), set(), set()

    def taken(path: str) -> bool:
        return path.lower() in planned or (disk / path).exists()

    for file in project.files:
        if file.sha256 in on_disk:
            plan.present += 1
            continue
        if file.sha256 in discarded and not file.favorite:
            plan.skipped[DISCARDED] += 1
            continue
        if file.sha256 in shas:
            plan.skipped[REPEATED] += 1
            continue
        destination = _join(folder, file.relative)
        kind, size = COPY, file.size
        if taken(destination):
            there = (disk / destination).stat() if destination.lower() not in planned else None
            if (there is not None and destination.lower() not in catalogued and there.st_size == file.size
                    and abs(there.st_mtime_ns - file.mtime_ns) < SAME_TIME_NS):
                kind, size = REGISTER, 0
            else:
                destination = _free_name(destination, taken)
                plan.renamed += 1
        parent = destination.rpartition('/')[0]
        if parent not in new_folders and not (disk / parent).is_dir():
            new_folders.add(parent)
            plan.new_folders.append(parent)
        planned.add(destination.lower())
        shas.add(file.sha256)
        plan.actions.append(CopyAction(kind, str(file.path), destination, size, file.sha256))
    return plan


def _analysis(source: Path, sha256: str, known: dict) -> dict:
    """What the catalog keeps of a file, without opening it again if it already knows the content"""
    kind = file_kind(source)
    if sha256 in known and (kind == 'other' or thumb_path(sha256).exists()):
        return {'sha256': sha256, 'kind': kind, 'meta': {'readable': True}}
    stat = source.stat()
    data = analyze_file(FileEntry(source, source.name, stat.st_size, stat.st_mtime_ns))
    if data.get('sha256') != sha256:
        raise CopyError(data.get('error') or "el archivo ha cambiado mientras se copiaba: vuelve a enviarlo")
    return data


def _carry_out(db: Session, plan: ProjectPlan, task=None, done_bytes: int = 0, total_bytes: int = 0) -> CopyResult:
    """Copy the files of a plan to its disk, each one recorded in the catalog as soon as it is there"""
    volume = find_volume(db, plan.target)
    roots = connected_roots(refresh=True)
    if volume.serial not in roots:
        raise CatalogError(f"Conecta el disco «{plan.target}»")
    disk = Path(roots[volume.serial])
    known = _asset_ids(db, plan.actions)
    reduced = frozenset(reduced_assets(db))
    result = CopyResult(plan.target)
    for action in plan.actions:
        if task is not None and task.is_cancelled:
            result.cancelled = True
            break
        try:
            source = Path(action.source_path)
            path = action.target_path
            destination = _resolve(disk, path)
            registering = action.kind == REGISTER and destination.is_file() and sha256_file(destination) == action.sha256
            if not registering:
                path = _free_name(path, lambda p: _resolve(disk, p).exists())   # taken since the plan was made
                destination = _resolve(disk, path)
                _copy_verified(source, destination, action.sha256)
            stat = destination.stat()
            # A path catalogued before and deleted by hand keeps its row
            row = db.query(Copy).filter(Copy.volume_id == volume.id, Copy.rel_path == path).first()
            _record(db, volume, row, FileEntry(destination, path, stat.st_size, stat.st_mtime_ns),
                    _analysis(source, action.sha256, known), utcnow(), known, ScanResult(volume.name, str(disk)), reduced)
            db.commit()
            if registering:
                result.registered += 1
            else:
                result.copied += 1
                result.bytes += stat.st_size
        except (CopyError, OSError) as e:
            db.rollback()
            result.errors.append((action.source_path, str(e)))
        finally:
            done_bytes += action.size
            if task is not None:
                task.set_progress(done_bytes, total_bytes)
    return result


def _check_targets(targets: list):
    names = [name for name, _ in targets]
    if not names:
        raise CatalogError("Elige al menos un disco de destino")
    if len(set(names)) != len(names):
        raise CatalogError("Hay discos repetidos en la lista")


def _new_favorites(db: Session, project: Project) -> list:
    """Assets of the project's favorites not marked as such in the archive yet"""
    ids = _asset_ids(db, project.files)
    wanted = {ids[f.sha256] for f in project.files if f.favorite and f.sha256 in ids}
    marked = {asset_id for (asset_id,) in db.query(Asset.id).filter(Asset.favorite.is_(True))}
    return sorted(wanted - marked)


def preview(db: Session, folder_id: int, targets: list, task=None) -> dict:
    """
    What sending the project to each (disk, folder or None) would do. Changes nothing, on the disks or
    in the project; it only keeps how much of it each disk has (see last_checks).
    """
    try:
        project = read_project(db, folder_id, task)
    except Cancelled:
        return {'cancelled': True}
    checked_at = utcnow()
    roots = connected_roots(refresh=True)
    copies = _copies_by_volume(db, project.files, roots)
    covered, discards = _check(db, project, copies, roots, checked_at)
    plans = []
    for name, folder in targets:
        plan = plan_project(db, project, name, folder, copies, roots)
        plans.append({
            'target': name, 'folder': plan.folder, 'files': len(plan.actions), 'bytes': plan.bytes,
            'present': plan.present, 'register': plan.count(REGISTER), 'renamed': plan.renamed,
            'new_folders': plan.new_folders, 'skipped': dict(plan.skipped),
            'free': shutil.disk_usage(roots[find_volume(db, name).serial]).free,
        })
    return {'cancelled': False, 'files': len(project.files), 'bytes': sum(f.size for f in project.files),
            'favorites': sum(f.favorite for f in project.files), 'other_projects': project.other_projects,
            'coverage': covered, 'discards': discards, 'plans': plans}


class _Share:
    """The task as one of several projects sees it: its progress is only a part of the whole"""

    def __init__(self, task, index: int, count: int):
        self.task, self.index, self.count = task, index, count

    @property
    def is_cancelled(self) -> bool:
        return self.task.is_cancelled

    def set_progress(self, done: int, total: int):
        if total > 0:
            self.task.set_progress(self.index * total + done, self.count * total)


def check_projects(db: Session, task=None) -> dict:
    """Compare every listed project with the backup disks, for its card. One not on the PC any more keeps its last check."""
    result = {'checked': 0, 'errors': [], 'cancelled': False}
    folders = [(f.id, f.name) for f in db.query(Folder).filter(Folder.hidden.is_(False)).order_by(Folder.id)]
    for index, (folder_id, name) in enumerate(folders):
        try:
            if preview(db, folder_id, [], _Share(task, index, len(folders)) if task else None)['cancelled']:
                result['cancelled'] = True
                break
            result['checked'] += 1
        except (CatalogError, OSError) as e:
            db.rollback()
            result['errors'].append(f"{name}: {e}")
    return result


def send_project(db: Session, folder_id: int, targets: list, task=None) -> dict:
    """Copy to each (disk, folder or None) what it lacks of the project; it starts only if it fits on all of them"""
    _check_targets(targets)
    try:
        project = read_project(db, folder_id, task)
    except Cancelled:
        return {'targets': {}, 'cancelled': True, 'errors': [], 'error_count': 0, 'favorites': 0}

    def make_plans():
        roots = connected_roots(refresh=True)
        copies = _copies_by_volume(db, project.files, roots)
        plans = [plan_project(db, project, name, path, copies, roots) for name, path in targets]
        for plan in plans:
            free = shutil.disk_usage(roots[find_volume(db, plan.target).serial]).free
            if plan.bytes and plan.bytes + FREE_SPACE_MARGIN > free:
                raise CatalogError(f"No cabe en «{plan.target}»: hay que copiar {plan.bytes / 1e9:.1f} GB y tiene "
                                   f"{free / 1e9:.1f} GB libres")
        return plans

    result = _run_plans(db, 'enviar', [name for name, _ in targets], project.folder.name, make_plans, task,
                        carry_out=_carry_out)
    favorites = _new_favorites(db, project)
    result['favorites'] = set_favorite(db, favorites, True) if favorites else 0
    checked_at, roots = utcnow(), connected_roots()
    result['coverage'], result['discards'] = _check(db, project, _copies_by_volume(db, project.files, roots), roots,
                                                    checked_at)
    return result


def discard_on_disks(db: Session, folder_id: int, names: list, task=None) -> dict:
    """
    Discard in the archive the photos discarded in the project (those of find_discards), and move them to
    `_papelera/` on the disks `names`. The other disks do it when their changes are applied, or from here.
    """
    if not names:
        raise CatalogError("Elige al menos un disco")
    roots = connected_roots(refresh=True)
    for name in names:
        if find_volume(db, name).serial not in roots:
            raise CatalogError(f"Conecta el disco «{name}»")
    try:
        project = read_project(db, folder_id, task)
    except Cancelled:
        return {'trashed': 0, 'errors': [], 'error_count': 0, 'cancelled': True}
    # Found again now: a photo may have been taken back since the user saw the numbers
    ids = find_discards(db, project, _copies_by_volume(db, project.files, roots), roots)['asset_ids']
    if not ids:
        raise CatalogError("Los discos ya no tienen ninguna de las fotos que descartaste")
    set_discarded(db, ids, True)
    applied = apply_reductions(db, task, names, set(ids))
    checked_at, roots = utcnow(), connected_roots()
    covered, discards = _check(db, project, _copies_by_volume(db, project.files, roots), roots, checked_at)
    return {'trashed': applied['trashed'], 'errors': applied['errors'], 'error_count': applied['error_count'],
            'cancelled': applied['cancelled'], 'coverage': covered, 'discards': discards}
