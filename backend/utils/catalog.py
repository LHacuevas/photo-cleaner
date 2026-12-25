"""
Archive catalog: which files live on which disk, identified by content (sha256).

Cataloguing is read-only: nothing is ever written to the catalogued disk. A path that is
no longer found is marked 'falta' (never forgotten), and a file that cannot be read is
marked 'error' with the message, keeping what was known about it before.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid as uuid_lib
from time import monotonic
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

import imagehash
import piexif
from PIL import ImageOps, UnidentifiedImageError
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from config import CATALOG_CACHE_DIR
from database import Asset, Copy, FolderReview, VideoReduction, Volume, utcnow
from utils.filename_dates import date_from_filename
from utils.image_processing import (HEIF_EXTENSIONS, RAW_EXTENSIONS, ImageProcessor, _fit_long_side, _to_8bit_rgb,
                                    open_image)


PHOTO_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tif', '.tiff', '.webp'} | HEIF_EXTENSIONS | RAW_EXTENSIONS
VIDEO_EXTENSIONS = {
    '.mp4', '.mov', '.m4v', '.avi', '.mkv', '.3gp', '.mts', '.m2ts', '.wmv', '.mpg', '.mpeg', '.webm',
}
# System folders and files that say nothing about the photos (compared in lower case)
SKIP_DIRS = {'$recycle.bin', 'system volume information', '.trashes', '.spotlight-v100', '.fseventsd',
             '.temporaryitems'}
SKIP_FILES = {'thumbs.db', 'desktop.ini', '.ds_store'}
# Empty on purpose: markers left by phones and apps (".nomedia" hides a folder from Android's gallery).
# Catalogued like any file, but never reported as empty or as a difference between disks, nor copied.
MARKER_FILES = {'.nomedia', '.escheck.tmp'}
# Where the app moves, on the same disk, what it takes out of the way instead of deleting it:
# recompressed versions replaced by their original, and empty or damaged files replaced or set aside.
# Kept out of comparisons: they were put there on purpose.
ASIDE_VERSIONS, ASIDE_DAMAGED = '_versiones_reducidas', '_dañados'
# Originals replaced by a reduced version the user chose (a recompressed video): kept until they are deleted by hand
ASIDE_ORIGINALS = '_originales_reemplazados'
# Files the user chose to delete: moved here on each disk, and the folder is emptied by hand
ASIDE_TRASH = '_papelera'
ASIDE_DIRS = (ASIDE_VERSIONS, ASIDE_DAMAGED, ASIDE_ORIGINALS, ASIDE_TRASH)
APP_DERIVED_DIRS = {'thumbs', 'web'}

ROLES = ('trabajo', 'backup', 'archivo')
HASH_CHUNK = 1024 * 1024
COMMIT_EVERY = 100          # files read, or seconds, between two savings of a scan
COMMIT_SECONDS = 5
DEFAULT_WORKERS = min(8, os.cpu_count() or 4)

THUMBS_DIR = CATALOG_CACHE_DIR / 'thumbs'
THUMB_SIZE = 300
THUMB_QUALITY = 80

OK, MISSING, ERROR = 'ok', 'falta', 'error'
UNREADABLE_IMAGE = 'No se puede abrir como imagen'
EMPTY_FILE = 'Archivo vacío (0 bytes)'
EMPTY_SHA256 = hashlib.sha256().hexdigest()

# Why a photo does not open (counted by kind during a scan)
ZEROS, UNKNOWN_FORMAT, TRUNCATED, OTHER_DAMAGE = 'a ceros', 'formato no reconocido', 'cortada', 'otro fallo'


def is_marker(rel_path: str) -> bool:
    return rel_path.rpartition('/')[2].lower() in MARKER_FILES


def is_aside(rel_path: str) -> bool:
    return rel_path.partition('/')[0] in ASIDE_DIRS


def is_empty(copy) -> bool:
    """A 0-byte file: usually a copy that never finished, its content is lost on this disk"""
    return copy.size == 0


def is_damaged(copy) -> bool:
    return bool(copy.error) and copy.error.startswith(UNREADABLE_IMAGE)


def is_flagged(copy) -> bool:
    """Readable but useless: empty, or a photo that does not open. Worth recovering from another disk"""
    return copy.status == OK and (is_empty(copy) or is_damaged(copy))


class CatalogError(Exception):
    """A problem to report to the user as is"""


@dataclass
class VolumeInfo:
    root: Path
    serial: str
    label: Optional[str]
    total_bytes: Optional[int]


def volume_info(path: Path, size: bool = True) -> VolumeInfo:
    """Root, serial number and label of the volume holding `path` (and its size, unless not `size`)"""
    root = Path(Path(path).resolve().anchor)
    total = None
    if size:
        try:
            total = shutil.disk_usage(root).total
        except OSError:
            pass

    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes

        serial = wintypes.DWORD()
        label = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(str(root)), label, 261, ctypes.byref(serial), None, None, None, 0
        )
        if not ok:
            raise CatalogError(f"No se puede identificar el volumen de {root} ({ctypes.WinError()})")
        return VolumeInfo(root, f"{serial.value:08X}", label.value or None, total)

    return VolumeInfo(root, f"dev-{os.stat(root).st_dev}", None, total)


# Walks from the disk of a drive letter up its USB device to the root hub port it hangs from.
# The ACPI name of that port says the speed it was connected at: HSxx = USB 2.0 (High-Speed),
# SSxx = USB 3 (SuperSpeed). Behind a hub, the first ancestor on a root port tells the same.
_USB_PORT_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$disk = Get-Partition -DriveLetter '__LETTER__' | Get-Disk
if ($disk.BusType -ne 'USB') { 'nousb'; exit }
$id = ($disk.Path -replace '^\\\\\?\\', '' -replace '#\{[^}]+\}$', '') -replace '#', '\'
for ($i = 0; $i -lt 6 -and $id; $i++) {
    $paths = (Get-PnpDeviceProperty -InstanceId $id -KeyName DEVPKEY_Device_LocationPaths -ErrorAction SilentlyContinue).Data
    foreach ($p in $paths) { if ($p -match 'ACPI\((HS|SS)[0-9A-F]*\)$') { $Matches[1]; exit } }
    $id = (Get-PnpDeviceProperty -InstanceId $id -KeyName DEVPKEY_Device_Parent -ErrorAction SilentlyContinue).Data
}
'unknown'
"""


def usb_link(root: Path) -> Optional[str]:
    """
    'usb2' or 'usb3': the speed a USB disk is connected at right now (Windows only). None when
    the disk is not USB or it cannot be told. A USB 3 disk on a USB 2.0 cable reads ~40 MB/s.
    """
    letter = str(root)[:1]
    if sys.platform != 'win32' or not letter.isalpha():
        return None
    try:
        output = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command',
             _USB_PORT_SCRIPT.replace('__LETTER__', letter.upper())],
            capture_output=True, text=True, timeout=30,
        ).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    return {'HS': 'usb2', 'SS': 'usb3'}.get(output[-1] if output else '')


def file_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in PHOTO_EXTENSIONS:
        return 'photo'
    if ext in VIDEO_EXTENSIONS:
        return 'video'
    return 'other'


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _date_offset(path: Path) -> Optional[str]:
    try:
        exif = ImageProcessor._load_exif_dict(path)
    except Exception:
        return None
    value = (exif or {}).get('Exif', {}).get(piexif.ExifIFD.OffsetTimeOriginal)
    if isinstance(value, bytes):
        value = value.decode('ascii', errors='ignore').strip('\x00 ')
    return value or None


def thumb_path(sha256: str) -> Path:
    """Thumbnail of a catalogued photo in the central cache (by content, so shared by all its copies)"""
    return THUMBS_DIR / sha256[:2] / f"{sha256}.jpg"


def _preview(path: Path, sha256: str) -> dict:
    """
    Decode the photo once, at reduced size (JPEG decodes at 1/2..1/8 scale), save its upright
    thumbnail in the central cache and hash that thumbnail. Decoding the full 12+ MP picture
    only to shrink it to 32x32 for the hashes was most of the scan time.
    """
    with open_image(path) as img:
        img.draft('RGB', (THUMB_SIZE, THUMB_SIZE))
        upright = ImageOps.exif_transpose(img)
        upright.thumbnail((THUMB_SIZE, THUMB_SIZE))
        small = _to_8bit_rgb(upright)

    target = thumb_path(sha256)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f"{target.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
        small.save(temp, 'JPEG', quality=THUMB_QUALITY)
        os.replace(temp, target)
    return {'phash': str(imagehash.phash(small)), 'dhash': str(imagehash.dhash(small))}


VIDEO_THUMB_TIMEOUT = 60
VIDEO_THUMB_SEEK = ('1', '0')  # a frame 1 s in (the first is often black); 0 for shorter clips


