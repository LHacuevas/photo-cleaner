"""
Reduce catalogued videos to H.265 and let the user keep, video by video, the original or the reduced one.

1. `candidates`: the videos of a folder of a connected disk whose bitrate is high for their resolution.
2. `reduce_videos`: encode them into the PC work folder (never on the disks) with Intel QuickSync
   (x265 if it is not available), check the result and offer it ('pending').
3. `decide`: the user keeps the reduced one ('accepted'), the original ('rejected') or neither
   ('discarded': the video is moved to `_papelera/` on every disk, to be emptied by hand).
4. `apply_reductions`: on every connected disk that has the original, the original goes to
   `_originales_reemplazados/` and the reduced file takes its place, with its modification date,
   recorded as the 'reducida' variant of the same asset. Disks connected later get it on the next run.

The originals set aside are deleted by hand, once the reduced video is on every disk.
"""

import json
import logging
import os
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from config import CATALOG_CACHE_DIR
from database import Asset, Copy, VideoReduction, Volume, utcnow
from utils.catalog import (ASIDE_DAMAGED, ASIDE_ORIGINALS, ASIDE_TRASH, OK, CatalogError, connected_roots, find_volume, is_aside,
                           normalize_folder, sha256_file, thumb_path, video_thumbnail)
from utils.catalog_runs import ERROR as RUN_ERROR
from utils.catalog_runs import INTERRUPTED, WARNINGS, finish_run, start_run
from utils.catalog_runs import OK as RUN_OK
from utils.catalog_sync import FREE_SPACE_MARGIN, CopyError, _copy_lock, _copy_verified, _move_aside, _under
from utils.image_processing import ImageProcessor

logger = logging.getLogger(__name__)

WORK_DIR = CATALOG_CACHE_DIR / 'reduced'
PENDING, ACCEPTED, REJECTED, NOT_WORTH, FAILED = 'pending', 'accepted', 'rejected', 'not_worth', 'failed'
DISCARDED = 'discarded'   # neither: the video goes to `_papelera/` on every disk
KEEP = {'reduced': ACCEPTED, 'original': REJECTED, 'none': DISCARDED}

# Containers that take H.265 as they are (the file keeps its name), and codecs worth re-encoding.
# HEVC sources are left alone: already efficient, and often 10-bit HDR that 8-bit output would flatten.
REDUCIBLE = {'.mp4': 'mp4', '.m4v': 'mp4', '.3gp': 'mp4', '.mov': 'mov'}
REDUCIBLE_CODECS = {'h264', 'mpeg4', 'h263', 'mjpeg'}
# Bitrate (Mbps) the reduced video ends up near, by its long side; reduced only above WORTH times it
TARGET_MBPS = ((3000, 10.0), (1900, 3.5), (1200, 2.0), (0, 1.0))
WORTH = 1.5
NOT_WORTH_RATIO = 0.8    # a result bigger than this share of the original is not offered
QUALITY = 26             # QuickSync global_quality / x265 CRF: chosen by the user on a real video
# Videos already in H.265 (only those of a project, see project_videos): at 26 those of an iPhone grew
# (104 -> 134 MB); at 30 they take 30-60 % less and look the same (measured on real ones, SSIM 0.95-0.96)
QUALITY_HEVC = 30
HEVC_RATIO = 0.6         # what they are expected to end up in, more or less
SLOW_MOTION = 100        # frames per second: above it, more bitrate is needed
ENCODE_TIMEOUT = 3 * 3600
PROBE_WORKERS = 8

_probes: dict = {}       # sha256 -> probe of that content
_reduce_lock = threading.Lock()


class ReduceError(Exception):
    pass


def target_mbps(width: int, height: int) -> float:
    long_side = max(width or 0, height or 0)
    return next(mbps for side, mbps in TARGET_MBPS if long_side >= side)


def work_file(row: VideoReduction) -> Path:
    return WORK_DIR / f"{row.original_sha256}{PurePosixPath(row.rel_path or '').suffix.lower() or '.mp4'}"


def _ffprobe() -> str:
    ffmpeg = Path(ImageProcessor.get_ffmpeg_path())
    probe = ffmpeg.with_name(ffmpeg.name.lower().replace('ffmpeg', 'ffprobe'))
    return str(probe) if probe.parent != Path('.') else 'ffprobe'


