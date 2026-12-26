"""
Reduce the videos of a project (a folder of the PC) before sending it to the backup disks.

Same steps as `video_reduce` does for the disks, with the project's own files:

1. `candidates`: its heavy videos. Here also those already in H.265 (what iPhones record), at a lower
   quality; but not the 10-bit HDR ones, which would lose their colours, nor the clips of Live Photos,
   which are told apart by an identifier written in them.
2. `reduce_videos`: made in the PC work folder, to be reviewed. The project does not change.
3. `decide`: the user's choice is applied at once, there is no disk to wait for. The reduced video takes
   the original's place, name and dates, and the original goes to `cancellate/_originales_reemplazados/`;
   a video not wanted goes to `cancellate/`. Nothing is deleted, and what is in `cancellate/` is not sent.

A video the user already knows is the one to keep needs none of that: `keep_as_is` writes down the choice of
the original without making a reduced one, so it is not offered again; `offer_again` takes it back.

If a backup disk already had the original, the reduced one waits to be put there as any other (see
`video_reduce.apply_reductions`), and sending the project does not copy it again.
"""

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from backup import _walk_files as walk_project
from database import Folder, VideoReduction, utcnow
from utils.catalog import ASIDE_ORIGINALS, SKIP_FILES, CatalogError, sha256_file
from utils.catalog_sync import CopyError, _copy_lock, _copy_verified, _free_name
from utils.file_times import copy_file_times
from utils.live_photo import STILL_EXTENSIONS, live_video
from utils.project_backup import hash_of, other_projects
from utils.video_reduce import (ACCEPTED, FAILED, KEEP, PENDING, PROBE_WORKERS, REDUCIBLE, REDUCIBLE_CODECS,
                                REJECTED, Candidate, _make_reduced, _originals_left, _probes, _reduce_lock, _row_dict, probe,
                                work_file, worth_reducing)

logger = logging.getLogger(__name__)

TRASH = 'cancellate'
IN_USE_SECONDS = 5   # Windows does not move an open file: the page may still be playing it
HDR_TRANSFERS = ('arib-std-b67', 'smpte2084')   # HLG and PQ

_by_file: dict = {}   # path -> (size, mtime_ns, probe): the page and the backup window both ask for it


def _open(db: Session, folder_id: int) -> tuple[Folder, Path]:
    folder = db.get(Folder, folder_id)
    if folder is None:
        raise CatalogError("Ese proyecto no existe")
    root = Path(folder.path)
    if not root.is_dir():
        raise CatalogError(f"No existe la carpeta del proyecto: {folder.path}")
    return folder, root


def _files(db: Session, folder: Folder, root: Path) -> list:
    """(path, stat) of the project's files that are sent with it"""
    found = []
    for path in walk_project(root, set(other_projects(db, folder))):
        if path.name.lower() in SKIP_FILES or path.name.startswith('._'):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_size:
            found.append((path, stat))
    return found


def _probe(path: Path, stat) -> dict:
    known = _by_file.get(path)
    if known is None or known[:2] != (stat.st_size, stat.st_mtime_ns):
        known = _by_file[path] = (stat.st_size, stat.st_mtime_ns, probe(path))
    return known[2]


def _is_live(video: Path) -> bool:
    return any(live_video(video.with_suffix(suffix)) is not None for suffix in STILL_EXTENSIONS
               if video.with_suffix(suffix).is_file())


def _is_hdr(info: dict) -> bool:
    return '10' in (info.get('pix_fmt') or '') or info.get('transfer') in HDR_TRANSFERS