def video_thumbnail(path: Path, sha256: str) -> bool:
    """
    Thumbnail of a video in the central cache: one frame, extracted by FFmpeg (which seeks to it,
    so only a little of the file is read, and applies the video's rotation). Best effort: a video
    FFmpeg cannot read just has no thumbnail, it is not flagged as damaged.
    """
    target = thumb_path(sha256)
    if target.exists():
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.stem}.{os.getpid()}.{threading.get_ident()}.tmp.jpg")
    try:
        for seek in VIDEO_THUMB_SEEK:
            try:
                subprocess.run(
                    [ImageProcessor.get_ffmpeg_path(), '-nostdin', '-loglevel', 'error', '-ss', seek,
                     '-i', str(path), '-frames:v', '1',
                     '-vf', _fit_long_side(THUMB_SIZE),
                     '-q:v', '5', '-y', str(temp)],
                    capture_output=True, stdin=subprocess.DEVNULL, timeout=VIDEO_THUMB_TIMEOUT,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            except (OSError, subprocess.SubprocessError):
                return False
            if temp.exists() and temp.stat().st_size > 0:
                os.replace(temp, target)
                return True
        return False
    finally:
        temp.unlink(missing_ok=True)


_video_thumb_failed: set = set()


def ensure_video_thumbnail(db: Session, sha256: str) -> bool:
    """
    Make the thumbnail of a video catalogued before videos got one, from any connected disk that
    has it. A video FFmpeg could not read is not tried again until the server restarts.
    """
    if thumb_path(sha256).exists():
        return True
    if sha256 in _video_thumb_failed:
        return False
    roots = connected_roots()
    # By the file's own hash: a reduced video belongs to its original's asset
    copies = (db.query(Copy, Volume).join(Volume, Copy.volume_id == Volume.id)
              .join(Asset, Copy.asset_id == Asset.id)
              .filter(Copy.sha256 == sha256, Copy.status == OK, Asset.kind == 'video'))
    for copy, volume in copies:
        root = roots.get(volume.serial)
        if root is not None and (Path(root) / copy.rel_path).is_file():
            if video_thumbnail(Path(root) / copy.rel_path, sha256):
                return True
            _video_thumb_failed.add(sha256)
            return False
    return False  # no disk with it is connected: maybe later


def _image_problem(path: Path, error: Exception) -> tuple[str, str]:
    """(kind, detail) of why a photo does not open"""
    try:
        with open(path, 'rb') as f:
            head = f.read(64 * 1024)
        if head and not head.strip(b'\x00'):
            return ZEROS, 'el principio del archivo son todo ceros (copia que no se completó)'
    except OSError:
        pass
    if isinstance(error, UnidentifiedImageError):
        return UNKNOWN_FORMAT, 'formato no reconocido'
    text = str(error)
    if 'truncated' in text.lower() or 'premature end' in text.lower():
        return TRUNCATED, f'imagen cortada ({text})'
    return OTHER_DAMAGE, f'{type(error).__name__}: {text}'[:300]


def photo_metadata(path: Path, sha256: str) -> dict:
    """
    Dimensions, EXIF, time zone offset, perceptual hashes and thumbnail. A photo that does not
    open comes back with readable=False and why (`problem`, `problem_kind`), never as a log line.
    """
    try:
        preview = _preview(path, sha256)
    except Exception as e:
        kind, detail = _image_problem(path, e)
        # A cut photo may still keep its EXIF date and camera: they help to find the good copy
        exif = ImageProcessor.extract_exif(path) if kind in (TRUNCATED, OTHER_DAMAGE) else {}
        return {'readable': False, 'problem_kind': kind, 'problem': detail, **{
            key: exif.get(key) for key in ('date_taken', 'camera_make', 'camera_model', 'lens_model',
                                           'gps_latitude', 'gps_longitude', 'gps_altitude')}}

    info = ImageProcessor.get_image_info(path)
    exif = ImageProcessor.extract_exif(path)
    return {
        'readable': True,
        'format': info and info['format'],
        'width': info and info['width'],
        'height': info and info['height'],
        'date_taken': exif.get('date_taken'),
        'date_offset': _date_offset(path) if exif else None,
        'camera_make': exif.get('camera_make'),
        'camera_model': exif.get('camera_model'),
        'lens_model': exif.get('lens_model'),
        'gps_latitude': exif.get('gps_latitude'),
        'gps_longitude': exif.get('gps_longitude'),
        'gps_altitude': exif.get('gps_altitude'),
        'phash': preview.get('phash'),
        'dhash': preview.get('dhash'),
    }


@dataclass
class FileEntry:
    path: Path
    rel_path: str
    size: int
    mtime_ns: int


def walk_files(start: Path, root: Path, unreadable_dirs: list) -> list[FileEntry]:
    """Every file under `start` (rel_path relative to the volume `root`), skipping system folders"""
    entries = []

    def onerror(error: OSError):
        unreadable_dirs.append(f"{error.filename}: {error.strerror}")

    for dirpath, dirnames, filenames in os.walk(start, onerror=onerror):
        skip = set(SKIP_DIRS)
        lower_names = {d.lower() for d in dirnames}
        if 'preferite' in lower_names or Path(dirpath).name.lower() == 'cancellate':
            # Photo Cleaner working folders: thumbs/ and web/ are derived from the photos beside them.
            # (cancellate/ holds originals and preferite/ exact copies: both are catalogued.)
            skip |= APP_DERIVED_DIRS
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in skip)
        for name in sorted(filenames):
            if name.lower() in SKIP_FILES or name.startswith('._'):
                continue
            path = Path(dirpath) / name
            try:
                stat = path.stat()
            except OSError as e:
                unreadable_dirs.append(f"{path}: {e.strerror}")
                continue
            entries.append(FileEntry(path, path.relative_to(root).as_posix(), stat.st_size, stat.st_mtime_ns))
    return entries


def analyze_file(entry: FileEntry) -> dict:
    """Hash (and for photos, metadata) of one file; runs in worker threads"""
    try:
        data = {'sha256': sha256_file(entry.path), 'kind': file_kind(entry.path)}
    except OSError as e:
        return {'error': f"{type(e).__name__}: {e.strerror or e}"}
    if data['sha256'] == EMPTY_SHA256:
        data['empty'] = True  # nothing to open: it is not a damaged photo, it has no content at all
    elif data['kind'] == 'photo':
        try:
            data['meta'] = photo_metadata(entry.path, data['sha256'])
        except Exception as e:  # metadata is a bonus: the hash already identifies the file
            data['meta'] = {'readable': False, 'problem_kind': OTHER_DAMAGE,
                            'problem': f'{type(e).__name__}: {e}'[:300]}
    elif data['kind'] == 'video':
        video_thumbnail(entry.path, data['sha256'])
        data['meta'] = {}
    meta = data.get('meta')
    if meta is not None and not meta.get('date_taken'):
        # No EXIF date (WhatsApp removes it; videos are not read): the one in the file name, if any
        meta['date_taken'] = date_from_filename(entry.path.name, entry.mtime_ns / 1e9)
    return data


# --- Volumes ---

def find_volume(db: Session, name: str) -> Volume:
    volume = db.query(Volume).filter(Volume.name == name).first()
    if not volume:
        known = ', '.join(v.name for v in db.query(Volume).order_by(Volume.name)) or 'ninguno'
        raise CatalogError(f"No hay ningún disco llamado «{name}». Discos registrados: {known}")
    return volume


def register_volume(db: Session, info: VolumeInfo, name: Optional[str] = None,
                    role: Optional[str] = None) -> Volume:
    """The catalogued volume with this serial, registering it (a name is then required)"""
    if role is not None and role not in ROLES:
        raise CatalogError(f"Rol desconocido: {role} (puede ser {', '.join(ROLES)})")

    volume = db.query(Volume).filter(Volume.serial == info.serial).first()
    if name:
        other = db.query(Volume).filter(Volume.name == name, Volume.serial != info.serial).first()
        if other:
            raise CatalogError(f"Ya hay otro disco llamado «{name}» (serie {other.serial})")

    if volume is None:
        if not name:
            raise CatalogError(
                f"El disco {info.root} (serie {info.serial}, etiqueta «{info.label or ''}») no está "
                "registrado: dale un nombre con --nombre, por ejemplo --nombre \"WD 4TB azul\""
            )
        volume = Volume(serial=info.serial, name=name, role=role or 'archivo')
        db.add(volume)
    else:
        if name:
            volume.name = name
        if role:
            volume.role = role

    volume.label = info.label
    volume.total_bytes = info.total_bytes
    volume.last_seen = utcnow()
    db.flush()
    return volume


# --- Scan ---

@dataclass
class ScanResult:
    volume: str
    root: str
    files: int = 0
    unchanged: int = 0
    new: int = 0
    changed: int = 0          # same path, different content than last time
    errors: int = 0           # files that could not be read
    empty: int = 0            # 0-byte files
    damaged_images: int = 0   # readable files that do not open as images
    damage_kinds: Counter = field(default_factory=Counter)
    problems: list = field(default_factory=list)  # (rel_path, size, what is wrong) of the files read
    missing: int = 0          # catalogued under the scanned folder, no longer there
    moved: int = 0            # recognised at a new path without reading them again
    new_assets: int = 0
    bytes_hashed: int = 0
    unreadable_dirs: list = field(default_factory=list)


# done, total, bytes done, bytes total, result so far (for its problem counters)
Progress = Callable[[int, int, int, int, 'ScanResult'], None]