def probe(path: Path) -> dict:
    """codec, width, height, frames (if the container says) and duration of a video's first video stream"""
    try:
        output = subprocess.run(
            [_ffprobe(), '-v', 'error', '-select_streams', 'v:0', '-show_entries',
             'stream=codec_name,width,height,nb_frames,pix_fmt,color_transfer:format=duration', '-of', 'json', str(path)],
            capture_output=True, text=True, timeout=120, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).stdout
        data = json.loads(output or '{}')
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    stream = (data.get('streams') or [{}])[0]
    frames = stream.get('nb_frames')
    return {
        'codec': stream.get('codec_name'),
        'width': stream.get('width') or 0,
        'height': stream.get('height') or 0,
        'frames': int(frames) if str(frames or '').isdigit() else None,
        'duration': float(data.get('format', {}).get('duration') or 0),
        'pix_fmt': stream.get('pix_fmt'),
        'transfer': stream.get('color_transfer'),
    }


# --- 1. Candidates ---

@dataclass
class Candidate:
    rel_path: str
    sha256: str
    size: int
    codec: str
    width: int
    height: int
    duration: float
    mbps: float
    estimated_size: int
    disks: int            # on how many disks this video is
    fps: int = 0


@dataclass
class Gain:
    mbps: float
    estimated_size: int
    fps: int


def worth_reducing(info: dict, size: int, codecs=REDUCIBLE_CODECS) -> Optional[Gain]:
    """What reducing a video with this probe would give; None if its bitrate is not high for what it is"""
    if info.get('codec') not in codecs or not info.get('duration'):
        return None
    mbps = size * 8 / info['duration'] / 1e6
    fps = round((info.get('frames') or 0) / info['duration'])
    target = target_mbps(info['width'], info['height'])
    if fps > SLOW_MOTION:
        target *= (fps / 30) ** 0.5
    if mbps <= WORTH * target:
        return None
    estimated = min(size, int(target * 1e6 * info['duration'] / 8))
    if info['codec'] == 'hevc':
        estimated = max(estimated, int(HEVC_RATIO * size))
    return Gain(round(mbps, 1), estimated, fps)


def _root(db: Session, name: str) -> tuple[Volume, Path]:
    volume = find_volume(db, name)
    root = connected_roots(refresh=True).get(volume.serial)
    if root is None:
        raise CatalogError(f"Conecta el disco «{volume.name}»")
    return volume, Path(root)


def candidates(db: Session, name: str, folder: str = '') -> list[Candidate]:
    """The videos of `folder` (and below) worth reducing, most space saved first. The disk must be connected."""
    volume, root = _root(db, name)
    folder = normalize_folder(folder)
    decided = {sha for (sha,) in db.query(VideoReduction.original_sha256).filter(VideoReduction.status != FAILED)}
    rows = (db.query(Copy.rel_path, Copy.sha256, Copy.size).join(Asset, Copy.asset_id == Asset.id)
            .filter(Copy.volume_id == volume.id, Copy.status == OK, Asset.kind == 'video',
                    Copy.variant != 'reducida', Copy.size > 0))
    files = {}
    for rel_path, sha, size in rows:
        if (_under(rel_path, folder) and not is_aside(rel_path) and sha not in decided and sha not in files
                and PurePosixPath(rel_path).suffix.lower() in REDUCIBLE):
            files[sha] = (rel_path, size)

    def probe_one(sha: str) -> tuple[str, dict]:
        if sha not in _probes:
            _probes[sha] = probe(root / files[sha][0])
        return sha, _probes[sha]

    with ThreadPoolExecutor(PROBE_WORKERS) as pool:
        probes = dict(pool.map(probe_one, files))
    on_disks = {}   # status checked here, not in SQL (see _in_use)
    for sha, volume_id, status in (db.query(Copy.sha256, Copy.volume_id, Copy.status)
                                   .filter(Copy.sha256.in_(list(files)))):
        if status == OK:
            on_disks.setdefault(sha, set()).add(volume_id)
    disks = {sha: len(volumes) for sha, volumes in on_disks.items()}

    result = []
    for sha, (rel_path, size) in files.items():
        info = probes.get(sha) or {}
        gain = worth_reducing(info, size)
        if gain is not None:
            result.append(Candidate(rel_path, sha, size, info['codec'], info['width'], info['height'],
                                    round(info['duration'], 1), gain.mbps, gain.estimated_size, disks.get(sha, 1),
                                    gain.fps))
    result.sort(key=lambda c: c.size - c.estimated_size, reverse=True)
    return result


