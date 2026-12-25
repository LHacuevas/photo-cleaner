"""
Rescuing what is left of damaged photos that have no good copy anywhere.

Most damaged photos of the archive are JPEGs cut short or with a stretch of their data overwritten
(old disks, copies that never finished). A JPEG is drawn from the top down, so what comes before the
damage still decodes; and most cameras keep, inside the EXIF at the start of the file, a small preview
(160 x 120) of the whole picture. From those two:

- 'partial+preview': the sharp part from the top and, below it, the preview enlarged (blurry, but the
  whole picture). Where the sharp part ends is found by comparing the decoded picture with the preview.
- 'partial': only the sharp part, the rest grey (no preview); only if it is at least MIN_PARTIAL of it.
- 'preview': only the preview, enlarged to PREVIEW_SIDE px (nothing of the picture itself decodes).

The preview may be damaged too (garbled blocks, grey): the user looks at each one before keeping it.
`rescue_folder` makes them on the PC (the disk is only read), as rows of `video_reductions` with kind
'rescue', 'pending' until the user keeps or leaves each one (`choose`). A kept one is applied on every
disk like a reduced photo (`video_reduce.apply_reductions`), except that the damaged file is moved to
`_dañados/` (never deleted: a better tool, or a good copy found later, can still use it).
For these rows `codec` holds the method and `duration` the share of the picture that is sharp (0..1).
"""

import io
import logging
import os
import struct
import threading
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Optional

from PIL import Image, ImageChops, ImageFile, ImageOps, ImageStat
from sqlalchemy.orm import Session

from database import Asset, Copy, VideoReduction, utcnow
from utils.catalog import (OK, THUMB_QUALITY, THUMB_SIZE, UNREADABLE_IMAGE, CatalogError, find_volume, is_aside,
                           normalize_folder, sha256_file, thumb_path)
from utils.video_reduce import (ACCEPTED, FAILED, NOT_WORTH, PENDING, REJECTED, WORK_DIR, _applied_somewhere, _root,
                                work_file)

logger = logging.getLogger(__name__)

RESCUE = 'rescue'
PARTIAL_PREVIEW, PARTIAL, PREVIEW = 'partial+preview', 'partial', 'preview'
RESCUABLE = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG'}
QUALITY = 92               # what is left is not compressed further
PREVIEW_SIDE = 640         # the preview alone, enlarged to a size that can be looked at
BAND_DIFFERENCE = 18       # mean difference (0..255) of a row with the preview from which the picture is wrong
ASPECT_TOLERANCE = 0.05    # a preview of another shape is not this picture's
MAX_READ = 200 * 1024 * 1024
MIN_PARTIAL = 0.05         # less of the picture than this, alone, is a grey rectangle: not worth offering

_rescue_lock = threading.Lock()


# --- The picture ---

def _decode(data: bytes) -> Optional[Image.Image]:
    """Decode as much as there is (Pillow fills what is missing with grey)"""
    previous = ImageFile.LOAD_TRUNCATED_IMAGES
    ImageFile.LOAD_TRUNCATED_IMAGES = True
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            return image.convert('RGB')
    except Exception:   # a damaged file fails in every way there is
        return None
    finally:
        ImageFile.LOAD_TRUNCATED_IMAGES = previous


def _exif_segment(data: bytes) -> Optional[bytes]:
    """The EXIF of a file that starts as a JPEG with it (b'Exif\\0\\0...'), however broken the rest is"""
    if data[:2] != b'\xff\xd8':
        return None
    at = 2
    # Walk the header segments (JFIF, EXIF, ...) up to the picture data
    while at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] not in (0xD9, 0xDA):
        length = struct.unpack('>H', data[at + 2:at + 4])[0]
        segment = data[at + 4:at + 2 + length]
        if data[at + 1] == 0xE1 and segment.startswith(b'Exif\x00\x00'):
            return segment
        if length < 2:
            return None
        at += 2 + length
    return None


def _preview(exif: Optional[bytes]) -> Optional[Image.Image]:
    """The small preview the camera kept inside the EXIF"""
    if not exif:
        return None
    start = exif.find(b'\xff\xd8\xff')
    preview = _decode(exif[start:]) if start != -1 else None
    return preview if preview is not None and min(preview.size) >= 32 else None


def _sharp_rows(picture: Image.Image, preview: Optional[Image.Image]) -> int:
    """How many rows from the top are the real picture"""
    if preview is not None:
        small = picture.resize(preview.size, Image.BILINEAR)
        good = 0
        for y in range(preview.height):
            box = (0, y, preview.width, y + 1)
            if sum(ImageStat.Stat(ImageChops.difference(small.crop(box), preview.crop(box))).mean) / 3 > BAND_DIFFERENCE:
                break
            good = y + 1
        return picture.height * good // preview.height
    # No preview: until the grey fill where the data ends
    bands = min(512, picture.height)
    grey = picture.convert('L').resize((64, bands))
    pixels, good = grey.load(), 0
    for y in range(bands):
        row = [pixels[x, y] for x in range(64)]
        if max(row) - min(row) > 3:
            good = y + 1
    return picture.height * good // bands