def _is_under(rel_path: str, prefix: str) -> bool:
    return not prefix or rel_path == prefix or rel_path.startswith(prefix + '/')


def _get_or_create_asset(db: Session, cache: dict, data: dict, size: int, result: ScanResult) -> int:
    sha = data['sha256']
    meta = data.get('meta') or {}
    asset_id = cache.get(sha)
    if asset_id is not None:
        if meta.get('phash'):
            # Re-read to make its thumbnail: keep the hashes consistent with that thumbnail
            asset = db.get(Asset, asset_id)
            asset.phash, asset.dhash = meta['phash'], meta['dhash']
        return asset_id

    asset = Asset(uuid=str(uuid_lib.uuid4()), sha256=sha, size=size, kind=data['kind'])
    for key in ('format', 'width', 'height', 'date_taken', 'date_offset', 'camera_make', 'camera_model',
                'lens_model', 'gps_latitude', 'gps_longitude', 'gps_altitude', 'phash', 'dhash'):
        setattr(asset, key, meta.get(key))
    db.add(asset)
    db.flush()
    cache[sha] = asset.id
    result.new_assets += 1
    return asset.id


def reduced_assets(db: Session) -> dict:
    """{sha256 of an accepted reduced video: id of the original's asset}: a reduced file is a variant of it"""
    return dict(
        db.query(VideoReduction.reduced_sha256, Asset.id)
        .join(Asset, Asset.sha256 == VideoReduction.original_sha256)
        .filter(VideoReduction.status == 'accepted', VideoReduction.reduced_sha256.isnot(None))
    )


def _record(db: Session, volume: Volume, copy: Optional[Copy], entry: FileEntry, data: dict,
            seen_at: datetime, asset_cache: dict, result: ScanResult, reduced: frozenset = frozenset()) -> Copy:
    if copy is None:
        copy = Copy(volume_id=volume.id, rel_path=entry.rel_path, variant='original', first_seen=seen_at)
        db.add(copy)
        result.new += 1

    copy.size = entry.size
    copy.mtime_ns = entry.mtime_ns
    copy.last_seen = seen_at

    if 'error' in data:
        # Keep the previous hash and asset: they say what this file was while it could be read
        copy.status = ERROR
        copy.error = data['error']
        result.errors += 1
        result.problems.append((entry.rel_path, entry.size, copy.error))
        return copy

    if copy.sha256 and copy.sha256 != data['sha256']:
        result.changed += 1
    copy.asset_id = _get_or_create_asset(db, asset_cache, data, entry.size, result)
    copy.variant = 'reducida' if data['sha256'] in reduced else 'original'
    copy.sha256 = data['sha256']
    copy.status = OK
    copy.verified_at = utcnow()
    copy.error = None
    if data.get('empty') and not is_marker(entry.rel_path):
        copy.error = EMPTY_FILE
        result.empty += 1
    elif data['kind'] == 'photo' and not data['meta'].get('readable'):
        copy.error = f"{UNREADABLE_IMAGE}: {data['meta'].get('problem', 'motivo desconocido')}"
        result.damaged_images += 1
        result.damage_kinds[data['meta'].get('problem_kind', OTHER_DAMAGE)] += 1
    if copy.error:
        result.problems.append((entry.rel_path, entry.size, copy.error))
    return copy


def _move_key(name: str, size: Optional[int], mtime_ns: Optional[int]) -> tuple:
    return (name.lower(), size, mtime_ns)


def _moved_candidates(copies: list, found: set) -> dict:
    """Readable catalogued files not found at their path in this scan, by (name, size, mtime)"""
    candidates = {}
    for copy in copies:
        if copy.status == OK and copy.sha256 and copy.rel_path not in found:
            key = _move_key(PurePosixPath(copy.rel_path).name, copy.size, copy.mtime_ns)
            candidates.setdefault(key, []).append(copy)
    return candidates


def _claim_moved(candidates: dict, entry: FileEntry, root: Path, prefix: str) -> Optional[Copy]:
    """
    The catalogued copy this new path was moved from: same name, size and modification time,
    and nothing left at its old path. Moving a file within a disk keeps its bytes and its
    modification time, so its known hash still holds and it does not have to be read again.
    """
    options = candidates.get(_move_key(entry.path.name, entry.size, entry.mtime_ns))
    while options:
        copy = options.pop()
        # Inside the scanned folder, "not found" is already known; outside it, look at the disk
        if _is_under(copy.rel_path, prefix) or not (root / copy.rel_path).exists():
            return copy
    return None


def scan(db: Session, path: Path, name: Optional[str] = None, role: Optional[str] = None,
         workers: int = DEFAULT_WORKERS, progress: Optional[Progress] = None) -> ScanResult:
    """
    Catalogue every file under `path` (a whole disk or one of its folders). Files already
    catalogued with the same size and modification time are not read again, so an
    interrupted scan resumes where it stopped.
    """
    start = Path(path).resolve()
    if not start.is_dir():
        raise CatalogError(f"No existe la carpeta {start}")

    info = volume_info(start)
    volume = register_volume(db, info, name, role)
    db.commit()

    prefix = start.relative_to(info.root).as_posix()
    prefix = '' if prefix == '.' else prefix
    result = ScanResult(volume=volume.name, root=str(start))
    seen_at = utcnow()

    entries = walk_files(start, info.root, result.unreadable_dirs)
    result.files = len(entries)

    all_copies = db.query(Copy).filter(Copy.volume_id == volume.id).all()
    existing = {c.rel_path: c for c in all_copies if _is_under(c.rel_path, prefix)}
    asset_cache = dict(db.query(Asset.sha256, Asset.id).all())
    reduced = reduced_assets(db)
    asset_cache.update(reduced)   # a reduced video found on a disk is the same video as its original
    reduced = frozenset(reduced)
    photo_shas = {sha for (sha,) in db.query(Asset.sha256).filter(Asset.kind == 'photo')}
    found = {e.rel_path for e in entries}
    moved_from = _moved_candidates(all_copies, found)

    def needs_reading(copy: Copy) -> bool:
        # Flagged files are read again every time: a failure may have been a passing disk hiccup,
        # and every scan's report must list them. They are few, and empty ones cost nothing.
        if copy.error:
            return True
        return copy.sha256 in photo_shas and not thumb_path(copy.sha256).exists()

    pending = []
    for entry in entries:
        copy = existing.get(entry.rel_path)
        if copy is None:
            copy = _claim_moved(moved_from, entry, info.root, prefix)
            if copy is not None:
                existing.pop(copy.rel_path, None)
                copy.rel_path = entry.rel_path
                existing[entry.rel_path] = copy
                result.moved += 1
        if (copy is not None and copy.status == OK and copy.sha256
                and copy.size == entry.size and copy.mtime_ns == entry.mtime_ns
                and not needs_reading(copy)):
            copy.last_seen = seen_at
            result.unchanged += 1
        else:
            pending.append(entry)
    db.commit()

    total_bytes = sum(e.size for e in pending)
    if progress:
        progress(0, len(pending), 0, total_bytes, result)

    unsaved, saved_at = [], time.monotonic()

    def save():
        # The first write locks the database for the app until the commit: files are read before, never between
        for read, data in unsaved:
            _record(db, volume, existing.get(read.rel_path), read, data, seen_at, asset_cache, result, reduced)
        db.commit()
        unsaved.clear()

    # Not a `with` block: on Ctrl+C the queued files must be dropped, not read to the end
    pool = ThreadPoolExecutor(max_workers=max(1, workers))
    try:
        futures = {pool.submit(analyze_file, entry): entry for entry in pending}
        for done, future in enumerate(as_completed(futures), start=1):
            entry = futures[future]
            unsaved.append((entry, future.result()))
            result.bytes_hashed += entry.size
            if len(unsaved) >= COMMIT_EVERY or time.monotonic() - saved_at >= COMMIT_SECONDS:
                save()
                saved_at = time.monotonic()
            if progress:  # every file: the progress line decides how often to redraw
                progress(done, len(pending), result.bytes_hashed, total_bytes, result)
        save()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    # Only after a complete pass: whatever was not found under the scanned folder is gone
    for rel_path, copy in existing.items():
        if rel_path not in found and copy.status != MISSING:
            copy.status = MISSING
            result.missing += 1

    volume.last_scanned = utcnow()
    db.commit()
    return result


# --- Compare ---

@dataclass
class CompareRow:
    situation: str      # solo_en_A | solo_en_B | ilegible | vacío | imagen_dañada
    volume: str
    rel_path: str
    kind: Optional[str]
    size: Optional[int]
    date_taken: Optional[datetime]
    note: str = ''


@dataclass
class Comparison:
    name_a: str
    name_b: str
    files_a: int = 0
    files_b: int = 0
    bytes_a: int = 0
    bytes_b: int = 0
    common: int = 0               # distinct contents present on both
    only_a: int = 0
    only_b: int = 0
    unreadable: int = 0
    empty: int = 0                # 0-byte files
    damaged_images: int = 0
    missing: int = 0              # catalogued but no longer found at the last scan
    duplicates_a: int = 0         # extra copies of the same content inside A
    duplicates_b: int = 0
    rows: list = field(default_factory=list)

    @property
    def identical(self) -> bool:
        return not (self.only_a or self.only_b or self.unreadable or self.empty or self.damaged_images
                    or self.missing)