def candidates(db: Session, folder_id: int) -> tuple[list[Candidate], dict]:
    """The videos of the project worth reducing, most space saved first, and how many heavy ones are left alone"""
    folder, root = _open(db, folder_id)
    files = [(path, stat) for path, stat in _files(db, folder, root) if path.suffix.lower() in REDUCIBLE]
    with ThreadPoolExecutor(PROBE_WORKERS) as pool:
        probes = list(pool.map(lambda item: _probe(*item), files))
    decided = {sha for (sha,) in db.query(VideoReduction.original_sha256).filter(VideoReduction.status != FAILED)}

    found, left = {}, {'live': 0, 'hdr': 0}
    for (path, stat), info in zip(files, probes):
        gain = worth_reducing(info, stat.st_size, (*REDUCIBLE_CODECS, 'hevc'))
        if gain is None:
            continue
        if _is_hdr(info):
            left['hdr'] += 1
            continue
        if _is_live(path):
            left['live'] += 1
            continue
        sha256 = hash_of(path, stat)
        if sha256 is None or sha256 in decided or sha256 in found:
            continue
        _probes[sha256] = info
        found[sha256] = Candidate(path.relative_to(root).as_posix(), sha256, stat.st_size, info['codec'], info['width'],
                                  info['height'], round(info['duration'], 1), gain.mbps, gain.estimated_size, 0,
                                  gain.fps)
    return sorted(found.values(), key=lambda c: c.size - c.estimated_size, reverse=True), left


def reduce_videos(db: Session, folder_id: int, shas: Optional[list] = None, task=None) -> dict:
    """Make the reduced version of the candidates (or of the chosen ones), to be reviewed"""
    if not _reduce_lock.acquire(blocking=False):
        raise CatalogError("Ya se están reduciendo vídeos: espera a que termine")
    try:
        _, root = _open(db, folder_id)
        chosen = [c for c in candidates(db, folder_id)[0] if shas is None or c.sha256 in set(shas)]
        return _make_reduced(db, chosen, root, task, folder_id=folder_id)
    finally:
        _reduce_lock.release()


def keep_as_is(db: Session, folder_id: int, shas: list) -> int:
    """The originals of these candidates are the ones wanted: they are not offered again. No file changes"""
    # The same lock as reducing: that task writes the rows of the same videos
    if not _reduce_lock.acquire(blocking=False):
        raise CatalogError("Se están reduciendo vídeos: espera a que termine")
    try:
        chosen = [c for c in candidates(db, folder_id)[0] if c.sha256 in set(shas)]
        for c in chosen:
            row = (db.query(VideoReduction).filter(VideoReduction.original_sha256 == c.sha256).first()
                   or VideoReduction(original_sha256=c.sha256))   # there is one if reducing it failed
            row.status, row.decided_at, row.error = REJECTED, utcnow(), None
            row.volume, row.folder_id, row.rel_path, row.original_size = None, folder_id, c.rel_path, c.size
            row.duration, row.width, row.height, row.codec = c.duration, c.width, c.height, c.codec
            db.add(row)
        db.commit()
        return len(chosen)
    finally:
        _reduce_lock.release()


def offer_again(db: Session, folder_id: int, sha256: str):
    """Forget that the original was chosen: the video is again one of the candidates"""
    row = _row(db, folder_id, sha256)
    if row is None or row.status != REJECTED:
        raise CatalogError("Ese vídeo no está entre los que has dejado como están")
    try:
        work_file(row).unlink(missing_ok=True)
    except OSError as e:   # reducing it again writes over it
        logger.info(f"No se ha podido borrar {work_file(row)}: {e}")
    db.delete(row)
    db.commit()


def overview(db: Session, folder_id: int) -> dict:
    """The project's videos to review, those kept as they are, those that failed, and the originals replaced
    that still take space"""
    folder, root = _open(db, folder_id)
    rows = (db.query(VideoReduction).filter(VideoReduction.folder_id == folder.id)
            .order_by(VideoReduction.original_size.desc()).all())
    aside = {'videos': 0, 'bytes': 0}
    for directory, _, names in os.walk(root / TRASH / ASIDE_ORIGINALS):
        for name in names:
            aside['videos'] += 1
            aside['bytes'] += (Path(directory) / name).stat().st_size
    return {
        'name': folder.name,
        'pending': [{**_row_dict(row, set()), 'connected': (root / row.rel_path).is_file()}
                    for row in rows if row.status == PENDING],
        'kept': [_row_dict(row, set()) for row in rows if row.status == REJECTED],
        'failed': [_row_dict(row, set()) for row in rows if row.status == FAILED],
        'set_aside': aside,
    }