@dataclass
class Rescued:
    image: Image.Image
    method: str
    share: float              # of the picture that is sharp (0 for the preview alone)
    exif: Optional[bytes]


def rescue_image(data: bytes) -> Optional[Rescued]:
    """The most that can be made of a damaged photo's bytes, or None"""
    exif = _exif_segment(data)
    preview = _preview(exif)
    picture = _decode(data) if data[:2] in (b'\xff\xd8', b'\x89P') else None
    if picture is not None and preview is not None and \
            abs(picture.width / picture.height - preview.width / preview.height) > ASPECT_TOLERANCE:
        preview = None   # not the same picture
    rows = _sharp_rows(picture, preview) if picture is not None else 0
    if rows and preview is not None:
        whole = preview.resize(picture.size, Image.LANCZOS)
        whole.paste(picture.crop((0, 0, picture.width, rows)), (0, 0))
        return Rescued(whole, PARTIAL_PREVIEW, rows / picture.height, exif)
    if rows and rows >= MIN_PARTIAL * picture.height:
        return Rescued(picture, PARTIAL, rows / picture.height, exif)
    if preview is not None:
        scale = PREVIEW_SIDE / max(preview.size)
        size = (round(preview.width * scale), round(preview.height * scale))
        return Rescued(preview.resize(size, Image.LANCZOS), PREVIEW, 0.0, exif)
    return None


def _save(rescued: Rescued, output, image_format: str):
    options = {'quality': QUALITY} if image_format == 'JPEG' else {}
    if rescued.exif and image_format == 'JPEG':
        options['exif'] = rescued.exif   # date, camera, GPS, orientation (the pixels keep their orientation)
    try:
        rescued.image.save(output, image_format, **options)
    except Exception:   # an EXIF too broken to write back: the picture matters more
        options.pop('exif', None)
        rescued.image.save(output, image_format, **options)


def _thumbnail(rescued: Rescued, sha256: str):
    target = thumb_path(sha256)
    target.parent.mkdir(parents=True, exist_ok=True)
    small = rescued.image.copy()
    if rescued.exif:
        small.info['exif'] = rescued.exif
        try:
            small = ImageOps.exif_transpose(small)   # upright, as the other thumbnails
        except Exception:   # a broken orientation tag: as it is
            pass
    small.thumbnail((THUMB_SIZE, THUMB_SIZE))
    small.save(target, 'JPEG', quality=THUMB_QUALITY)


# --- The damaged photos of a folder ---

@dataclass
class Damaged:
    rel_path: str
    sha256: str
    size: int
    asset_id: Optional[int]
    error: str
    twin: str = ''            # a photo elsewhere that may be its good copy: Repair it from there instead
    status: str = ''          # of its rescue: '' (not tried), pending, accepted, rejected, not_worth, failed
    method: str = ''
    share: float = 0.0
    rescued_sha256: Optional[str] = None


def _twins(db: Session) -> dict:
    """{file name: [(disk, folder name, date taken)]} of the readable photos in use, to spot a good copy"""
    from database import Volume
    found = {}
    for rel_path, status, size, error, date, name in (
            db.query(Copy.rel_path, Copy.status, Copy.size, Copy.error, Asset.date_taken, Volume.name)
            .join(Asset, Copy.asset_id == Asset.id).join(Volume, Copy.volume_id == Volume.id)
            .filter(Asset.kind == 'photo')):
        if status == OK and size and not error and not is_aside(rel_path):
            folder, _, file_name = rel_path.rpartition('/')
            found.setdefault(file_name.lower(), []).append((name, folder.rpartition('/')[2].lower(), date))
    return found


def damaged_photos(db: Session, name: str, path: str = '', recursive: bool = True) -> list:
    """The damaged photos of a folder of a disk (one per content), with their rescue if one was made"""
    volume = find_volume(db, name)
    path = normalize_folder(path)
    under = path + '/' if path else ''
    rows = (db.query(Copy, Asset).outerjoin(Asset, Copy.asset_id == Asset.id)
            .filter(Copy.volume_id == volume.id, Copy.error.like(f"{UNREADABLE_IMAGE}%")))
    twins, found = _twins(db), {}
    for copy, asset in rows:
        rel_path = copy.rel_path
        if (copy.status != OK or not copy.size or is_aside(rel_path) or not rel_path.startswith(under)
                or (not recursive and '/' in rel_path[len(under):]) or copy.sha256 in found
                or PurePosixPath(rel_path).suffix.lower() not in RESCUABLE):
            continue
        item = Damaged(rel_path, copy.sha256, copy.size, copy.asset_id, copy.error)
        folder, _, file_name = rel_path.rpartition('/')
        for disk, folder_name, date in twins.get(file_name.lower(), []):
            same_date = asset is not None and asset.date_taken is not None and date == asset.date_taken
            if same_date or folder_name == folder.rpartition('/')[2].lower():
                item.twin = f"«{file_name}» {'del mismo momento' if same_date else 'en una carpeta del mismo nombre'} en «{disk}»"
                break
        found[copy.sha256] = item
    for row in db.query(VideoReduction).filter(VideoReduction.kind == RESCUE,
                                               VideoReduction.original_sha256.in_(list(found)[:30000])):
        item = found[row.original_sha256]
        item.status, item.method, item.share, item.rescued_sha256 = row.status, row.codec, row.duration or 0.0, row.reduced_sha256
    return sorted(found.values(), key=lambda d: d.rel_path.lower())


