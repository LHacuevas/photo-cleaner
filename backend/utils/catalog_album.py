"""
Albums from the favorites: find them across every disk (by date, place, camera, folder) and copy the
chosen ones to a folder of the PC, from whichever connected disk has them. The disks are only read.
"""

import hashlib
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from database import Asset, Copy, Volume
from utils.catalog import HASH_CHUNK, OK, CatalogError, connected_roots, is_aside, is_marker
from utils.catalog_sync import INVALID_NAME, _free_name, _resolve

IN_CHUNK = 900
SEARCH_LIMIT = 5000


@dataclass
class Favorite:
    asset_id: int
    sha256: str               # of the content: its thumbnail in the central cache
    kind: str
    date_taken: Optional[datetime]
    camera: str
    latitude: Optional[float]
    longitude: Optional[float]
    size: int                 # of its largest copy in use
    places: list = field(default_factory=list)   # [disk, path] of its copies in use


def _camera(asset: Asset) -> str:
    make, model = (asset.camera_make or '').strip(), (asset.camera_model or '').strip()
    if make and model.lower().startswith(make.lower().split()[0]):
        return model   # «Canon Canon EOS 400D» → «Canon EOS 400D»
    return f"{make} {model}".strip()


def _copies(db: Session, asset_ids: list) -> dict:
    """{asset id: [(disk, rel_path, size, sha256, serial)]} of the copies in use, largest first"""
    found = {}
    for start in range(0, len(asset_ids), IN_CHUNK):
        for asset_id, rel_path, size, sha, status, name, serial in (
                db.query(Copy.asset_id, Copy.rel_path, Copy.size, Copy.sha256, Copy.status, Volume.name, Volume.serial)
                .join(Volume, Copy.volume_id == Volume.id)
                .filter(Copy.asset_id.in_(asset_ids[start:start + IN_CHUNK]))):
            if status == OK and size and not is_aside(rel_path) and not is_marker(rel_path):
                found.setdefault(asset_id, []).append((name, rel_path, size, sha, serial))
    for copies in found.values():
        copies.sort(key=lambda c: c[2], reverse=True)
    return found


def search_favorites(db: Session, date_from: Optional[datetime] = None, date_to: Optional[datetime] = None,
                     camera: str = '', folder: str = '', kind: str = '', bbox: Optional[tuple] = None) -> dict:
    """
    The favorites matching every filter given, oldest first: taken between `date_from` and `date_to`,
    with `camera`, in a folder whose path contains `folder` (on any disk), of `kind` (photo, video), inside
    `bbox` = (south, north, west, east). Also the cameras of all the favorites, to choose from.
    """
    query = db.query(Asset).filter(Asset.favorite.is_(True), Asset.discarded.is_(False))
    if date_from:
        query = query.filter(Asset.date_taken >= date_from)
    if date_to:
        query = query.filter(Asset.date_taken <= date_to)
    if kind:
        query = query.filter(Asset.kind == kind)
    if bbox:
        south, north, west, east = bbox
        query = query.filter(Asset.gps_latitude.between(south, north), Asset.gps_longitude.between(west, east))
    assets = [a for a in query if not camera or _camera(a) == camera]
    copies = _copies(db, [a.id for a in assets])
    text = folder.strip().lower()
    found = []
    for asset in assets:
        places = copies.get(asset.id, [])
        if not places or (text and not any(text in rel_path.rpartition('/')[0].lower() for _, rel_path, *_ in places)):
            continue
        found.append(Favorite(asset.id, asset.sha256, asset.kind, asset.date_taken, _camera(asset), asset.gps_latitude,
                              asset.gps_longitude, places[0][2], [[name, path] for name, path, *_ in places]))
    found.sort(key=lambda f: (f.date_taken or datetime.max, f.places[0][1].lower()))
    cameras = sorted({_camera(a) for a in db.query(Asset).filter(Asset.favorite.is_(True))} - {''}, key=str.lower)
    return {'favorites': found[:SEARCH_LIMIT], 'total': len(found), 'cameras': cameras}


def default_folder() -> Path:
    return Path.home() / 'Pictures' / 'Albums'