def _strip_prefix(rel_path: str, prefix: str) -> str:
    return rel_path[len(prefix) + 1:] if prefix else rel_path


def _load_side(db: Session, volume: Volume, prefix: str):
    rows = (
        db.query(Copy, Asset)
        .outerjoin(Asset, Copy.asset_id == Asset.id)
        .filter(Copy.volume_id == volume.id)
        .all()
    )
    return [(c, a) for c, a in rows if _is_under(c.rel_path, prefix) and not is_marker(c.rel_path)]


def _recovery_note(relative: str, other_volume: Volume, other_path: dict, other_name: dict) -> str:
    """Where the other disk has a good file to replace an empty or damaged one"""
    same = other_path.get(relative.lower())
    if same is not None and not is_flagged(same):
        return f"en {other_volume.name} está bien, en la misma ruta"
    candidates = other_name.get(PurePosixPath(relative).name.lower(), [])
    if candidates:
        more = f" (y {len(candidates) - 1} más)" if len(candidates) > 1 else ""
        return (f"en {other_volume.name} hay un archivo bueno con el mismo nombre: "
                f"{candidates[0].rel_path}{more}; comprueba que es la misma foto")
    return f"en {other_volume.name} no hay una copia buena con esa ruta ni ese nombre"


def compare(db: Session, name_a: str, name_b: str, prefix_a: str = '', prefix_b: str = '') -> Comparison:
    """
    Compare the contents of two catalogued disks (or a folder of each) by sha256: what is
    only on one of them, and what could not be read. Paths are only used as hints.
    """
    volume_a, volume_b = find_volume(db, name_a), find_volume(db, name_b)
    if volume_a.id == volume_b.id and prefix_a == prefix_b:
        raise CatalogError("Estás comparando un disco consigo mismo")
    prefix_a, prefix_b = prefix_a.strip('/'), prefix_b.strip('/')
    result = Comparison(volume_a.name, volume_b.name)

    sides = {}
    for label, volume, prefix in (('A', volume_a, prefix_a), ('B', volume_b, prefix_b)):
        by_sha, by_path, by_photo, by_name, present, flagged = {}, {}, {}, {}, [], []
        for copy, asset in _load_side(db, volume, prefix):
            relative = _strip_prefix(copy.rel_path, prefix)
            if copy.status == MISSING:
                result.missing += 1
                continue
            if copy.status == ERROR:
                result.unreadable += 1
                result.rows.append(CompareRow('ilegible', volume.name, copy.rel_path, asset and asset.kind,
                                              copy.size, asset and asset.date_taken, copy.error or ''))
                continue
            if is_empty(copy):
                # All empty files share one (empty) content: they must not count as copies of anything
                result.empty += 1
                flagged.append(('vacío', copy, asset, relative))
                continue
            present.append((copy, asset, relative))
            by_sha.setdefault(copy.sha256, []).append(copy)
            by_path[relative.lower()] = copy
            if asset.phash and asset.date_taken:
                by_photo.setdefault((asset.phash, asset.date_taken), copy)
            if is_damaged(copy):
                result.damaged_images += 1
                flagged.append(('imagen_dañada', copy, asset, relative))
            else:
                by_name.setdefault(PurePosixPath(relative).name.lower(), []).append(copy)
        sides[label] = (volume, present, by_sha, by_path, by_photo, by_name, flagged)

        files = len(present)
        size = sum(c.size or 0 for c, _, _ in present)
        duplicates = sum(len(copies) - 1 for copies in by_sha.values())
        if label == 'A':
            result.files_a, result.bytes_a, result.duplicates_a = files, size, duplicates
        else:
            result.files_b, result.bytes_b, result.duplicates_b = files, size, duplicates

    result.common = len(sides['A'][2].keys() & sides['B'][2].keys())

    for label, other_label in (('A', 'B'), ('B', 'A')):
        volume, present, by_sha, _, _, _, flagged = sides[label]
        other_volume, _, other_sha, other_path, other_photo, other_name, _ = sides[other_label]
        for situation, copy, asset, relative in flagged:
            note = _recovery_note(relative, other_volume, other_path, other_name)
            if situation == 'imagen_dañada':
                note = f"{copy.error}; {note}"
            result.rows.append(CompareRow(situation, volume.name, copy.rel_path, asset and asset.kind,
                                          copy.size, asset and asset.date_taken, note))
        for copy, asset, relative in present:
            if copy.sha256 in other_sha:
                continue
            notes = []
            same_path = other_path.get(relative.lower())
            if same_path is not None:
                notes.append(f"en {other_volume.name} hay un archivo con la misma ruta pero contenido distinto")
            similar = asset.phash and asset.date_taken and other_photo.get((asset.phash, asset.date_taken))
            if similar is not None and similar is not same_path:
                notes.append(f"en {other_volume.name} hay una versión de la misma foto: {similar.rel_path}")
            elif similar is not None:
                notes.append("parece la misma foto con otra calidad o metadatos")
            result.rows.append(CompareRow(f'solo_en_{label}', volume.name, copy.rel_path, asset.kind,
                                          copy.size, asset.date_taken, '; '.join(notes)))
            if label == 'A':
                result.only_a += 1
            else:
                result.only_b += 1

    order = {'ilegible': 0, 'vacío': 1, 'imagen_dañada': 2, 'solo_en_A': 3, 'solo_en_B': 4}
    result.rows.sort(key=lambda r: (order.get(r.situation, 9), r.rel_path.lower()))
    return result


# --- Coverage ---

MEDIA_KINDS = ('photo', 'video')
FILE_KINDS = ('photo', 'video', 'other')
UNREADABLE_LABEL = 'ilegible'
GONE_LABEL = 'falta'
EMPTY_LABEL, DAMAGED_LABEL = 'vacío', 'dañada'


@dataclass
class CoverageRow:
    """A content that is not readable on every disk considered"""
    kind: str
    size: Optional[int]
    date_taken: Optional[datetime]
    readable_on: int
    places: dict            # volume name -> rel_path, "ilegible: rel_path", "falta: rel_path" or ''
    note: str = ''


@dataclass
class FlaggedFile:
    """An empty file or a photo that does not open: nothing to copy, something to recover"""
    volume: str
    rel_path: str
    problem: str            # vacío | dañada
    note: str


@dataclass
class Coverage:
    volumes: list                                       # names, in order
    total: int = 0
    total_bytes: int = 0
    by_count: dict = field(default_factory=dict)        # readable on N disks -> [contents, bytes]
    missing: dict = field(default_factory=dict)         # volume -> [contents it lacks, bytes]
    unreadable: dict = field(default_factory=dict)      # volume -> contents whose copies there are all unreadable
    gone: dict = field(default_factory=dict)            # volume -> contents whose copies there all disappeared
    flagged: dict = field(default_factory=dict)         # volume -> empty files and photos that do not open
    rows: list = field(default_factory=list)
    flagged_files: list = field(default_factory=list)
    unfinished: list = field(default_factory=list)      # disks whose scan never got to the end

    @property
    def complete(self) -> bool:
        return self.total == self.by_count.get(len(self.volumes), [0])[0]


def default_backup_volumes(db: Session) -> list:
    """Every catalogued disk except the PC working drive(s)"""
    return [v.name for v in db.query(Volume).filter(Volume.role != 'trabajo').order_by(Volume.name)]