# --- 2. Reduce, on the PC ---

# A keyframe every 60 frames (~2 s, like the phones): a player can jump to any minute at once. QuickSync's
# default was one every 8-17 s, and jumping meant decoding up to 17 s of video first. Costs ~7 % in size.
KEYFRAME_EVERY = 60
# Kept in VideoReduction.encoder after the encoder's name: says the file was made this way
MADE_WITH = f" g{KEYFRAME_EVERY}"


def _encoders(quality: int) -> list:
    common = ['-g', str(KEYFRAME_EVERY), '-tag:v', 'hvc1']
    return [
        ('hevc_qsv', ['-vf', 'format=nv12', '-c:v', 'hevc_qsv', '-global_quality', str(quality),
                      '-preset', 'slow', *common]),
        ('libx265', ['-pix_fmt', 'yuv420p', '-c:v', 'libx265', '-crf', str(quality), '-preset', 'medium',
                     '-x265-params', 'log-level=error', *common]),
    ]


def _encode(source: Path, output: Path, muxer: str, quality: int = QUALITY) -> str:
    """Encode to H.265, keeping date, GPS and orientation. Returns the encoder that worked."""
    errors = []
    for encoder, video_args in _encoders(quality):
        for audio_args in (['-c:a', 'copy'], ['-c:a', 'aac', '-b:a', '128k']):
            command = [ImageProcessor.get_ffmpeg_path(), '-nostdin', '-loglevel', 'error', '-y', '-i', str(source),
                       '-map', '0:v:0', '-map', '0:a?', '-map_metadata', '0',
                       # Phones record at a variable frame rate: keep every frame with its own time
                       # (the default evens the rate out, dropping frames: 599 of 614 in a real video)
                       '-fps_mode', 'passthrough', *video_args, *audio_args,
                       '-movflags', 'use_metadata_tags+faststart', '-f', muxer, str(output)]
            try:
                done = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                      stdin=subprocess.DEVNULL, timeout=ENCODE_TIMEOUT,
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except subprocess.TimeoutExpired:
                raise ReduceError("FFmpeg tardó demasiado")
            if done.returncode == 0 and output.exists() and output.stat().st_size > 0:
                return encoder
            errors.append(f"{encoder}: {(done.stderr or '').strip()[-300:]}")
    raise ReduceError("; ".join(errors))


def _check(original: dict, output: Path):
    """The reduced video plays as long as the original and has (about) its frames"""
    reduced = probe(output)
    if reduced.get('codec') != 'hevc':
        raise ReduceError("el resultado no es un vídeo H.265 legible")
    if abs(reduced['duration'] - original['duration']) > max(1.0, 0.02 * original['duration']):
        raise ReduceError(f"dura {reduced['duration']:.1f} s y el original {original['duration']:.1f} s")
    if original.get('frames') and reduced.get('frames'):
        if abs(reduced['frames'] - original['frames']) > max(3, 0.02 * original['frames']):
            raise ReduceError(f"tiene {reduced['frames']} fotogramas y el original {original['frames']}")


