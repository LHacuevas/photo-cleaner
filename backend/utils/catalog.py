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
import uuid as uuid_lib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

import imagehash
import piexif
from PIL import ImageOps, UnidentifiedImageError
from sqlalchemy import func
from sqlalchemy.orm import Session

from config import CATALOG_CACHE_DIR
from database import Asset, Copy, Volume, utcnow
from utils.image_processing import HEIF_EXTENSIONS, RAW_EXTENSIONS, ImageProcessor, _to_8bit_rgb, open_image


PHOTO_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tif', '.tiff', '.webp'} | HEIF_EXTENSIONS | RAW_EXTENSIONS
VIDEO_EXTENSIONS = {
    '.mp4', '.mov', '.m4v', '.avi', '.mkv', '.3gp', '.mts', '.m2ts', '.wmv', '.mpg', '.mpeg', '.webm',
}
# System folders and files that say nothing about the photos (compared in lower case)
SKIP_DIRS = {'$recycle.bin', 'system volume information', '.trashes', '.spotlight-v100', '.fseventsd',
             '.temporaryitems'}
SKIP_FILES = {'thumbs.db', 'desktop.ini', '.ds_store'}
APP_DERIVED_DIRS = {'thumbs', 'web'}

ROLES = ('trabajo', 'backup', 'archivo')
HASH_CHUNK = 1024 * 1024
COMMIT_EVERY = 100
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


def volume_info(path: Path) -> VolumeInfo:
    """Root, serial number and label of the volume holding `path`"""
    root = Path(Path(path).resolve().anchor)
    try:
        total = shutil.disk_usage(root).total
    except OSError:
        total = None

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


def _record(db: Session, volume: Volume, copy: Optional[Copy], entry: FileEntry, data: dict,
            seen_at: datetime, asset_cache: dict, result: ScanResult) -> Copy:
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
    copy.sha256 = data['sha256']
    copy.status = OK
    copy.verified_at = utcnow()
    copy.error = None
    if data.get('empty'):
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

    # Not a `with` block: on Ctrl+C the queued files must be dropped, not read to the end
    pool = ThreadPoolExecutor(max_workers=max(1, workers))
    try:
        futures = {pool.submit(analyze_file, entry): entry for entry in pending}
        for done, future in enumerate(as_completed(futures), start=1):
            entry = futures[future]
            _record(db, volume, existing.get(entry.rel_path), entry, future.result(), seen_at, asset_cache, result)
            result.bytes_hashed += entry.size
            if done % COMMIT_EVERY == 0:
                db.commit()
            if progress:  # every file: the progress line decides how often to redraw
                progress(done, len(pending), result.bytes_hashed, total_bytes, result)
        db.commit()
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
    return [(c, a) for c, a in rows if _is_under(c.rel_path, prefix)]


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


def status(db: Session) -> CatalogStatus:
    volumes = []
    for volume in db.query(Volume).order_by(Volume.name):
        counts = dict(
            db.query(Copy.status, func.count(Copy.id)).filter(Copy.volume_id == volume.id).group_by(Copy.status)
        )
        size = db.query(func.coalesce(func.sum(Copy.size), 0)).filter(
            Copy.volume_id == volume.id, Copy.status == OK).scalar()
        flagged = db.query(func.count(Copy.id)).filter(
            Copy.volume_id == volume.id, Copy.status == OK,
            (Copy.size == 0) | Copy.error.like(f"{UNREADABLE_IMAGE}%")).scalar()
        volumes.append(VolumeStatus(volume.name, volume.role, volume.serial, volume.label, volume.last_scanned,
                                    counts.get(OK, 0), size, counts.get(ERROR, 0), counts.get(MISSING, 0),
                                    flagged))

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