def coverage(db: Session, names: Optional[list] = None, kinds: Optional[tuple] = MEDIA_KINDS) -> Coverage:
    """
    On how many of the given disks (default: all but the PC) each content is readable, and
    what each disk lacks. Contents are compared by sha256, whatever folder they are in.
    Empty files and photos that do not open are left out (copying them elsewhere would only
    spread the damage) and listed apart, with a hint of where a good copy may be.
    """
    names = names or default_backup_volumes(db)
    if not names:
        raise CatalogError("No hay discos catalogados (o solo el del PC)")
    if len(set(names)) != len(names):
        raise CatalogError("Hay discos repetidos en la lista")
    volumes = [find_volume(db, name) for name in names]
    by_id = {v.id: v.name for v in volumes}
    result = Coverage(volumes=[v.name for v in volumes],
                      unfinished=[v.name for v in volumes if v.last_scanned is None])
    for name in result.volumes:
        result.missing[name] = [0, 0]
        result.unreadable[name] = result.gone[name] = result.flagged[name] = 0

    query = (
        db.query(Copy.volume_id, Copy.rel_path, Copy.status, Copy.size, Copy.error,
                 Asset.id, Asset.sha256, Asset.kind, Asset.size, Asset.date_taken, Asset.phash)
        .join(Asset, Copy.asset_id == Asset.id)
        .filter(Copy.volume_id.in_(by_id))
    )
    if kinds:
        query = query.filter(Asset.kind.in_(kinds))
    query = query.filter(Asset.discarded.is_(False))   # on its way to the trash: no disk should have it

    rank = {OK: 0, ERROR: 1, MISSING: 2}
    assets = {}       # asset id -> (kind, size, date, phash)
    best = {}         # asset id -> {volume name: (status, rel_path)}, the best copy on each disk
    versions = {}     # volume name -> {(phash, date): rel_path} of good photos, to recognise recompressions
    good_names = {}   # file name (lower case) -> [(volume, rel_path)] of good copies, to suggest recoveries
    flagged = []
    for (volume_id, rel_path, status, copy_size, error, asset_id, sha256, kind, size, date_taken,
         phash) in query:
        volume = by_id[volume_id]
        if is_marker(rel_path) or is_aside(rel_path):   # set aside: no longer part of the disk
            continue
        if status == OK and (sha256 == EMPTY_SHA256 or copy_size == 0):
            flagged.append((volume, rel_path, EMPTY_LABEL))
            continue
        if status == OK and error and error.startswith(UNREADABLE_IMAGE):
            flagged.append((volume, rel_path, DAMAGED_LABEL))
            continue
        assets[asset_id] = (kind, size, date_taken, phash)
        places = best.setdefault(asset_id, {})
        current = places.get(volume)
        if current is None or rank[status] < rank[current[0]]:
            places[volume] = (status, rel_path)
        if status == OK:
            good_names.setdefault(PurePosixPath(rel_path).name.lower(), []).append((volume, rel_path))
            if phash and date_taken:
                versions.setdefault(volume, {}).setdefault((phash, date_taken), rel_path)

    for asset_id, (kind, size, date_taken, phash) in assets.items():
        places = best[asset_id]
        readable = [name for name in result.volumes if places.get(name, (None,))[0] == OK]
        count = result.by_count.setdefault(len(readable), [0, 0])
        count[0] += 1
        count[1] += size or 0
        result.total += 1
        result.total_bytes += size or 0
        if len(readable) == len(result.volumes):
            continue

        row_places, notes = {}, []
        for name in result.volumes:
            status, rel_path = places.get(name, (None, ''))
            if status == OK:
                row_places[name] = rel_path
                continue
            if readable:  # something `sincronizar` could copy here
                result.missing[name][0] += 1
                result.missing[name][1] += size or 0
            if status == ERROR:
                result.unreadable[name] += 1
                row_places[name] = f"{UNREADABLE_LABEL}: {rel_path}"
            elif status == MISSING:
                result.gone[name] += 1
                row_places[name] = f"{GONE_LABEL}: {rel_path}"
            else:
                row_places[name] = ''
                similar = phash and date_taken and versions.get(name, {}).get((phash, date_taken))
                if similar:
                    notes.append(f"en {name} hay una versión de la misma foto: {similar}")
        if not readable:
            notes.insert(0, "¡sin ninguna copia legible!")
        result.rows.append(CoverageRow(kind, size, date_taken, len(readable), row_places, '; '.join(notes)))

    for volume, rel_path, problem in flagged:
        result.flagged[volume] += 1
        elsewhere = [(v, p) for v, p in good_names.get(PurePosixPath(rel_path).name.lower(), []) if v != volume]
        if elsewhere:
            more = f" (y {len(elsewhere) - 1} más)" if len(elsewhere) > 1 else ""
            note = (f"en {elsewhere[0][0]} hay un archivo bueno con el mismo nombre: {elsewhere[0][1]}{more}; "
                    "comprueba que es la misma foto")
        else:
            note = "ningún otro disco tiene un archivo bueno con ese nombre"
        result.flagged_files.append(FlaggedFile(volume, rel_path, problem, note))

    result.rows.sort(key=lambda r: (r.readable_on, r.date_taken or datetime.max,
                                    min((p for p in r.places.values() if p), default='')))
    result.flagged_files.sort(key=lambda f: (f.volume, f.rel_path.lower()))
    return result


# --- Status ---

@dataclass
class VolumeStatus:
    name: str
    role: str
    serial: str
    label: Optional[str]
    last_scanned: Optional[datetime]
    files: int
    bytes: int
    errors: int
    missing: int
    flagged: int = 0     # readable but empty, or photos that do not open


@dataclass
class CatalogStatus:
    volumes: list
    assets_by_kind: dict
    single_volume: dict      # kind -> assets whose readable copies are all on one disk
    no_copy: dict            # kind -> assets with no readable copy left


def volume_statuses(db: Session) -> list:
    """Every disk with its files by status, its space and its empty or damaged files (two passes over the copies)"""
    counts = {}   # volume id -> {status: (files, bytes)}
    for volume_id, copy_status, files, size in (
            db.query(Copy.volume_id, Copy.status, func.count(Copy.id), func.coalesce(func.sum(Copy.size), 0))
            .group_by(Copy.volume_id, Copy.status)):
        counts.setdefault(volume_id, {})[copy_status] = (files, size)
    flagged = Counter(
        volume_id for volume_id, rel_path in
        db.query(Copy.volume_id, Copy.rel_path).filter(
            Copy.status == OK, (Copy.size == 0) | Copy.error.like(f"{UNREADABLE_IMAGE}%"))
        if not is_marker(rel_path)
    )
    volumes = []
    for volume in db.query(Volume).order_by(Volume.name):
        by_status = counts.get(volume.id, {})
        files, size = by_status.get(OK, (0, 0))
        volumes.append(VolumeStatus(volume.name, volume.role, volume.serial, volume.label, volume.last_scanned,
                                    files, size, by_status.get(ERROR, (0, 0))[0], by_status.get(MISSING, (0, 0))[0],
                                    flagged[volume.id]))
    return volumes


def status(db: Session) -> CatalogStatus:
    volumes = volume_statuses(db)

    assets_by_kind = dict(db.query(Asset.kind, func.count(Asset.id)).group_by(Asset.kind))

    readable_volumes = (
        db.query(Copy.asset_id, func.count(func.distinct(Copy.volume_id)).label('n'))
        .filter(Copy.status == OK, Copy.asset_id.isnot(None))
        .group_by(Copy.asset_id)
        .subquery()
    )
    single = dict(
        db.query(Asset.kind, func.count(Asset.id))
        .join(readable_volumes, readable_volumes.c.asset_id == Asset.id)
        .filter(readable_volumes.c.n == 1, Asset.sha256 != EMPTY_SHA256)
        .group_by(Asset.kind)
    )
    none = dict(
        db.query(Asset.kind, func.count(Asset.id))
        .outerjoin(readable_volumes, readable_volumes.c.asset_id == Asset.id)
        .filter(readable_volumes.c.asset_id.is_(None), Asset.sha256 != EMPTY_SHA256)
        .group_by(Asset.kind)
    )
    return CatalogStatus(volumes, assets_by_kind, single, none)


def single_copy_files(db: Session, kind: Optional[str] = None) -> list[tuple[str, str]]:
    """(volume name, rel_path) of the files whose content is readable on only one disk"""
    readable_volumes = (
        db.query(Copy.asset_id, func.count(func.distinct(Copy.volume_id)).label('n'))
        .filter(Copy.status == OK, Copy.asset_id.isnot(None))
        .group_by(Copy.asset_id)
        .subquery()
    )
    query = (
        db.query(Volume.name, Copy.rel_path)
        .join(Copy, Copy.volume_id == Volume.id)
        .join(readable_volumes, readable_volumes.c.asset_id == Copy.asset_id)
        .join(Asset, Asset.id == Copy.asset_id)
        .filter(readable_volumes.c.n == 1, Copy.status == OK, Asset.sha256 != EMPTY_SHA256)
    )
    if kind:
        query = query.filter(Asset.kind == kind)
    return sorted(query.all(), key=lambda row: (row[0], row[1].lower()))



# --- Folders: space, copies and manual review ---

def normalize_folder(path: Optional[str]) -> str:
    """A folder as stored: relative to the volume root, '/' separators, '' for the root"""
    return (path or '').replace('\\', '/').strip('/')


def _parent_folder(path: str) -> Optional[str]:
    return None if path == '' else path.rpartition('/')[0]


def _is_flagged_row(status: str, size: Optional[int], error: Optional[str]) -> bool:
    return status == OK and (size == 0 or (error or '').startswith(UNREADABLE_IMAGE))


@dataclass
class _Contents:
    """What a folder holds directly (not in its subfolders)"""
    files: int = 0           # present on the disk: readable or not
    bytes: int = 0
    photos: int = 0          # photos that open
    photo_bytes: int = 0
    videos: int = 0
    video_bytes: int = 0
    problems: int = 0        # unreadable, empty, or photos that do not open
    gone: int = 0            # catalogued once, no longer found
    copies: list = field(default_factory=list)   # [n] = photos and videos readable on n backup disks


_contents_cache: dict = {}   # volume id -> (fingerprint, {folder: _Contents}, backup disk names)
_contents_lock = threading.Lock()


def _catalog_fingerprint(db: Session) -> tuple:
    """Changes whenever a scan adds, re-reads, moves or loses a file, on any disk"""
    copies = db.query(func.count(Copy.id), func.max(Copy.id), func.max(Copy.last_seen)).one()
    volumes = db.query(func.count(Volume.id), func.max(Volume.last_scanned)).one()
    roles = tuple(tuple(row) for row in db.query(Volume.id, Volume.role).order_by(Volume.id))
    return tuple(copies) + tuple(volumes) + roles