def _make_reduced(db: Session, chosen: list, root: Path, task=None, volume: Optional[str] = None,
                  folder_id: Optional[int] = None) -> dict:
    """Encode these candidates, read from a disk (`volume`) or a project of the PC (`folder_id`)"""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    total, done = sum(c.size for c in chosen), 0
    counts = {PENDING: 0, NOT_WORTH: 0, FAILED: 0, 'saved_bytes': 0, 'cancelled': False}
    for candidate in chosen:
        if task is not None and task.is_cancelled:
            counts['cancelled'] = True
            break
        row = (db.query(VideoReduction).filter(VideoReduction.original_sha256 == candidate.sha256).first()
               or VideoReduction(original_sha256=candidate.sha256))
        row.volume, row.folder_id = volume, folder_id
        row.rel_path, row.original_size = candidate.rel_path, candidate.size
        row.duration, row.width, row.height, row.codec = (candidate.duration, candidate.width,
                                                          candidate.height, candidate.codec)
        row.error, row.reduced_sha256, row.reduced_size, row.created_at = None, None, None, utcnow()
        db.add(row)
        source, output = root / candidate.rel_path, work_file(row)
        temp = output.with_name(f"{output.stem}.tmp{output.suffix}")
        try:
            quality = QUALITY_HEVC if candidate.codec == 'hevc' else QUALITY
            row.encoder = _encode(source, temp, REDUCIBLE[output.suffix], quality) + MADE_WITH
            _check(_probes.get(candidate.sha256) or probe(source), temp)
            os.replace(temp, output)
            row.reduced_size = output.stat().st_size
            if row.reduced_size > NOT_WORTH_RATIO * candidate.size:
                row.status = NOT_WORTH
                output.unlink()
            else:
                row.status = PENDING
                row.reduced_sha256 = sha256_file(output)
                counts['saved_bytes'] += candidate.size - row.reduced_size
                video_thumbnail(output, row.reduced_sha256)
                if not thumb_path(candidate.sha256).exists():
                    video_thumbnail(source, candidate.sha256)
        except (ReduceError, OSError) as e:
            row.status, row.error = FAILED, str(e)[:1000]
            logger.warning("No se ha podido reducir %s: %s", candidate.rel_path, e)
        finally:
            temp.unlink(missing_ok=True)
        counts[row.status] += 1
        db.commit()
        done += candidate.size
        if task is not None:
            task.set_progress(done, total)
    return counts


def reduce_videos(db: Session, name: str, folder: str = '', shas: Optional[list] = None, task=None) -> dict:
    """Make the reduced version of the candidates of a folder (or of the chosen ones), to be reviewed"""
    if not _reduce_lock.acquire(blocking=False):
        raise CatalogError("Ya se están reduciendo vídeos: espera a que termine")
    try:
        volume, root = _root(db, name)
        chosen = [c for c in candidates(db, name, folder) if shas is None or c.sha256 in set(shas)]
        return _make_reduced(db, chosen, root, task, volume=volume.name)
    finally:
        _reduce_lock.release()


def reencode(db: Session, task=None) -> dict:
    """
    Make again the reduced files not yet put on any disk (pending or chosen) that were made before the
    current settings (MADE_WITH). Read from whichever connected disk has the original; a failure keeps
    the old file. Each one is saved as it is done, so stopping and running it again goes on from there.
    """
    if not _reduce_lock.acquire(blocking=False):
        raise CatalogError("Ya se están reduciendo vídeos: espera a que termine")
    try:
        roots = connected_roots(refresh=True)
        rows = [row for row in db.query(VideoReduction).filter(VideoReduction.status.in_((PENDING, ACCEPTED)),
                                                               VideoReduction.folder_id.is_(None))
                .order_by(VideoReduction.original_size.desc())
                if not (row.encoder or '').endswith(MADE_WITH) and not _applied_somewhere(db, row)]
        counts = {'redone': 0, 'not_connected': 0, 'failed': 0, 'cancelled': False}
        total, done = sum(row.original_size or 0 for row in rows), 0
        for row in rows:
            if task is not None and task.is_cancelled:
                counts['cancelled'] = True
                break
            sources = [(copy, volume) for copy, volume in _originals_left(db, row) if volume.serial in roots]
            if not sources:
                counts['not_connected'] += 1
                continue
            copy, volume = sources[0]
            source, output = Path(roots[volume.serial]) / copy.rel_path, work_file(row)
            temp = output.with_name(f"{output.stem}.tmp{output.suffix}")
            try:
                encoder = _encode(source, temp, REDUCIBLE[output.suffix])
                _check(_probes.get(row.original_sha256) or probe(source), temp)
                os.replace(temp, output)
                row.encoder, row.reduced_size = encoder + MADE_WITH, output.stat().st_size
                row.reduced_sha256 = sha256_file(output)
                video_thumbnail(output, row.reduced_sha256)
                counts['redone'] += 1
            except (ReduceError, OSError) as e:
                counts['failed'] += 1
                logger.warning("No se ha podido volver a reducir %s: %s", row.rel_path, e)
            finally:
                temp.unlink(missing_ok=True)
            db.commit()
            done += row.original_size or 0
            if task is not None:
                task.set_progress(done, total)
        return counts
    finally:
        _reduce_lock.release()


