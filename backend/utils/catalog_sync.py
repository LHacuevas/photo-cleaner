"""
Copying between catalogued disks, folder by folder, and keeping their folders paired.

The only module that writes to the backup disks. Its rules:

- Nothing is ever overwritten or deleted. A file in the way is moved aside, on the same
  disk, to `_versiones_reducidas/` (a recompressed version of a photo whose original is
  being copied) or `_dañados/` (an empty file or a photo that does not open).
- Every copy is written to a temporary file, read back and checked against the sha256 in
  the catalog before it gets its name; a copy that does not match is removed.
- What a disk lacks goes into the folder that pairs with the source folder there (where its
  other files already are); a folder the disk does not have is created with the same name.
- Every change is recorded in the catalog as it happens, so the catalog stays true even if
  the copy is interrupted.
"""

import hashlib
import os
import re
import shutil
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from database import Asset, CatalogRun, Copy, FolderReview, VideoReduction, utcnow
from utils.catalog import (ASIDE_DAMAGED, ASIDE_VERSIONS, BOTH, DAMAGED, EMPTY, GONE, HASH_CHUNK, MISSING, OK,
                           UNREADABLE, UNREADABLE_IMAGE, CatalogError, _load_rows, check_kind, connected_roots,
                           find_volume, folder_comparison, kind_of, normalize_folder, reduced_assets,
                           set_folder_review)
from utils.catalog_runs import ERROR as RUN_ERROR
from utils.catalog_runs import INTERRUPTED, RUNNING, WARNINGS, finish_run, start_run
from utils.catalog_runs import OK as RUN_OK

FREE_SPACE_MARGIN = 1024 ** 3      # leave at least 1 GB free on the target
INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

COPY, REPLACE_VERSION, REPLACE_DAMAGED = 'copy', 'replace_version', 'replace_damaged'
# Only when repairing, for broken files no disk has a good copy of
SET_ASIDE, DELETE_EMPTY = 'set_aside', 'delete_empty'

_copy_lock = threading.Lock()   # one copy at a time: two would fight over the same disks


@dataclass
class CopyAction:
    kind: str                # copy | replace_version | replace_damaged
    source_path: str         # on the source disk
    target_path: str         # where it goes on the target disk
    size: int
    sha256: str
    aside_from: str = ''     # replace_*: the file of the target that is moved out of the way...
    aside_to: str = ''       # ...to here, on the same disk
    note: str = ''


@dataclass
class CopyPlan:
    source: str
    target: str
    folder: str
    actions: list = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)   # reason -> files
    new_folders: list = field(default_factory=list)      # folders of the target that will be created
    renamed: int = 0          # copies that get another name because theirs is taken
    unrecoverable: list = field(default_factory=list)   # repairing: (path, situation, size) with no good copy
    intact_elsewhere: int = 0  # repairing: broken extra copies of a photo the disk has intact elsewhere
    conflicts: int = 0        # files whose name is taken there by another content: left out unless asked

    @property
    def bytes(self) -> int:
        return sum(a.size for a in self.actions)

    def count(self, kind: str) -> int:
        return sum(1 for a in self.actions if a.kind == kind)