def _folder_contents(db: Session, volume: Volume) -> tuple[dict, list]:
    """
    {folder: _Contents} of every folder of the disk that holds files, and the backup disks
    the copies are counted on (all but the PC). Cached until the catalog changes: reading
    the copies of a whole disk takes a couple of seconds.
    """
    fingerprint = _catalog_fingerprint(db)
    with _contents_lock:
        cached = _contents_cache.get(volume.id)
        if cached and cached[0] == fingerprint:
            return cached[1], cached[2]

    backups = db.query(Volume).filter(Volume.role != 'trabajo').order_by(Volume.name).all()
    readable_on = dict(
        db.query(Copy.asset_id, func.count(func.distinct(Copy.volume_id)))
        .filter(Copy.status == OK, Copy.asset_id.isnot(None), Copy.volume_id.in_([v.id for v in backups]),
                or_(Copy.size.is_(None), Copy.size != 0),
                or_(Copy.error.is_(None), ~Copy.error.like(f"{UNREADABLE_IMAGE}%")))
        .group_by(Copy.asset_id)
    )
    slots = len(backups) + 1

    folders = {}
    rows = (
        db.query(Copy.rel_path, Copy.status, Copy.size, Copy.error, Copy.asset_id, Asset.kind)
        .outerjoin(Asset, Copy.asset_id == Asset.id)
        .filter(Copy.volume_id == volume.id)
    )
    for rel_path, status, size, error, asset_id, kind in rows:
        folder = rel_path.rpartition('/')[0]
        node = folders.get(folder)
        if node is None:
            node = folders[folder] = _Contents(copies=[0] * slots)
        if status == MISSING:
            node.gone += 1
            continue
        node.files += 1
        node.bytes += size or 0
        if is_marker(rel_path) or is_aside(rel_path):
            continue   # a file on the disk, but neither a photo nor a problem
        if status != OK or _is_flagged_row(status, size, error):
            node.problems += 1
            continue
        if kind == 'photo':
            node.photos += 1
            node.photo_bytes += size or 0
        elif kind == 'video':
            node.videos += 1
            node.video_bytes += size or 0
        if kind in MEDIA_KINDS:
            node.copies[min(readable_on.get(asset_id, 0), slots - 1)] += 1

    names = [v.name for v in backups]
    with _contents_lock:
        _contents_cache[volume.id] = (fingerprint, folders, names)
    return folders, names


def is_media_copy(rel_path: str, status: str, size: Optional[int], error: Optional[str]) -> bool:
    """A readable photo or video of the disk (given its asset is one): what the folder counts as media"""
    return status == OK and not is_marker(rel_path) and not is_aside(rel_path) and not _is_flagged_row(status, size, error)


def favorite_contents(db: Session, volume: Volume) -> dict:
    """
    {folder: (favorites, looked at in search of favorites)} among the photos and videos each folder
    holds directly. Not cached: the marks change at every click, and only marked contents are read.
    """
    rows = (
        db.query(Copy.rel_path, Copy.status, Copy.size, Copy.error, Asset.favorite, Asset.favorites_reviewed_at)
        .join(Asset, Copy.asset_id == Asset.id)
        .filter(Copy.volume_id == volume.id, Copy.status == OK, Asset.kind.in_(MEDIA_KINDS),
                or_(Asset.favorite.is_(True), Asset.favorites_reviewed_at.isnot(None)))
    )
    result = {}
    for rel_path, status, size, error, favorite, reviewed_at in rows:
        if not is_media_copy(rel_path, status, size, error):
            continue
        folder = rel_path.rpartition('/')[0]
        favorites, reviewed = result.get(folder, (0, 0))
        result[folder] = (favorites + bool(favorite), reviewed + (reviewed_at is not None))
    return result


REVIEW_NONE, REVIEW_PENDING, REVIEW_OK, REVIEW_CHANGED = 'none', 'pending', 'ok', 'changed'
_SUMMED = ('files', 'bytes', 'photos', 'photo_bytes', 'videos', 'video_bytes', 'problems', 'gone')


@dataclass
class FolderNode:
    """A folder with everything below it. `own_*` and `review` refer to its own files only."""
    path: str
    name: str
    parent: Optional[str]
    children: list = field(default_factory=list)
    own_files: int = 0
    own_bytes: int = 0
    files: int = 0
    bytes: int = 0
    photos: int = 0
    photo_bytes: int = 0
    videos: int = 0
    video_bytes: int = 0
    problems: int = 0
    gone: int = 0
    copies: list = field(default_factory=list)
    review: str = REVIEW_NONE       # none (no files of its own) | pending | ok | changed (since the review)
    reviewed_at: Optional[datetime] = None
    reviewed: bool = False          # its own files and every subfolder reviewed
    folders_to_review: int = 0      # folders with files of their own, this one included
    folders_reviewed: int = 0
    reviewed_bytes: int = 0
    # Favorites (marks on the content, shared by every disk); photos + videos are the media
    own_media: int = 0
    own_fav_reviewed: int = 0       # its own photos and videos already looked at in search of favorites
    favorites: int = 0              # itself and below
    fav_reviewed: int = 0           # itself and below


@dataclass
class FolderTree:
    volume: str
    role: str
    last_scanned: Optional[datetime]
    backups: list                   # disk names the copies are counted on
    folders: list                   # FolderNode, parents before children, children by name


def folder_tree(db: Session, name: str) -> FolderTree:
    """
    Every folder of a disk with its space (itself and below), photos, average size per photo,
    on how many backup disks its photos and videos are, and its review: a folder is
    reviewed only when its own files are and every subfolder is too.
    """
    volume = find_volume(db, name)
    contents, backups = _folder_contents(db, volume)
    slots = len(backups) + 1

    nodes = {}

    def node_for(path: str) -> FolderNode:
        node = nodes.get(path)
        if node is None:
            parent = _parent_folder(path)
            node = nodes[path] = FolderNode(path, path.rpartition('/')[2] if path else volume.name, parent,
                                            copies=[0] * slots)
            if parent is not None:
                node_for(parent).children.append(path)
        return node

    node_for('')
    for path, own in contents.items():
        node = node_for(path)
        node.own_files, node.own_bytes = own.files, own.bytes
        for attr in _SUMMED:
            setattr(node, attr, getattr(own, attr))
        node.copies = list(own.copies)
        node.own_media = own.photos + own.videos
    for path, (favorites, reviewed) in favorite_contents(db, volume).items():
        node = node_for(path)
        node.favorites, node.fav_reviewed = favorites, reviewed
        node.own_fav_reviewed = reviewed

    reviews = {r.rel_path: r for r in db.query(FolderReview).filter(FolderReview.volume_id == volume.id)}
    for node in nodes.values():
        if node.own_files == 0:
            continue
        node.folders_to_review = 1
        review = reviews.get(node.path)
        if review is None:
            node.review = REVIEW_PENDING
            continue
        node.reviewed_at = review.reviewed_at
        if (review.files, review.bytes) == (node.own_files, node.own_bytes):
            node.review = REVIEW_OK
            node.folders_reviewed = 1
            node.reviewed_bytes = node.own_bytes
        else:
            node.review = REVIEW_CHANGED

    # Deepest first, so every folder is complete before it is added to its parent
    for node in sorted(nodes.values(), key=lambda n: n.path.count('/') if n.path else -1, reverse=True):
        node.children.sort(key=str.lower)
        node.reviewed = node.review in (REVIEW_NONE, REVIEW_OK) and all(nodes[c].reviewed for c in node.children)
        if node.parent is None:
            continue
        parent = nodes[node.parent]
        for attr in _SUMMED + ('folders_to_review', 'folders_reviewed', 'reviewed_bytes', 'favorites', 'fav_reviewed'):
            setattr(parent, attr, getattr(parent, attr) + getattr(node, attr))
        parent.copies = [a + b for a, b in zip(parent.copies, node.copies)]

    folders, stack = [], ['']
    while stack:
        node = nodes[stack.pop()]
        folders.append(node)
        stack.extend(reversed(node.children))
    return FolderTree(volume.name, volume.role, volume.last_scanned, backups, folders)