# --- 3. The user's choice ---

def _applied_somewhere(db: Session, row: VideoReduction) -> bool:
    return row.reduced_sha256 is not None and db.query(Copy.id).filter(Copy.sha256 == row.reduced_sha256).first() is not None


def decide(db: Session, original_sha256: str, keep: str) -> VideoReduction:
    """
    keep='reduced', 'original' or 'none' (delete both: the video goes to `_papelera/` on every disk,
    the reduced file is deleted from the PC). Changing one's mind is possible until it is applied on a disk.
    """
    if keep not in KEEP:
        raise CatalogError("Elige 'reduced', 'original' o 'none'")
    row = db.query(VideoReduction).filter(VideoReduction.original_sha256 == original_sha256).first()
    if row is None or row.status not in (PENDING, ACCEPTED, REJECTED, DISCARDED):
        raise CatalogError("Ese vídeo no tiene una versión reducida que elegir")
    if keep != 'none' and _applied_somewhere(db, row):
        raise CatalogError("La versión reducida ya está puesta en un disco: no se puede cambiar desde aquí")
    if keep != 'none' and _in_trash(db, row):
        raise CatalogError("Ese vídeo ya está en la papelera de un disco: sácalo de allí a mano")
    if keep == 'reduced' and not work_file(row).exists():
        raise CatalogError("La versión reducida ya no está en el PC: vuelve a reducir el vídeo")
    row.status = KEEP[keep]
    row.decided_at = utcnow()
    db.commit()
    return row


def _in_trash(db: Session, row: VideoReduction) -> bool:
    shas = [s for s in (row.original_sha256, row.reduced_sha256) if s]
    return db.query(Copy.id).filter(Copy.sha256.in_(shas), Copy.rel_path.like(f"{ASIDE_TRASH}/%")).first() is not None


def accept_all_pending(db: Session) -> int:
    rows = db.query(VideoReduction).filter(VideoReduction.status == PENDING, VideoReduction.folder_id.is_(None)).all()
    for row in rows:
        row.status, row.decided_at = ACCEPTED, utcnow()
    db.commit()
    return len(rows)


def clean_work_files(db: Session) -> int:
    """Delete the reduced files the PC no longer needs: rejected or deleted ones, and those already on every disk"""
    removed = 0
    for row in db.query(VideoReduction).filter(VideoReduction.status.in_((REJECTED, ACCEPTED, DISCARDED))):
        path = work_file(row)
        if path.exists() and (row.status != ACCEPTED or not _originals_left(db, row)):
            path.unlink()
            removed += 1
    return removed


# --- 4. Apply on the disks ---

def _originals_left(db: Session, row: VideoReduction) -> list:
    """(copy, volume) of the original still in use (not set aside) on any disk"""
    return _in_use(db, [row.original_sha256])


def _in_use(db: Session, shas: list) -> list:
    """
    (copy, volume) of these contents on any disk, not set aside. The status is checked here, not in
    SQL: with `status = 'ok'` in the query SQLite walks the status index (almost every copy is 'ok')
    instead of the sha256 one, 0.3 s per call instead of nothing.
    """
    shas = [s for s in shas if s]
    if not shas:
        return []
    return [(copy, volume) for copy, volume in
            db.query(Copy, Volume).join(Volume, Copy.volume_id == Volume.id).filter(Copy.sha256.in_(shas))
            if copy.status == OK and not is_aside(copy.rel_path)]


def _to_trash(db: Session, row: VideoReduction) -> list:
    """(copy, volume) of a video the user chose to delete, in either version, still on a disk"""
    return _in_use(db, [row.original_sha256, row.reduced_sha256])