def rescue_folder(db: Session, name: str, path: str = '', recursive: bool = True, task=None) -> dict:
    """
    Make the rescued version of every damaged photo of the folder not tried yet (or failed), on the PC,
    to be looked at and kept or left. The disk must be connected: it is only read.
    """
    if not _rescue_lock.acquire(blocking=False):
        raise CatalogError("Ya se están rescatando fotos: espera a que termine")
    try:
        volume, root = _root(db, name)
        # Not tried yet, failed, or left and its file already cleaned from the PC (to be looked at again)
        todo = [d for d in damaged_photos(db, name, path, recursive) if d.status in ('', FAILED) or (
            d.status == REJECTED and not work_file(VideoReduction(original_sha256=d.sha256, rel_path=d.rel_path)).exists())]
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        result = {'rescued': 0, PARTIAL_PREVIEW: 0, PARTIAL: 0, PREVIEW: 0, 'nothing': 0, 'failed': 0, 'cancelled': False}
        for done, item in enumerate(todo, start=1):
            if task is not None and task.is_cancelled:
                result['cancelled'] = True
                break
            row = (db.query(VideoReduction).filter(VideoReduction.original_sha256 == item.sha256).first()
                   or VideoReduction(original_sha256=item.sha256))
            row.kind, row.volume, row.rel_path, row.original_size = RESCUE, volume.name, item.rel_path, item.size
            row.error, row.reduced_sha256, row.reduced_size, row.created_at = None, None, None, utcnow()
            row.decided_at = None
            db.add(row)
            output = work_file(row)
            temp = output.with_name(f"{output.stem}.tmp{output.suffix}")
            try:
                source = root / item.rel_path
                if source.stat().st_size > MAX_READ:
                    raise OSError("demasiado grande para ser una foto")
                rescued = rescue_image(source.read_bytes())
                if rescued is None:
                    row.status = NOT_WORTH   # nothing of it decodes, and it has no preview
                    result['nothing'] += 1
                else:
                    _save(rescued, temp, RESCUABLE[output.suffix])
                    os.replace(temp, output)
                    row.status, row.codec, row.duration = PENDING, rescued.method, round(rescued.share, 3)
                    row.width, row.height = rescued.image.size
                    row.reduced_size, row.reduced_sha256 = output.stat().st_size, sha256_file(output)
                    row.encoder = f"rescue {rescued.method}"
                    _thumbnail(rescued, row.reduced_sha256)
                    result['rescued'] += 1
                    result[rescued.method] += 1
            except (OSError, ValueError) as e:
                row.status, row.error = FAILED, str(e)[:1000]
                result['failed'] += 1
                logger.warning("No se ha podido rescatar %s: %s", item.rel_path, e)
            finally:
                temp.unlink(missing_ok=True)
            db.commit()
            if task is not None:
                task.set_progress(done, len(todo))
        return result
    finally:
        _rescue_lock.release()


def choose(db: Session, shas: list, keep: bool) -> int:
    """
    Keep (to be put on every disk in place of the damaged file) or leave rescued photos.
    Possible until it is on a disk. Returns how many changed.
    """
    changed = 0
    for row in db.query(VideoReduction).filter(VideoReduction.kind == RESCUE,
                                               VideoReduction.original_sha256.in_(shas)):
        if row.status not in (PENDING, ACCEPTED, REJECTED) or _applied_somewhere(db, row):
            continue
        if keep and not work_file(row).exists():
            continue   # made again with «Rescue» first
        status = ACCEPTED if keep else REJECTED
        if row.status != status:
            row.status, row.decided_at = status, utcnow()
            changed += 1
            # The damaged content gets the rescued picture as its thumbnail
            if keep and row.reduced_sha256 and thumb_path(row.reduced_sha256).exists() \
                    and not thumb_path(row.original_sha256).exists():
                thumb_path(row.original_sha256).parent.mkdir(parents=True, exist_ok=True)
                thumb_path(row.original_sha256).write_bytes(thumb_path(row.reduced_sha256).read_bytes())
    db.commit()
    return changed