def set_folder_review(db: Session, name: str, path: str, reviewed: bool, recursive: bool = False) -> int:
    """
    Mark a folder of a disk as reviewed (or not), remembering what it holds right now so a
    later change shows; with `recursive`, also every folder below it. Returns how many
    folders changed.
    """
    volume = find_volume(db, name)
    path = normalize_folder(path)
    under = path + '/' if path else ''

    def inside(rel_path: str, folder_only: bool) -> bool:
        if not rel_path.startswith(under):
            return False
        return '/' not in rel_path[len(under):] if folder_only else True

    query = db.query(Copy.rel_path, Copy.size).filter(Copy.volume_id == volume.id, Copy.status != MISSING)
    if under:
        query = query.filter(func.substr(Copy.rel_path, 1, len(under)) == under)
    snapshot = {}
    for rel_path, size in query:
        if not inside(rel_path, folder_only=not recursive):
            continue
        folder = rel_path.rpartition('/')[0]
        files, total = snapshot.get(folder, (0, 0))
        snapshot[folder] = (files + 1, total + (size or 0))

    existing = {r.rel_path: r for r in db.query(FolderReview).filter(FolderReview.volume_id == volume.id)
                if r.rel_path == path or (recursive and inside(r.rel_path + '/', folder_only=False))}
    changed = 0
    if not reviewed:
        for review in existing.values():
            db.delete(review)
            changed += 1
    elif not snapshot:
        raise CatalogError(f"La carpeta «{path or '/'}» no tiene archivos propios en «{volume.name}»: "
                           "marca sus subcarpetas o todo lo que hay dentro")
    else:
        now = utcnow()
        for folder, (files, total) in snapshot.items():
            review = existing.get(folder)
            if review is None:
                db.add(FolderReview(volume_id=volume.id, rel_path=folder, files=files, bytes=total, reviewed_at=now))
            elif (review.files, review.bytes) != (files, total):
                review.files, review.bytes, review.reviewed_at = files, total, now
            else:
                continue
            changed += 1
    db.commit()
    return changed


# --- Comparison folder by folder ---

BOTH, ONLY, EMPTY, DAMAGED, UNREADABLE, GONE = 'both', 'only', 'empty', 'damaged', 'unreadable', 'gone'


@dataclass(slots=True)
class _Row:
    rel_path: str
    status: str
    size: Optional[int]
    error: Optional[str]
    sha256: Optional[str]
    kind: Optional[str]
    phash: Optional[str]
    date_taken: Optional[datetime]
    asset_sha: Optional[str] = None   # the content it stands for: the original's, for a reduced video

    @property
    def identity(self) -> Optional[str]:
        return self.asset_sha or self.sha256


@dataclass(slots=True)
class ComparedFile:
    """A file of disk A, and what disk B has of it"""
    rel_path: str
    size: Optional[int]
    kind: Optional[str]
    sha256: Optional[str]   # its content (the central thumbnail is named after it)
    situation: str          # both | only | empty | damaged | unreadable | gone
    note: str = ''
    duplicate: bool = False  # another file of A already has this content
    other_path: str = ''     # where B has it (both), or a version of it (only)
    other_sha256: Optional[str] = None
    other_size: Optional[int] = None
    recoverable: bool = False  # broken here, and B has a good copy at the same path or with its name and size


@dataclass
class ComparedFolder:
    """A folder of disk A with everything below it, compared with disk B"""
    path: str
    name: str
    parent: Optional[str]
    children: list = field(default_factory=list)
    files: int = 0           # present on A: everything but `gone`
    bytes: int = 0
    both: int = 0            # its content is also on B (anywhere)
    only: int = 0            # its content is not on B
    only_bytes: int = 0
    versions: int = 0        # of `only`: B has another version of the same photo (same image and date)
    empty: int = 0
    damaged: int = 0
    unreadable: int = 0
    problem_bytes: int = 0   # of the damaged and unreadable ones (the empty ones have none)
    recoverable: int = 0     # empty, damaged or unreadable, and B has a good file with that path or name
    gone: int = 0
    duplicates: int = 0      # extra copies of a content already elsewhere on A
    own_files: int = 0
    own_only: int = 0        # of `only`, those in this folder itself (not in its subfolders)
    own_only_bytes: int = 0
    partner: Optional[str] = None   # the deepest folder of B holding most (PARTNER_SHARE) of what B has of it
    partner_files: int = 0          # of its files on B (subfolders included), how many are under `partner`
    partner_scattered: bool = False  # B has its content, but spread over several top-level folders


@dataclass
class FolderComparison:
    name_a: str
    name_b: str
    folders: list           # ComparedFolder, parents before children
    files: dict             # folder -> [ComparedFile] of its own files


_comparison_cache: dict = {}   # (volume a id, volume b id, kind) -> (fingerprint, FolderComparison)
COMPARISON_CACHE_SIZE = 3      # each holds every file of a disk: the whole pair and a kind or two


def _load_rows(db: Session, volume: Volume) -> list:
    return [
        _Row(*row) for row in
        db.query(Copy.rel_path, Copy.status, Copy.size, Copy.error, Copy.sha256, Asset.kind, Asset.phash,
                 Asset.date_taken, Asset.sha256)
        .outerjoin(Asset, Copy.asset_id == Asset.id)
        .filter(Copy.volume_id == volume.id)
        if not is_marker(row[0]) and not is_aside(row[0])
    ]


def _short_size(size: int) -> str:
    return f"{size / 1e6:.1f} MB" if size >= 1e6 else f"{size / 1e3:.0f} KB"


def _same_ending(path: str, other: str) -> int:
    """How many trailing parts (file name, folder, parent folder...) two paths share, ignoring case"""
    count = 0
    for x, y in zip(reversed(path.lower().split('/')), reversed(other.lower().split('/'))):
        if x != y:
            break
        count += 1
    return count


SAME_PHOTO_DISTANCE = 4   # phash bits: a recompressed copy measures 0-2; another photo is usually 10+


def _classify(rows_a: list, rows_b: list, name_b: str) -> list:
    """Every file of A, with what B has of it (same rules as `compare`)"""
    present_b, version_b, good_path_b, good_name_b, named_b, good_size_b = {}, {}, {}, {}, {}, {}
    for row in rows_b:
        if row.status != OK or row.size == 0:
            continue
        present_b.setdefault(row.identity, []).append(row)
        if (row.error or '').startswith(UNREADABLE_IMAGE):
            continue
        good_path_b[row.rel_path.lower()] = row.rel_path
        good_name_b.setdefault(row.rel_path.rpartition('/')[2].lower(), []).append(row.rel_path)
        good_size_b[row.rel_path] = row.size
        if row.phash and row.date_taken:
            version_b.setdefault((row.phash, row.date_taken), (row.rel_path, row.size, row.sha256))
            named_b.setdefault((row.rel_path.rpartition('/')[2].lower(), row.date_taken), []).append(row)

    def same_photo(row) -> Optional[tuple]:
        """
        A version of this photo on B: the same picture (phash) taken at the same second; or, with the
        same file name and second, a picture that only differs by recompression (phash a few bits off).
        Photos of a burst share the second but not the name, so they are not taken for versions.
        """
        if not (row.phash and row.date_taken):
            return None
        exact = version_b.get((row.phash, row.date_taken))
        if exact:
            return exact
        mine = int(row.phash, 16)
        for other in named_b.get((row.rel_path.rpartition('/')[2].lower(), row.date_taken), []):
            if bin(mine ^ int(other.phash, 16)).count('1') <= SAME_PHOTO_DISTANCE:
                return other.rel_path, other.size, other.sha256
        return None

    def recovery(rel_path: str, size: Optional[int]) -> tuple[str, bool]:
        """Where B may have a good copy of a broken file. A name alone is not enough: cameras repeat them"""
        if rel_path.lower() in good_path_b:
            return f"en {name_b} está bien, en la misma ruta", True
        candidates = good_name_b.get(rel_path.rpartition('/')[2].lower(), [])
        same_size = [c for c in candidates if size and good_size_b.get(c) == size]
        if same_size:
            return f"en {name_b} hay un archivo bueno con el mismo nombre y tamaño: {same_size[0]}", True
        if candidates:
            more = f" (y {len(candidates) - 1} más)" if len(candidates) > 1 else ""
            return (f"en {name_b} no hay una copia buena segura: hay un archivo con el mismo nombre pero otro "
                    f"tamaño, {candidates[0]}{more}, que puede ser otra foto"), False
        return f"en {name_b} no hay una copia buena con esa ruta ni ese nombre", False

    seen, result = set(), []
    for row in sorted(rows_a, key=lambda r: r.rel_path.lower()):
        def item(situation: str, note: str = '', duplicate: bool = False, *rest) -> ComparedFile:
            return ComparedFile(row.rel_path, row.size, row.kind, row.sha256, situation, note, duplicate, *rest)

        if row.status == MISSING:
            result.append(item(GONE, "ya no estaba en el último escaneo"))
            continue
        if row.status == ERROR:
            note, recoverable = recovery(row.rel_path, row.size)
            result.append(item(UNREADABLE, f"{row.error or ''}; {note}", False, '', None, None, recoverable))
            continue
        if row.size == 0:
            note, recoverable = recovery(row.rel_path, row.size)
            result.append(item(EMPTY, note, False, '', None, None, recoverable))
            continue
        duplicate = row.identity in seen
        seen.add(row.identity)
        if (row.error or '').startswith(UNREADABLE_IMAGE):
            note, recoverable = recovery(row.rel_path, row.size)
            result.append(item(DAMAGED, f"{row.error}; {note}", duplicate, '', None, None, recoverable))
            continue
        on_b = present_b.get(row.identity)
        if on_b:
            # Of several copies, the one whose path ends the same way (name, then folders) says best where it went
            other = on_b[0] if len(on_b) == 1 else max(on_b, key=lambda r: _same_ending(r.rel_path, row.rel_path))
            note = '' if other.sha256 == row.sha256 else f"en {name_b} está su otra versión (vídeo reducido u original)"
            result.append(item(BOTH, note, duplicate, other.rel_path, other.sha256, other.size))
            continue
        note, other, other_sha256, other_size = '', '', None, None
        if row.rel_path.lower() in good_path_b:
            note = f"en {name_b} hay un archivo con la misma ruta pero contenido distinto"
        version = same_photo(row)
        if version:
            other, other_size, other_sha256 = version
            note = (f"{note}; " if note else '') + f"en {name_b} hay una versión de la misma foto"
            if other_size and row.size:
                bigger = ('más pequeña' if other_size < row.size else
                          'más grande' if other_size > row.size else 'igual')
                note += f" ({bigger}: {_short_size(other_size)} frente a {_short_size(row.size)})"
        result.append(item(ONLY, note, duplicate, other, other_sha256, other_size))
    return result