def overview(db: Session) -> dict:
    """What there is to review, to apply on each disk, and the originals set aside on each disk"""
    roots = connected_roots()
    # Only videos: the photos minimized from a folder are applied with them, but reviewed elsewhere
    rows = (db.query(VideoReduction).filter(VideoReduction.kind == 'video')
            .order_by(VideoReduction.original_size.desc()).all())
    reduced = [row.reduced_sha256 for row in rows if row.reduced_sha256]
    applied = {sha for (sha,) in db.query(Copy.sha256).filter(Copy.sha256.in_(reduced))} if reduced else set()
    to_apply = {}

    def entry_for(volume: Volume) -> dict:
        return to_apply.setdefault(volume.name, {'videos': 0, 'bytes': 0, 'saves': 0, 'trash': 0, 'trash_bytes': 0,
                                                 'connected': volume.serial in roots})

    # One query for every video still to put on a disk or to move to the trash
    accepted = {row.original_sha256: row for row in rows if row.status == ACCEPTED}
    discarded = {sha: row for row in rows if row.status == DISCARDED
                 for sha in (row.original_sha256, row.reduced_sha256) if sha}
    for copy, volume in _in_use(db, [*accepted, *discarded]):
        entry = entry_for(volume)
        if copy.sha256 in accepted:
            entry['videos'] += 1
            entry['bytes'] += copy.size or 0
            entry['saves'] += (copy.size or 0) - (accepted[copy.sha256].reduced_size or 0)
        else:
            entry['trash'] += 1
            entry['trash_bytes'] += copy.size or 0

    def set_aside_in(folder: str) -> dict:
        return {name: {'videos': count, 'bytes': size or 0} for name, count, size in
                db.query(Volume.name, func.count(Copy.id), func.sum(Copy.size))
                .join(Copy, Copy.volume_id == Volume.id)
                .filter(Copy.status == OK, Copy.rel_path.like(f"{folder}/%"))
                .group_by(Volume.name)}

    aside, trash = set_aside_in(ASIDE_ORIGINALS), set_aside_in(ASIDE_TRASH)
    # Those of a project of the PC are put on the disks that had the original too, but reviewed in the project
    rows = [row for row in rows if row.folder_id is None]
    counts = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    # Not yet on any disk and made before the current settings: `reencode` makes them again
    outdated = sum(1 for row in rows if row.status in (PENDING, ACCEPTED)
                   and not (row.encoder or '').endswith(MADE_WITH) and row.reduced_sha256 not in applied)
    connected = {v.name for v in db.query(Volume) if v.serial in roots}
    return {
        'counts': counts,
        'pending': [_row_dict(row, connected) for row in rows if row.status == PENDING],
        'failed': [_row_dict(row, connected) for row in rows if row.status == FAILED],
        'to_apply': to_apply,
        'set_aside': aside,
        'trash': trash,
        'outdated': outdated,
    }


def _row_dict(row: VideoReduction, connected: set) -> dict:
    return {
        'original_sha256': row.original_sha256, 'reduced_sha256': row.reduced_sha256, 'status': row.status,
        'volume': row.volume, 'rel_path': row.rel_path, 'connected': row.volume in connected,
        'original_size': row.original_size, 'reduced_size': row.reduced_size, 'duration': row.duration,
        'width': row.width, 'height': row.height, 'codec': row.codec, 'encoder': row.encoder, 'error': row.error,
    }


def _discarded_in_use(db: Session) -> list:
    """(copy, volume) of the contents the user discarded (from the folder viewer), still in use on a disk"""
    return [(copy, volume) for copy, volume in
            db.query(Copy, Volume).join(Volume, Copy.volume_id == Volume.id).join(Asset, Copy.asset_id == Asset.id)
            .filter(Asset.discarded.is_(True))
            if copy.status == OK and not is_aside(copy.rel_path)]


def pending_work(db: Session, roots: dict, names: Optional[list] = None, only_discarded: Optional[set] = None) -> list:
    """
    (reduction or None, copy, volume) still to do on the connected disks (only `names`, if given): reduced
    videos and photos to put in place of their originals, and deleted or discarded contents to the trash.
    With `only_discarded` (asset ids), just those discarded contents: every other decision is left for later.
    """
    def wanted(volume: Volume) -> bool:
        return volume.serial in roots and (names is None or volume.name in names)

    if only_discarded is not None:
        return [(None, copy, volume) for copy, volume in _discarded_in_use(db)
                if wanted(volume) and copy.asset_id in only_discarded]
    discarded = {asset_id for (asset_id,) in db.query(Asset.id).filter(Asset.discarded.is_(True))}
    work = []
    for row in db.query(VideoReduction).filter(VideoReduction.status.in_((ACCEPTED, DISCARDED))):
        found = _originals_left(db, row) if row.status == ACCEPTED else _to_trash(db, row)
        # A discarded content goes to the trash, in whatever version, instead of being reduced
        work += [(row, copy, volume) for copy, volume in found if wanted(volume) and copy.asset_id not in discarded]
    work += [(None, copy, volume) for copy, volume in _discarded_in_use(db) if wanted(volume)]
    return work