def _join(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def _leaf(path: str) -> str:
    return path.rpartition('/')[2]


def _under(path: str, folder: str) -> bool:
    return not folder or path == folder or path.startswith(folder + '/')


def _free_name(path: str, taken) -> str:
    """`path`, or `name (2).ext`, `name (3).ext`... if that one is taken"""
    if not taken(path):
        return path
    folder, _, name = path.rpartition('/')
    stem, dot, ext = name.rpartition('.')
    if not dot:
        stem, ext = name, ''
    n = 2
    while True:
        candidate = _join(folder, f"{stem} ({n}){dot}{ext}")
        if not taken(candidate):
            return candidate
        n += 1


def target_folders(comparison) -> dict:
    """
    {folder of the source: folder of the target where its files belong}. In order of preference:
    where most of its own files already are; the parent of where its subfolders went; the folder
    with the same name inside where its parent goes. Of the first two, one with the same name as
    the source folder wins.
    """
    nodes = {f.path: f for f in comparison.folders}
    own = {}
    for folder, files in comparison.files.items():
        places = Counter(f.other_path.rpartition('/')[0] for f in files if f.situation == BOTH)
        if places:
            place, count = places.most_common(1)[0]
            if count * 2 >= sum(places.values()):
                own[folder] = place

    found = {}
    for node in sorted(nodes.values(), key=lambda n: n.path.count('/') if n.path else -1, reverse=True):
        # Where its subfolders went says where it is, even if a subfolder has another name there
        from_children = Counter(found[c].rpartition('/')[0] for c in node.children if found.get(c))
        candidates = [x for x in (own.get(node.path),
                                  from_children.most_common(1)[0][0] if from_children else None) if x is not None]
        same_name = [c for c in candidates if node.path and _leaf(c).lower() == node.name.lower()]
        if same_name or candidates:
            found[node.path] = (same_name or candidates)[0]

    result = {}
    for node in comparison.folders:   # parents first
        if node.path in found:
            result[node.path] = found[node.path]
        elif node.parent is None:
            result[node.path] = ''
        else:
            result[node.path] = _join(result[node.parent], node.name)
    return result


def _wanted(item, kind: Optional[str]) -> bool:
    return kind is None or kind_of(item.kind, item.rel_path) == kind


def _discarded_videos(db: Session) -> set:
    """Videos the user chose to delete (in either version): they go to the trash, not to other disks"""
    return {sha for row in db.query(VideoReduction.original_sha256, VideoReduction.reduced_sha256)
            .filter(VideoReduction.status == 'discarded') for sha in row if sha}


def _discarded_assets(db: Session) -> set:
    """Photos and videos discarded from the folder viewer, in either version: they go to the trash too"""
    thrown = {sha for (sha,) in db.query(Asset.sha256).filter(Asset.discarded.is_(True))}
    return thrown | {reduced for original, reduced in
                     db.query(VideoReduction.original_sha256, VideoReduction.reduced_sha256)
                     if original in thrown and reduced}


def discarded_contents(db: Session) -> set:
    """Every content the user decided to delete from the archive"""
    return _discarded_videos(db) | _discarded_assets(db)


def plan_copy(db: Session, source: str, target: str, folder: str = '', conflicts: bool = False,
              kind: Optional[str] = None) -> CopyPlan:
    """
    What copying `folder` (with its subfolders) of `source` to `target` would do. Changes nothing.
    A file whose name is taken there by a different file (often the same photo edited) is left
    out, to be looked at first, unless `conflicts`: then it is copied as «name (2).ext».
    With `kind` (photo, video, other), only those files; where each folder goes on the target is
    still worked out from all of its files, so its videos land beside its photos.
    """
    check_kind(kind)
    folder = normalize_folder(folder)
    comparison = folder_comparison(db, source, target)
    nodes = {f.path: f for f in comparison.folders}
    if folder not in nodes:
        raise CatalogError(f"«{folder}» no es una carpeta de «{source}»")
    where = target_folders(comparison)
    plan = CopyPlan(comparison.name_a, comparison.name_b, folder)

    on_target = {}
    target_folder_names = set()
    for row in _load_rows(db, find_volume(db, target)):
        if row.status != MISSING:
            on_target[row.rel_path.lower()] = row
            parent = row.rel_path.rpartition('/')[0]
            while parent and parent.lower() not in target_folder_names:
                target_folder_names.add(parent.lower())
                parent = parent.rpartition('/')[0]
    planned, planned_shas = set(), set()
    # Videos whose reduced version was chosen: it, not the original, goes to the other disks
    to_reduce = {sha for (sha,) in db.query(VideoReduction.original_sha256).filter(VideoReduction.status == 'accepted')}
    discarded, thrown = _discarded_videos(db), _discarded_assets(db)

    def taken(path: str) -> bool:
        return path.lower() in on_target or path.lower() in planned

    for path in sorted(p for p in comparison.files if _under(p, folder)):
        for item in comparison.files[path]:
            if item.situation == BOTH or not _wanted(item, kind):
                continue
            if item.sha256 in thrown:
                plan.skipped['descartada: va a la papelera de cada disco'] += 1
                continue
            if item.sha256 in to_reduce:
                plan.skipped['con su versión reducida elegida: se pone en los discos antes (Sincronizar discos lo hace solo)'] += 1
                continue
            if item.sha256 in discarded:
                plan.skipped['vídeo que has decidido borrar (Reduce videos)'] += 1
                continue
            if item.situation in (EMPTY, DAMAGED, UNREADABLE):
                plan.skipped['vacío, dañado o ilegible en el origen'] += 1
                continue
            if item.situation == GONE:
                plan.skipped['ya no está en el origen'] += 1
                continue
            if item.sha256 in planned_shas:
                plan.skipped['copia repetida en el origen (se copia una)'] += 1
                continue
            name = _leaf(item.rel_path)

            if item.other_path:   # the target has another version of this photo
                if (item.other_size or 0) >= (item.size or 0):
                    plan.skipped[f'«{target}» ya tiene una versión igual o más grande'] += 1
                    continue
                aside = _free_name(_join(ASIDE_VERSIONS, item.other_path), taken)
                planned.add(aside.lower())
                action = CopyAction(REPLACE_VERSION, item.rel_path, item.other_path, item.size, item.sha256,
                                    item.other_path, aside, item.note)
            else:
                destination = _join(where[path], name)
                existing = on_target.get(destination.lower())
                if existing is not None and existing.status == OK and (
                        existing.size == 0 or (existing.error or '').startswith(UNREADABLE_IMAGE)):
                    aside = _free_name(_join(ASIDE_DAMAGED, existing.rel_path), taken)
                    planned.add(aside.lower())
                    action = CopyAction(REPLACE_DAMAGED, item.rel_path, existing.rel_path, item.size, item.sha256,
                                        existing.rel_path, aside, "sustituye un archivo vacío o dañado")
                else:
                    free = _free_name(destination, taken)
                    if free != destination and not conflicts:
                        plan.conflicts += 1
                        plan.skipped['ya hay allí otro archivo con su nombre: míralos antes'] += 1
                        continue
                    note = '' if free == destination else f"«{name}» ya existe allí con otro contenido"
                    plan.renamed += free != destination
                    action = CopyAction(COPY, item.rel_path, free, item.size, item.sha256, note=note)
                    new_folder = free.rpartition('/')[0]
                    if new_folder and new_folder.lower() not in target_folder_names:
                        target_folder_names.add(new_folder.lower())
                        plan.new_folders.append(new_folder)
            planned.add(action.target_path.lower())
            planned_shas.add(item.sha256)
            plan.actions.append(action)
    return plan


def plan_repair(db: Session, disk: str, source: str, folder: str = '', set_aside: bool = False,
                kind: Optional[str] = None) -> CopyPlan:
    """
    Replace the empty, damaged or unreadable files of `folder` (and below) of `disk` with the good
    copy `source` has: the file with that name in the folder of `source` that pairs with theirs;
    else at the same path; else the only good file of `source` with that name. The broken file is
    moved to `_dañados/` on its disk. With `set_aside`, the broken files with no good copy are
    dealt with too: empty ones (nothing to lose) are deleted, damaged ones moved to `_dañados/`.
    With `kind`, only the broken photos, videos or other files. Changes nothing.
    """
    check_kind(kind)
    folder = normalize_folder(folder)
    comparison = folder_comparison(db, disk, source)
    if folder not in {f.path for f in comparison.folders}:
        raise CatalogError(f"«{folder}» no es una carpeta de «{disk}»")
    where = target_folders(comparison)
    plan = CopyPlan(comparison.name_b, comparison.name_a, folder)   # copies go from `source` to `disk`

    good, by_name = {}, {}
    for row in _load_rows(db, find_volume(db, source)):
        if row.status == OK and row.size and not (row.error or '').startswith(UNREADABLE_IMAGE):
            good[row.rel_path.lower()] = row
            by_name.setdefault(_leaf(row.rel_path).lower(), []).append(row)
    rows_here = _load_rows(db, find_volume(db, disk))
    taken_here = {row.rel_path.lower() for row in rows_here}
    intact_here = {row.sha256: row.rel_path for row in rows_here
                   if row.status == OK and row.size and not (row.error or '').startswith(UNREADABLE_IMAGE)}
    planned = set()

    def taken(path: str) -> bool:
        return path.lower() in taken_here or path.lower() in planned

    for path in sorted(p for p in comparison.files if _under(p, folder)):
        for item in comparison.files[path]:
            if item.situation not in (EMPTY, DAMAGED, UNREADABLE) or not _wanted(item, kind):
                continue
            name = _leaf(item.rel_path)
            # Elsewhere on `source`, a name alone proves nothing (cameras repeat IMG_7624.JPG year after
            # year): only a file of exactly the same size, which is what a zero-filled photo keeps
            same_size = [r for r in by_name.get(name.lower(), []) if item.size and r.size == item.size]
            found = (good.get(_join(where[path], name).lower()) or good.get(item.rel_path.lower())
                     or (same_size[0] if len(same_size) == 1 else None))
            aside = _free_name(_join(ASIDE_DAMAGED, item.rel_path), taken)
            if found is not None and found.sha256 in intact_here:
                # A broken extra copy of a photo this disk already has intact: nothing to copy
                planned.add(aside.lower())
                plan.actions.append(CopyAction(SET_ASIDE, '', item.rel_path, 0, '', item.rel_path, aside,
                                               f"ya está entera en este disco: {intact_here[found.sha256]}"))
                plan.intact_elsewhere += 1
                continue
            if found is not None:
                planned.add(aside.lower())
                plan.actions.append(CopyAction(REPLACE_DAMAGED, found.rel_path, item.rel_path, found.size,
                                               found.sha256, item.rel_path, aside, f"copia buena: {found.rel_path}"))
                continue
            plan.unrecoverable.append((item.rel_path, item.situation, item.size or 0))
            if not set_aside:
                plan.skipped[f'sin copia buena en «{source}»'] += 1
            elif item.situation == EMPTY:
                plan.actions.append(CopyAction(DELETE_EMPTY, '', item.rel_path, 0, '', note="vacío: se borra"))
            else:
                planned.add(aside.lower())
                plan.actions.append(CopyAction(SET_ASIDE, '', item.rel_path, 0, '', item.rel_path, aside,
                                               "dañado y sin copia buena: se aparta"))
    return plan


class CopyError(Exception):
    pass


def _resolve(root: Path, rel_path: str) -> Path:
    path = (root / rel_path).resolve()
    if root.resolve() not in path.parents:
        raise CopyError(f"Ruta no válida: {rel_path}")
    return path


def _copy_verified(source: Path, destination: Path, sha256: str):
    """Copy through a temporary file, checking the bytes read and then the bytes written"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(f".{destination.name}.photo-cleaner-tmp")
    digest = hashlib.sha256()
    try:
        with open(source, 'rb') as reader, open(temp, 'wb') as writer:
            while chunk := reader.read(HASH_CHUNK):
                digest.update(chunk)
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        if digest.hexdigest() != sha256:
            raise CopyError("el archivo de origen ya no es el que se catalogó: vuelve a escanear ese disco")
        shutil.copystat(source, temp)   # keeps its dates
        check = hashlib.sha256()
        with open(temp, 'rb') as reader:
            while chunk := reader.read(HASH_CHUNK):
                check.update(chunk)
        if check.hexdigest() != sha256:
            raise CopyError("la copia no coincide con el original al releerla: el disco de destino puede fallar")
        os.rename(temp, destination)   # never overwrites: fails if the name was taken meanwhile
    finally:
        if temp.exists():
            temp.unlink()


def _delete_empty(db: Session, volume_id: int, root: Path, rel_path: str):
    """Delete a 0-byte file (nothing to lose) and forget it in the catalog"""
    path = _resolve(root, rel_path)
    if path.is_file():
        if path.stat().st_size != 0:
            raise CopyError("ya no está vacío: vuelve a escanear el disco")
        path.unlink()
    db.query(Copy).filter(Copy.volume_id == volume_id, Copy.rel_path == rel_path).delete()
    db.commit()


def _move_aside(db: Session, volume_id: int, root: Path, rel_path: str, aside: str) -> str:
    """Move a file of the target out of the way, on the same disk, and follow it in the catalog"""
    source = _resolve(root, rel_path)
    target_path = aside
    n = 2
    while _resolve(root, target_path).exists():
        stem, dot, ext = aside.rpartition('.')
        target_path = f"{stem} ({n}).{ext}" if dot else f"{aside} ({n})"
        n += 1
    destination = _resolve(root, target_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source, destination)
    copy = db.query(Copy).filter(Copy.volume_id == volume_id, Copy.rel_path == rel_path).first()
    if copy is not None:
        copy.rel_path = target_path
        copy.last_seen = utcnow()
    db.commit()
    return target_path


@dataclass
class CopyResult:
    target: str
    copied: int = 0
    bytes: int = 0
    replaced_versions: int = 0
    replaced_damaged: int = 0
    set_aside: int = 0
    deleted: int = 0
    registered: int = 0       # sending a project: already at its place, only the catalog lacked it
    errors: list = field(default_factory=list)    # (path, message)
    cancelled: bool = False


def run_copy(db: Session, plan: CopyPlan, task=None, done_bytes: int = 0, total_bytes: int = 0) -> CopyResult:
    """Carry out a plan: both disks must be connected. Each file is recorded in the catalog as soon as it is done."""
    source, target = find_volume(db, plan.source), find_volume(db, plan.target)
    roots = connected_roots(refresh=True)
    if source.serial not in roots and any(a.source_path for a in plan.actions):
        raise CatalogError(f"Conecta el disco «{source.name}» (de donde se copia)")
    if target.serial not in roots:
        raise CatalogError(f"Conecta el disco «{target.name}» (adonde se copia)")
    source_root, target_root = Path(roots.get(source.serial, '.')), Path(roots[target.serial])
    free = shutil.disk_usage(target_root).free
    if plan.bytes + FREE_SPACE_MARGIN > free:
        raise CatalogError(f"No cabe: hay que copiar {plan.bytes / 1e9:.1f} GB y en «{target.name}» "
                           f"quedan {free / 1e9:.1f} GB libres")

    shas = {a.sha256 for a in plan.actions}
    assets = dict(db.query(Asset.sha256, Asset.id).filter(Asset.sha256.in_(shas)))
    reduced = {sha: asset_id for sha, asset_id in reduced_assets(db).items() if sha in shas}
    assets.update(reduced)   # a reduced video is a variant of its original's asset
    result = CopyResult(target.name)
    total_bytes = total_bytes or plan.bytes
    for action in plan.actions:
        if task is not None and task.is_cancelled:
            result.cancelled = True
            break
        try:
            if action.kind == DELETE_EMPTY:
                _delete_empty(db, target.id, target_root, action.target_path)
                result.deleted += 1
                continue
            if action.kind == SET_ASIDE:
                _move_aside(db, target.id, target_root, action.aside_from, action.aside_to)
                result.set_aside += 1
                continue
            source_file = _resolve(source_root, action.source_path)
            if not source_file.is_file():
                raise CopyError("ya no está en el disco de origen: vuelve a escanearlo")
            moved_to = None
            if action.kind != COPY:
                moved_to = _move_aside(db, target.id, target_root, action.aside_from, action.aside_to)
            destination_path = action.target_path
            if _resolve(target_root, destination_path).exists():   # taken since the plan was made
                destination_path = _free_name(destination_path, lambda p: _resolve(target_root, p).exists())
            destination = _resolve(target_root, destination_path)
            try:
                _copy_verified(source_file, destination, action.sha256)
            except (CopyError, OSError):
                if moved_to is not None:   # the good copy did not arrive: the old file goes back to its place
                    _move_aside(db, target.id, target_root, moved_to, action.aside_from)
                raise

            now = utcnow()
            stat = destination.stat()
            db.add(Copy(volume_id=target.id, asset_id=assets.get(action.sha256), rel_path=destination_path,
                        variant='reducida' if action.sha256 in reduced else 'original', size=stat.st_size, mtime_ns=stat.st_mtime_ns, sha256=action.sha256,
                        status=OK, first_seen=now, last_seen=now, verified_at=now))
            db.commit()
            result.copied += 1
            result.bytes += action.size
            result.replaced_versions += action.kind == REPLACE_VERSION
            result.replaced_damaged += action.kind == REPLACE_DAMAGED
        except (CopyError, OSError) as e:
            db.rollback()
            result.errors.append((action.source_path or action.target_path, str(e)))
        finally:
            done_bytes += action.size
            if task is not None:
                task.set_progress(done_bytes, total_bytes)
    return result


def _close_abandoned_runs(db: Session):
    """
    Copies and renames run inside the app: one still 'running' when a new one starts was cut
    short by a restart of the app. (catalog.py runs are left alone: they may be alive in a console.)
    """
    for run in db.query(CatalogRun).filter(CatalogRun.outcome == RUNNING,
                                           CatalogRun.command.in_(_CLOSED_BY_RESTART)):
        run.outcome = INTERRUPTED
        run.error = "la aplicación se cerró o se reinició durante la copia"
    db.commit()


_CLOSED_BY_RESTART = ('copiar', 'reparar', 'renombrar', 'reducir', 'sincronizar', 'enviar', 'duplicados', 'vaciar')

SUMMED = ('copied', 'bytes', 'replaced_versions', 'replaced_damaged', 'set_aside', 'deleted', 'registered', 'failed')


def _run_plans(db: Session, command: str, volumes: list, folder: str, make_plans, task=None,
               kind: Optional[str] = None, carry_out=run_copy) -> dict:
    """Plan and carry out, one target after another, with one entry in the history"""
    if not _copy_lock.acquire(blocking=False):
        raise CatalogError("Ya hay una copia en marcha: espera a que termine")
    _close_abandoned_runs(db)
    run_id = start_run(db, command, volumes, normalize_folder(folder) or None)
    try:
        plans = make_plans()
        total = sum(p.bytes for p in plans)
        done, results = 0, []
        for plan in plans:
            result = carry_out(db, plan, task, done, total)
            results.append(result)
            done += plan.bytes
            if result.cancelled:
                break
        per_target = {}   # a target may get several plans (one per source, when syncing)
        for r in results:
            numbers = per_target.setdefault(r.target, dict.fromkeys(SUMMED, 0))
            for key, value in (('copied', r.copied), ('bytes', r.bytes), ('replaced_versions', r.replaced_versions),
                               ('replaced_damaged', r.replaced_damaged), ('set_aside', r.set_aside),
                               ('deleted', r.deleted), ('registered', r.registered), ('failed', len(r.errors))):
                numbers[key] += value
        cancelled = any(r.cancelled for r in results)
        errors = [e for r in results for e in r.errors]
        # Totals at the top level (what the history shows), and the detail by disk
        summary = {key: sum(t[key] for t in per_target.values()) for key in SUMMED}
        summary['skipped'] = sum(sum(p.skipped.values()) for p in plans)
        summary['targets'] = per_target
        if kind:
            summary['kind'] = kind   # only the photos, videos or other files of the folder
        finish_run(db, run_id, INTERRUPTED if cancelled else WARNINGS if errors else RUN_OK, summary=summary)
        return {'targets': per_target, 'cancelled': cancelled,
                'errors': [{'path': p, 'error': m} for p, m in errors[:100]], 'error_count': len(errors)}
    except Exception as e:
        db.rollback()
        finish_run(db, run_id, RUN_ERROR, error=f"{type(e).__name__}: {e}"[:500])
        raise
    finally:
        _copy_lock.release()


def copy_folder(db: Session, source: str, targets: list, folder: str = '', task=None,
                conflicts: bool = False, kind: Optional[str] = None) -> dict:
    """Copy what each target lacks of `folder` of `source` (with `kind`, only those files), one target after another"""
    return _run_plans(db, 'copiar', [source, *targets], folder,
                      lambda: [plan_copy(db, source, target, folder, conflicts, kind) for target in targets], task, kind)


def repair_folder(db: Session, disk: str, source: str, folder: str = '', set_aside: bool = False,
                  task=None, kind: Optional[str] = None) -> dict:
    """Replace the broken files of `folder` of `disk` with the good copies `source` has (see plan_repair)"""
    return _run_plans(db, 'reparar', [disk, source], folder,
                      lambda: [plan_repair(db, disk, source, folder, set_aside, kind)], task, kind)


# --- Syncing: every disk gets what it lacks of the others ---

NAME_FROM_ANOTHER_SOURCE = 'otro disco trae a ese sitio un archivo distinto con el mismo nombre: sincroniza otra vez después'
SMALLER_VERSION_ELSEWHERE = 'otro disco trae una versión más grande de la misma foto'


def check_sync(db: Session, sources: list, targets: list, favorites_only=()):
    if not targets:
        raise CatalogError("Elige al menos un disco que reciba")
    if not set(favorites_only) <= set(targets):
        raise CatalogError("Un disco que solo recibe favoritas tiene que estar entre los que reciben")
    if len(set(sources)) != len(sources) or len(set(targets)) != len(targets):
        raise CatalogError("Hay discos repetidos en la lista")
    for name in {*sources, *targets}:
        find_volume(db, name)
    for target in targets:
        if not [s for s in sources if s != target]:
            raise CatalogError(f"«{target}» no tiene de dónde recibir: elige otro disco como origen")


NOT_FAVORITE = 'no es favorita: este disco solo recibe las favoritas'


def favorite_shas(db: Session) -> set:
    """The contents of the favorites, also their reduced version if they have one"""
    ids = {asset_id for (asset_id,) in db.query(Asset.id).filter(Asset.favorite.is_(True))}
    shas = {sha for (sha,) in db.query(Asset.sha256).filter(Asset.favorite.is_(True))}
    return shas | {sha for sha, asset_id in reduced_assets(db).items() if asset_id in ids}


def plan_sync(db: Session, sources: list, target: str, conflicts: bool = False,
              favorites_only: bool = False) -> list:
    """
    What `target` lacks of every disk in `sources` (whole disks): one plan per source, each content
    taken once, from the first source that has it, so the first source also decides where new folders
    go. Of the versions of a photo that `target` lacks (the original on one disk, a recompressed copy
    on another), only the largest is copied. With `favorites_only` (a small disk), only the favorites,
    in the same folders as on the other disks. Changes nothing.
    """
    plans = [plan_copy(db, source, target, '', conflicts) for source in sources if source != target]
    if favorites_only:
        favorites, counted = favorite_shas(db), set()
        for plan in plans:
            left_out = {a.sha256 for a in plan.actions if a.sha256 not in favorites} - counted
            if left_out:   # each content counted once, from the first source that has it
                plan.skipped[NOT_FAVORITE] += len(left_out)
                counted |= left_out
            plan.actions = [a for a in plan.actions if a.sha256 in favorites]

    # Versions of a photo: same perceptual hash and date taken (as in the coverage report)
    photo_key = {sha: (phash, date) for sha, phash, date in
                 db.query(Asset.sha256, Asset.phash, Asset.date_taken)
                 .filter(Asset.kind == 'photo', Asset.phash.isnot(None), Asset.date_taken.isnot(None))}
    largest = {}
    for plan in plans:
        for action in plan.actions:
            key = photo_key.get(action.sha256)
            if key is not None and action.size > largest.get(key, (-1, ''))[0]:
                largest[key] = (action.size, action.sha256)

    shas, paths, folders = set(), set(), set()
    for plan in plans:
        kept = []
        for action in plan.actions:
            if action.sha256 in shas:
                continue    # an earlier source brings it
            key = photo_key.get(action.sha256)
            if key is not None and largest[key][1] != action.sha256:
                plan.skipped[SMALLER_VERSION_ELSEWHERE] += 1
                continue
            if action.target_path.lower() in paths:
                plan.skipped[NAME_FROM_ANOTHER_SOURCE] += 1
                continue
            kept.append(action)
            shas.add(action.sha256)
            paths.update(p.lower() for p in (action.target_path, action.aside_to) if p)
        plan.actions = kept
        plan.renamed = sum(1 for a in kept if a.kind == COPY and _leaf(a.target_path) != _leaf(a.source_path))
        used = {a.target_path.rpartition('/')[0].lower() for a in kept if a.kind == COPY}
        plan.new_folders = [f for f in plan.new_folders if f.lower() in used and f.lower() not in folders]
        folders.update(f.lower() for f in plan.new_folders)
    return plans


def free_space(db: Session, name: str) -> Optional[int]:
    """Free bytes on a disk, if it is connected"""
    root = connected_roots().get(find_volume(db, name).serial)
    return shutil.disk_usage(root).free if root else None


def sync_disks(db: Session, sources: list, targets: list, task=None, conflicts: bool = False,
               favorites_only=()) -> dict:
    """
    Copy to each target what it lacks of the sources (see plan_sync), one target after another; to
    those in `favorites_only`, only the favorites. Every disk taking part must be connected, and each
    target must have room for all it lacks.
    """
    check_sync(db, sources, targets, favorites_only)
    roots = connected_roots(refresh=True)
    unplugged = [name for name in dict.fromkeys([*sources, *targets])
                 if find_volume(db, name).serial not in roots]
    if unplugged:
        raise CatalogError(f"Conecta {', '.join(f'«{n}»' for n in unplugged)} para sincronizar")

    def make_plans():
        plans = []
        for target in targets:
            for_target = plan_sync(db, sources, target, conflicts, target in favorites_only)
            needed = sum(p.bytes for p in for_target)
            free = free_space(db, target)
            if free is not None and needed + FREE_SPACE_MARGIN > free:
                raise CatalogError(f"No cabe en «{target}»: le faltan {needed / 1e9:.1f} GB y tiene "
                                   f"{free / 1e9:.1f} GB libres. Déjalo solo como origen o haz sitio antes")
            plans += for_target
        return plans

    # First the user's decisions on these disks, even where a folder is already complete: the reduced
    # photos and videos in place of their originals, and what was discarded to the trash
    from utils.video_reduce import apply_reductions   # it builds on this module
    disks = list(dict.fromkeys([*sources, *targets]))
    applied = apply_reductions(db, task, disks)
    if applied['cancelled']:
        return {'targets': {}, 'cancelled': True, 'applied': applied, 'errors': [], 'error_count': 0}
    result = _run_plans(db, 'sincronizar', disks, '', make_plans, task)
    result['applied'] = applied
    return result


# --- Folder names ---

def rename_folder(db: Session, name: str, path: str, new_name: str) -> int:
    """
    Rename a folder of a connected disk (only its name: it stays where it is), and follow
    its files and review marks in the catalog. Returns how many catalogued files moved.
    """
    volume = find_volume(db, name)
    path = normalize_folder(path)
    new_name = (new_name or '').strip()
    if not path:
        raise CatalogError("La raíz del disco no se puede renombrar")
    if not new_name or new_name in ('.', '..') or INVALID_NAME.search(new_name) or new_name.endswith(('.', ' ')):
        raise CatalogError(f"«{new_name}» no vale como nombre de carpeta en Windows")
    parent, _, old_name = path.rpartition('/')
    new_path = _join(parent, new_name)
    if new_path == path:
        return 0
    root = connected_roots(refresh=True).get(volume.serial)
    if root is None:
        raise CatalogError(f"Conecta el disco «{volume.name}» para renombrar la carpeta")
    source = _resolve(Path(root), path)
    destination = _resolve(Path(root), new_path)
    if not source.is_dir():
        raise CatalogError(f"«{path}» ya no está en «{volume.name}»: vuelve a escanear el disco")
    if destination.exists() and new_name.lower() != old_name.lower():
        raise CatalogError(f"Ya hay una carpeta «{new_name}» al lado: no se juntan carpetas")

    run_id = start_run(db, 'renombrar', [volume.name], path)
    try:
        os.rename(source, destination)
        prefix, now = path + '/', utcnow()
        moved = 0
        copies = db.query(Copy).filter(Copy.volume_id == volume.id,
                                       func.substr(Copy.rel_path, 1, len(prefix)) == prefix)
        for copy in copies:
            copy.rel_path = new_path + copy.rel_path[len(path):]
            copy.last_seen = now
            moved += 1
        for review in db.query(FolderReview).filter(FolderReview.volume_id == volume.id):
            if review.rel_path == path or review.rel_path.startswith(prefix):
                review.rel_path = new_path + review.rel_path[len(path):]
        db.commit()
    except Exception as e:
        db.rollback()
        finish_run(db, run_id, RUN_ERROR, error=f"{type(e).__name__}: {e}"[:500])
        raise
    finish_run(db, run_id, RUN_OK, summary={'files_moved': moved, 'from': path, 'to': new_path})
    return moved


# --- Validating a pair of folders ---

def _differences(node) -> int:
    return node.only + node.empty + node.damaged + node.unreadable + node.gone


def validate_pair(db: Session, a: str, b: str, path: str) -> dict:
    """
    Mark a folder of `a` and its pair on `b` as reviewed, with everything inside, once they
    hold the same: nothing of one is missing on the other and nothing is damaged.
    """
    path = normalize_folder(path)
    there = {f.path: f for f in folder_comparison(db, a, b).folders}
    node = there.get(path)
    if node is None:
        raise CatalogError(f"«{path}» no es una carpeta de «{a}»")
    if not node.files:
        raise CatalogError("La carpeta está vacía")
    if _differences(node):
        raise CatalogError(f"Aún no coinciden: {node.only} archivos solo en «{a}» y "
                           f"{node.empty + node.damaged + node.unreadable + node.gone} vacíos, dañados o desaparecidos")
    if node.partner is None or node.partner_files != node.both:
        raise CatalogError(f"Su contenido no está todo en una misma carpeta de «{b}»")
    back = {f.path: f for f in folder_comparison(db, b, a).folders}.get(node.partner)
    if back is None or _differences(back):
        raise CatalogError(f"La carpeta «{node.partner}» de «{b}» tiene archivos que no están en «{a}» "
                           "o que están dañados: compáralo al revés")
    return {
        'a': set_folder_review(db, a, path, True, recursive=True),
        'b': set_folder_review(db, b, node.partner, True, recursive=True),
        'partner': node.partner,
    }