def _row(db: Session, folder_id: int, sha256: str) -> Optional[VideoReduction]:
    return db.query(VideoReduction).filter(VideoReduction.original_sha256 == sha256,
                                           VideoReduction.folder_id == folder_id).first()


def original_file(db: Session, folder_id: int, sha256: str) -> Path:
    """The original, in the project, of a video being reviewed"""
    _, root = _open(db, folder_id)
    row = _row(db, folder_id, sha256)
    if row is None or not (root / row.rel_path).is_file():
        raise CatalogError("Ese vídeo ya no está en el proyecto")
    return root / row.rel_path


def _rename(source: Path, target: Path):
    deadline = time.monotonic() + IN_USE_SECONDS
    while True:
        try:
            os.rename(source, target)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise CopyError(f"«{source.name}» está en uso: cierra el programa que lo tenga abierto y vuelve a intentarlo")
            time.sleep(0.1)


def _move_to_trash(path: Path, root: Path, folder: str) -> Path:
    name = _free_name(f"{folder}/{path.relative_to(root).as_posix()}", lambda p: (root / p).exists())
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    _rename(path, target)
    return target


def _replace(path: Path, root: Path, row: VideoReduction):
    original = _move_to_trash(path, root, f"{TRASH}/{ASIDE_ORIGINALS}")
    try:
        _copy_verified(work_file(row), path, row.reduced_sha256)
    except (CopyError, OSError):
        _rename(original, path)   # the original goes back to its place
        raise
    copy_file_times(original, path)


def decide(db: Session, folder_id: int, sha256: str, keep: str) -> VideoReduction:
    """keep='reduced', 'original' or 'none' (neither), applied at once to every copy of that video in the project"""
    if keep not in KEEP:
        raise CatalogError("Elige 'reduced', 'original' o 'none'")
    # The same lock as copying to the disks: a file must not change while the project is being sent
    if not _copy_lock.acquire(blocking=False):
        raise CatalogError("Hay una copia en marcha: espera a que termine")
    try:
        folder, root = _open(db, folder_id)
        row = _row(db, folder_id, sha256)
        if row is None or row.status != PENDING:
            raise CatalogError("Ese vídeo no tiene una versión reducida que elegir")
        if keep != 'original':
            files = [path for path, stat in _files(db, folder, root)
                     if stat.st_size == row.original_size and hash_of(path, stat) == sha256]
            if keep == 'none':
                for path in files:
                    _move_to_trash(path, root, TRASH)
            else:
                if not work_file(row).exists():
                    raise CatalogError("La versión reducida ya no está en el PC: vuelve a reducir el vídeo")
                if not files and not _already_there(root / row.rel_path, row):
                    raise CatalogError("Ese vídeo ya no está en el proyecto")
                for path in files:
                    _replace(path, root, row)
        row.status, row.decided_at = KEEP[keep], utcnow()
        db.commit()
        # Kept only for the disks that have the original
        if row.status != ACCEPTED or not _originals_left(db, row):
            try:
                work_file(row).unlink(missing_ok=True)
            except OSError as e:   # still being played: `clean_work_files` deletes it another time
                logger.info(f"No se ha podido borrar {work_file(row)} todavía: {e}")
        return row
    except (CopyError, OSError) as e:
        db.rollback()
        raise CatalogError(f"No se ha podido cambiar el vídeo: {e}")
    finally:
        _copy_lock.release()


def _already_there(path: Path, row: VideoReduction) -> bool:
    """Replaced by a choice that was cut short before it was written down"""
    return path.is_file() and path.stat().st_size == row.reduced_size and sha256_file(path) == row.reduced_sha256