def _album_name(asset: Asset, name: str, by_date: bool) -> str:
    if by_date and asset.date_taken:
        return f"{asset.date_taken:%Y-%m-%d %H-%M-%S} {name}"
    return name


def _same_content(path: Path, size: int, sha256: str) -> bool:
    if path.stat().st_size != size:
        return False
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest() == sha256


def _already_there(folder: Path, name: str, size: int, sha256: str) -> bool:
    """`name`, or «name (2)», «name (3)»... is already this content"""
    stem, dot, ext = name.rpartition('.')
    if not dot:
        stem, ext = name, ''
    candidate, n = name, 2
    while (folder / candidate).is_file():
        if _same_content(folder / candidate, size, sha256):
            return True
        candidate, n = f"{stem} ({n}){dot}{ext}", n + 1
    return False


def export_album(db: Session, asset_ids: list, destination: str, by_date: bool = True, task=None) -> dict:
    """
    Copy each chosen favorite (its largest copy on a connected disk) into `destination` on the PC,
    checked by its hash; with `by_date`, named «2019-05-03 10-22-11 IMG_123.jpg» so they sort by date.
    Never overwrites: a taken name becomes «name (2)»; one already exported there is skipped, so exporting
    again (with another disk connected) only adds what was missing. Favorites on no connected disk are reported.
    """
    folder = Path(destination or '').expanduser()
    if not folder.is_absolute():
        raise CatalogError("Escribe la ruta completa de la carpeta del álbum (por ejemplo C:\\Users\\...\\Pictures\\Albums\\Viaje)")
    if INVALID_NAME.search(folder.name):
        raise CatalogError(f"«{folder.name}» no vale como nombre de carpeta en Windows")
    roots = connected_roots(refresh=True)
    assets = {a.id: a for start in range(0, len(asset_ids), IN_CHUNK)
              for a in db.query(Asset).filter(Asset.id.in_(asset_ids[start:start + IN_CHUNK]))}
    copies = _copies(db, list(assets))
    folder.mkdir(parents=True, exist_ok=True)
    result = {'copied': 0, 'bytes': 0, 'already': 0, 'not_connected': [], 'errors': [], 'folder': str(folder),
              'cancelled': False}
    taken = {p.name.lower() for p in folder.iterdir()}
    for done, asset_id in enumerate(asset_ids, start=1):
        if task is not None and task.is_cancelled:
            result['cancelled'] = True
            break
        asset = assets.get(asset_id)
        sources = [c for c in copies.get(asset_id, []) if c[4] in roots]
        if asset is None or not sources:
            where = copies.get(asset_id, [])
            result['not_connected'].append(where[0][1] if where else f"#{asset_id}")
            continue
        _, rel_path, size, sha, serial = sources[0]
        wanted = _album_name(asset, rel_path.rpartition('/')[2], by_date)
        if _already_there(folder, wanted, size, sha):
            result['already'] += 1   # exported before: exporting again only adds what is missing
            continue
        name = _free_name(wanted, lambda n: n.lower() in taken)
        target = folder / name
        try:
            source = _resolve(Path(roots[serial]), rel_path)
            temp = target.with_name(f".{name}.photo-cleaner-tmp")
            digest = hashlib.sha256()
            try:
                with open(source, 'rb') as reader, open(temp, 'wb') as writer:
                    while chunk := reader.read(HASH_CHUNK):
                        digest.update(chunk)
                        writer.write(chunk)
                if digest.hexdigest() != sha:
                    raise CatalogError("no es el archivo que se catalogó: vuelve a escanear su disco")
                shutil.copystat(source, temp)
                os.rename(temp, target)
            finally:
                temp.unlink(missing_ok=True)
            taken.add(name.lower())
            result['copied'] += 1
            result['bytes'] += size
        except (CatalogError, OSError) as e:
            result['errors'].append({'path': rel_path, 'error': str(e)})
        if task is not None:
            task.set_progress(done, len(asset_ids))
    result['error_count'] = len(result['errors'])
    result['errors'] = result['errors'][:100]
    result['not_connected_count'] = len(result['not_connected'])
    result['not_connected'] = result['not_connected'][:100]
    return result