PARTNER_SHARE = 0.8


def _partner(where: Counter) -> tuple[Optional[str], int, bool]:
    """
    (folder, files under it, scattered) for content found in these folders of B ({folder: files}):
    the deepest folder holding at least PARTNER_SHARE of it, so that a few stray files do not
    hide where a folder went. Scattered when only the root of B holds that much.
    """
    total = sum(where.values())
    if not total:
        return None, 0, False
    held = Counter()
    for folder, count in where.items():
        while True:
            held[folder] += count
            if not folder:
                break
            folder = folder.rpartition('/')[0]
    best = max((f for f, n in held.items() if n >= PARTNER_SHARE * total),
               key=lambda f: (f.count('/') + 1 if f else 0, held[f]))
    if best == '' and where.get('', 0) < PARTNER_SHARE * total:
        return None, 0, True
    return best, held[best], False


def kind_of(kind: Optional[str], rel_path: str) -> str:
    """photo | video | other; a file never read (no content known) goes by its extension"""
    return kind or file_kind(PurePosixPath(rel_path))


def check_kind(kind: Optional[str]):
    if kind is not None and kind not in FILE_KINDS:
        raise CatalogError(f"Tipo desconocido: {kind} (puede ser {', '.join(FILE_KINDS)})")


def folder_comparison(db: Session, name_a: str, name_b: str, kind: Optional[str] = None) -> FolderComparison:
    """
    Disk A folder by folder against disk B, by content: how much of each folder is on B, what
    is only on A, the empty, damaged or unreadable files (and whether B has a good one), and
    the folder of B that holds each folder's content, to pair folders across different layouts.
    With `kind` (photo, video or other), only those files of A are counted; they are still
    looked for among every file of B. Cached until the catalog changes.
    """
    check_kind(kind)
    volume_a, volume_b = find_volume(db, name_a), find_volume(db, name_b)
    if volume_a.id == volume_b.id:
        raise CatalogError("Estás comparando un disco consigo mismo")
    fingerprint = _catalog_fingerprint(db)
    key = (volume_a.id, volume_b.id, kind)
    with _contents_lock:
        cached = _comparison_cache.get(key)
        if cached and cached[0] == fingerprint:
            return cached[1]

    rows_a = _load_rows(db, volume_a)
    if kind is not None:
        rows_a = [row for row in rows_a if kind_of(row.kind, row.rel_path) == kind]
    files = _classify(rows_a, _load_rows(db, volume_b), volume_b.name)

    nodes = {}

    def node_for(path: str) -> ComparedFolder:
        node = nodes.get(path)
        if node is None:
            parent = _parent_folder(path)
            node = nodes[path] = ComparedFolder(path, path.rpartition('/')[2] if path else volume_a.name, parent)
            if parent is not None:
                node_for(parent).children.append(path)
        return node

    node_for('')
    by_folder, partners = {}, {}
    for item in files:
        folder = item.rel_path.rpartition('/')[0]
        node = node_for(folder)
        by_folder.setdefault(folder, []).append(item)
        if item.situation == GONE:
            node.gone += 1
            continue
        node.files += 1
        node.own_files += 1
        node.bytes += item.size or 0
        node.duplicates += item.duplicate
        if item.situation == BOTH:
            node.both += 1
            partners.setdefault(folder, Counter())[item.other_path.rpartition('/')[0]] += 1
        elif item.situation == ONLY:
            node.only += 1
            node.only_bytes += item.size or 0
            node.own_only += 1
            node.own_only_bytes += item.size or 0
            node.versions += bool(item.other_path)
        else:
            setattr(node, item.situation, getattr(node, item.situation) + 1)
            node.problem_bytes += item.size or 0
            node.recoverable += item.recoverable

    summed = ('files', 'bytes', 'both', 'only', 'only_bytes', 'versions', 'empty', 'damaged', 'unreadable',
              'problem_bytes', 'recoverable', 'gone', 'duplicates')
    for node in sorted(nodes.values(), key=lambda n: n.path.count('/') if n.path else -1, reverse=True):
        node.children.sort(key=str.lower)
        where = partners.get(node.path, Counter())   # its subfolders' are already added in
        node.partner, node.partner_files, node.partner_scattered = _partner(where)
        if node.parent is not None:
            parent = nodes[node.parent]
            for attr in summed:
                setattr(parent, attr, getattr(parent, attr) + getattr(node, attr))
            partners.setdefault(node.parent, Counter()).update(where)

    folders, stack = [], ['']
    while stack:
        node = nodes[stack.pop()]
        folders.append(node)
        stack.extend(reversed(node.children))
    result = FolderComparison(volume_a.name, volume_b.name, folders, by_folder)
    with _contents_lock:
        if len(_comparison_cache) >= COMPARISON_CACHE_SIZE:
            _comparison_cache.pop(next(iter(_comparison_cache)))
        _comparison_cache[key] = (fingerprint, result)
    return result


# --- Disks connected right now ---

CONNECTED_TTL = 10   # seconds: looking at every drive letter takes a moment
_connected = {'at': None, 'roots': {}}


DRIVE_REMOTE, DRIVE_CDROM = 4, 5


def _drive_roots() -> list:
    """Local drives: network drives (slow to answer, never a backup disk here) and CD drives are left out"""
    if sys.platform != 'win32':
        return []
    import ctypes
    get_type = ctypes.windll.kernel32.GetDriveTypeW
    get_type.argtypes = [ctypes.c_wchar_p]
    drives = os.listdrives() if hasattr(os, 'listdrives') else [
        f"{letter}:\\" for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' if os.path.exists(f"{letter}:\\")]
    return [Path(d) for d in drives if get_type(d) not in (DRIVE_REMOTE, DRIVE_CDROM)]


def connected_roots(refresh: bool = False) -> dict:
    """{volume serial: root} of the disks mounted right now, whatever their drive letter"""
    with _contents_lock:
        if not refresh and _connected['at'] is not None and monotonic() - _connected['at'] < CONNECTED_TTL:
            return dict(_connected['roots'])
    roots = {}
    for drive in _drive_roots():
        try:
            info = volume_info(drive, size=False)
        except (CatalogError, OSError):
            continue  # a card reader with no card, a drive that is not ready...
        roots.setdefault(info.serial, info.root)
    with _contents_lock:
        _connected.update(at=monotonic(), roots=roots)
    return dict(roots)


def original_path(db: Session, name: str, rel_path: str) -> Path:
    """Where a catalogued file is right now, if its disk is connected (read-only use)"""
    volume = find_volume(db, name)
    copy = db.query(Copy).filter(Copy.volume_id == volume.id, Copy.rel_path == rel_path).first()
    if copy is None:
        raise CatalogError(f"«{rel_path}» no está en el catálogo de «{volume.name}»")
    root = connected_roots().get(volume.serial)
    if root is None:
        raise CatalogError(f"El disco «{volume.name}» no está conectado")
    path = (Path(root) / rel_path).resolve()
    if Path(root).resolve() not in path.parents:
        raise CatalogError(f"Ruta no válida: {rel_path}")
    if not path.is_file():
        raise CatalogError(f"«{rel_path}» ya no está en «{volume.name}» (vuelve a escanear el disco)")
    return path


def open_in_explorer(db: Session, name: str, rel_path: str) -> str:
    """
    Show a folder (or a file, selected in its folder) of a connected disk in Windows Explorer.
    A folder this disk does not have yet opens its nearest existing parent. Returns what was opened.
    """
    volume = find_volume(db, name)
    root = connected_roots().get(volume.serial)
    if root is None:
        raise CatalogError(f"El disco «{volume.name}» no está conectado")
    root = Path(root).resolve()
    path = (root / normalize_folder(rel_path)).resolve()
    if path != root and root not in path.parents:
        raise CatalogError(f"Ruta no válida: {rel_path}")
    while not path.exists() and path != root:
        path = path.parent
    if sys.platform != 'win32':
        raise CatalogError("Abrir el Explorador solo funciona en Windows")
    # Explorer is not waited for: it stays open on its own
    if path.is_file():
        # Two arguments, so the path is quoted on its own: `explorer /select, "D:\a b\c.jpg"`
        subprocess.Popen(['explorer', '/select,', str(path)])
    else:
        subprocess.Popen(['explorer', str(path)])
    return str(path)