def apply_reductions(db: Session, task=None, names: Optional[list] = None, only_discarded: Optional[set] = None) -> dict:
    """
    On the connected disks (only `names`, if given): put every accepted reduced video or photo in place
    of its original, and move what the user deleted or discarded to `_papelera/` (see pending_work)
    """
    if not _copy_lock.acquire(blocking=False):
        raise CatalogError("Hay una copia en marcha: espera a que termine")
    roots = connected_roots(refresh=True)
    work = pending_work(db, roots, names, only_discarded)
    run_id = start_run(db, 'reducir', sorted({volume.name for _, _, volume in work}), None)
    result = {'replaced': 0, 'saved_bytes': 0, 'trashed': 0, 'trashed_bytes': 0, 'errors': [], 'cancelled': False}
    try:
        for done, (row, copy, volume) in enumerate(work, start=1):
            if task is not None and task.is_cancelled:
                result['cancelled'] = True
                break
            try:
                root = Path(roots[volume.serial])
                if row is None or row.status == DISCARDED:
                    _check_unchanged(copy, root)
                    _move_aside(db, volume.id, root, copy.rel_path, f"{ASIDE_TRASH}/{copy.rel_path}")
                    result['trashed'] += 1
                    result['trashed_bytes'] += copy.size or 0
                else:
                    _replace(db, row, copy, volume, root)
                    result['replaced'] += 1
                    result['saved_bytes'] += (copy.size or 0) - (row.reduced_size or 0)
            except (CopyError, CatalogError, OSError) as e:
                db.rollback()
                result['errors'].append({'path': f"{volume.name}: {copy.rel_path}", 'error': str(e)})
            if task is not None:
                task.set_progress(done, len(work))
        clean_work_files(db)
        outcome = INTERRUPTED if result['cancelled'] else WARNINGS if result['errors'] else RUN_OK
        finish_run(db, run_id, outcome, summary={'replaced': result['replaced'], 'saved': result['saved_bytes'],
                                                 'to_trash': result['trashed'], 'failed': len(result['errors'])})
        result['error_count'] = len(result['errors'])
        result['errors'] = result['errors'][:100]
        return result
    except Exception as e:
        db.rollback()
        finish_run(db, run_id, RUN_ERROR, error=f"{type(e).__name__}: {e}"[:500])
        raise
    finally:
        _copy_lock.release()


def _check_unchanged(copy: Copy, root: Path) -> Path:
    path = root / copy.rel_path
    if not path.is_file() or path.stat().st_size != copy.size:
        raise CopyError("ya no es el archivo que se catalogó: vuelve a escanear el disco")
    return path


def _replace(db: Session, row: VideoReduction, copy: Copy, volume: Volume, root: Path):
    reduced = work_file(row)
    if not reduced.exists():
        raise CopyError("la versión nueva ya no está en el PC: vuelve a hacerla")
    rel_path = copy.rel_path
    path = _check_unchanged(copy, root)
    if row.reduced_size + FREE_SPACE_MARGIN > shutil.disk_usage(root).free:
        raise CopyError(f"no queda espacio libre en «{volume.name}»")
    stat = path.stat()
    asset_id = copy.asset_id
    # A damaged photo replaced by what could be rescued of it is kept with the other damaged files
    aside = ASIDE_DAMAGED if row.kind == 'rescue' else ASIDE_ORIGINALS
    moved_to = _move_aside(db, volume.id, root, rel_path, f"{aside}/{rel_path}")
    try:
        _copy_verified(reduced, path, row.reduced_sha256)
    except (CopyError, OSError):
        _move_aside(db, volume.id, root, moved_to, rel_path)   # the original goes back to its place
        raise
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))   # same date as the original
    now = utcnow()
    db.add(Copy(volume_id=volume.id, asset_id=asset_id, rel_path=rel_path, variant='reducida',
                size=row.reduced_size, mtime_ns=stat.st_mtime_ns, sha256=row.reduced_sha256, status=OK,
                first_seen=now, last_seen=now, verified_at=now))
    db.commit()
