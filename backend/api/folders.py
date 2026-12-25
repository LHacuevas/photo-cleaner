"""
Folders API - Scan folders, create structure, get folder stats
"""

from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from pathlib import Path
from typing import List
import logging
import os
import stat
import string

from database import get_db, utcnow, Folder, Photo, PhotoSimilarGroup
from api.similar import clear_pending_groups
from utils.analysis import enqueue_folder_analysis
from utils.image_processing import HEIF_EXTENSIONS, RAW_EXTENSIONS
from utils.photo_files import get_original_path, refresh_photo_file_state
from utils.project_backup import last_checks
from utils.project_sizes import project_sizes
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter()

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tif', '.tiff', '.webp'} | HEIF_EXTENSIONS | RAW_EXTENSIONS
WORKING_SUBFOLDERS = ['thumbs', 'web', 'cancellate', 'preferite']


def _find_images(folder_path: Path, recursive: bool = False) -> List[Path]:
    """
    Images in the folder (and its subfolders if `recursive`).
    Working subfolders (thumbs/, web/...) are skipped at any depth.
    """
    if not recursive:
        candidates = folder_path.iterdir()
    else:
        candidates = []
        for directory, subdirectories, files in os.walk(folder_path):
            # Case-insensitive like Windows: a user's own `Web/` folder is the one web/ versions go into
            subdirectories[:] = [d for d in subdirectories if d.lower() not in WORKING_SUBFOLDERS]
            candidates.extend(Path(directory) / name for name in files)

    return sorted(
        entry for entry in candidates
        if entry.suffix.lower() in IMAGE_EXTENSIONS and entry.is_file()
    )


def _find_new_images(db: Session, folder_path: Path, recursive: bool) -> List[Path]:
    """
    Images of the folder not registered yet in any project: a photo already indexed through
    another (parent or child) folder is not registered twice
    """
    known_paths = {os.path.normcase(filepath) for (filepath,) in db.query(Photo.filepath)}
    return [image for image in _find_images(folder_path, recursive)
            if os.path.normcase(str(image)) not in known_paths]


def _includes_subfolders(db: Session, folder: Folder) -> bool:
    """Whether the project was scanned with its subfolders (some time, or it has photos in them)"""
    return bool(folder.recursive) or db.query(Photo.id).filter(
        Photo.folder_id == folder.id,
        or_(func.instr(Photo.filename, '/') > 0, func.instr(Photo.filename, '\\') > 0)
    ).first() is not None


def _remove_missing_photos(db: Session, folder_id: int) -> int:
    """
    Forget photos whose file no longer exists on disk (in the folder or in cancellate/).
    A photo found in the other location (e.g. a delete interrupted halfway) is repaired instead.
    """
    photos = db.query(Photo).filter(Photo.folder_id == folder_id).all()
    taken_paths = {os.path.normcase(photo.filepath) for photo in photos}
    missing_ids = []
    for photo in photos:
        if get_original_path(photo).exists():
            continue
        other_location = get_original_path(photo, deleted=not photo.is_deleted)
        if other_location.exists() and os.path.normcase(str(other_location)) not in taken_paths:
            logger.info(f"{photo.filename} encontrada en {other_location.parent}: se actualiza su estado")
            taken_paths.discard(os.path.normcase(photo.filepath))
            photo.is_deleted = not photo.is_deleted
            refresh_photo_file_state(photo)
            taken_paths.add(os.path.normcase(photo.filepath))
        else:
            missing_ids.append(photo.id)
    if missing_ids:
        db.query(PhotoSimilarGroup).filter(PhotoSimilarGroup.photo_id.in_(missing_ids)).delete(synchronize_session=False)
        db.query(Photo).filter(Photo.id.in_(missing_ids)).delete(synchronize_session=False)
    db.commit()
    return len(missing_ids)


def _same_path(a: str, b: str) -> bool:
    """Same folder despite case (Windows), trailing separators or relative segments"""
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _count_photos(db: Session, folder_id: int, *conditions) -> int:
    return db.query(func.count(Photo.id)).filter(Photo.folder_id == folder_id, *conditions).scalar()


def _parse_user_path(raw: str) -> Path:
    """
    Folder path as typed or pasted: Explorer's "Copy as path" adds quotes, and `~` and
    %VARIABLES% are expanded. Relative paths are rejected: they would resolve against the
    backend's working directory, never what the user meant (e.g. "Imatges", the name
    Windows shows in Catalan for C:\\Users\\<you>\\Pictures).
    """
    text = raw.strip().strip('"').strip()
    if not text:
        raise HTTPException(status_code=400, detail="Escribe la ruta de una carpeta")
    path = Path(os.path.expandvars(text)).expanduser()
    if not path.is_absolute():
        raise HTTPException(
            status_code=400,
            detail=f'«{text}» no es una ruta completa. Usa «Examinar…» o escribe la ruta entera, p. ej. C:\\Users\\tu_usuario\\Pictures',
        )
    return path


def _is_hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith(('.', '$')):
        return True
    attributes = getattr(entry.stat(follow_symlinks=False), 'st_file_attributes', 0)
    return bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def _browse_roots() -> List[dict]:
    """Starting points of the folder browser: the usual photo folders, then the drives"""
    home = Path.home()
    candidates = [
        ("Imágenes", home / "Pictures"),
        ("Imágenes de OneDrive", Path(os.environ["OneDrive"]) / "Pictures" if os.environ.get("OneDrive") else None),
        ("Escritorio", home / "Desktop"),
        ("Carpeta personal", home),
    ]
    roots = [
        {"name": name, "path": str(path)}
        for name, path in candidates
        if path is not None and path.is_dir()
    ]
    if hasattr(os, "listdrives"):  # Windows, Python 3.12+
        drives = os.listdrives()
    elif os.name == "nt":
        drives = [f"{letter}:\\" for letter in string.ascii_uppercase if os.path.exists(f"{letter}:\\")]
    else:
        drives = ["/"]
    roots.extend({"name": drive, "path": drive} for drive in drives)
    return roots


class FolderCreate(BaseModel):
    path: str
    recursive: bool = False


@router.get("/browse")
def browse_folders(path: str | None = None):
    """
    Folder browser for the scan form (a web page cannot read full paths from the OS dialog).
    Without `path`: shortcuts and drives. With `path`: its visible subfolders, its parent
    (null at a drive root) and how many images it holds directly.
    """
    if not path:
        return {"path": None, "parent": None, "roots": _browse_roots(), "folders": [], "image_count": 0}

    folder_path = _parse_user_path(path)
    if not folder_path.is_dir():
        raise HTTPException(status_code=400, detail="La carpeta no existe")

    folders = []
    image_count = 0
    try:
        with os.scandir(folder_path) as entries:
            for entry in entries:
                try:
                    if entry.is_dir():
                        if entry.name.lower() not in WORKING_SUBFOLDERS and not _is_hidden(entry):
                            folders.append({"name": entry.name, "path": entry.path})
                    elif Path(entry.name).suffix.lower() in IMAGE_EXTENSIONS:
                        image_count += 1
                except OSError:
                    continue  # broken link or entry we cannot stat
    except PermissionError:
        raise HTTPException(status_code=403, detail="No tienes permiso para abrir esta carpeta")

    folders.sort(key=lambda f: f["name"].lower())
    parent = folder_path.parent
    return {
        "path": str(folder_path),
        "parent": str(parent) if parent != folder_path else None,
        "roots": [],
        "folders": folders,
        "image_count": image_count,
    }


@router.post("/scan")
def scan_folder(folder: FolderCreate, db: Session = Depends(get_db)):
    """
    Scan a folder and create necessary subfolders
    Returns folder ID and initial stats
    """
    try:
        folder_path = _parse_user_path(folder.path)

        # Check if folder exists
        if not folder_path.exists() or not folder_path.is_dir():
            raise HTTPException(status_code=400, detail="La carpeta no existe")
        
        # Create subfolders
        for subfolder in WORKING_SUBFOLDERS:
            (folder_path / subfolder).mkdir(exist_ok=True)
        
        logger.info(f"Subcarpetas creadas en {folder_path}")
        
        # Check if folder already in database (C:\Fotos, c:\fotos\ and C:/Fotos are the same folder)
        existing_folder = next(
            (f for f in db.query(Folder).all() if _same_path(f.path, str(folder_path))),
            None
        )
        
        if existing_folder:
            folder_obj = existing_folder
        else:
            # Create folder in database
            folder_obj = Folder(
                path=str(folder_path),
                name=folder_path.name
            )
            db.add(folder_obj)
            db.commit()
            db.refresh(folder_obj)
        
        removed_photos = _remove_missing_photos(db, folder_obj.id)
        if removed_photos:
            logger.info(f"Quitadas {removed_photos} fotos que ya no están en el disco de {folder_path}")

        # Register new images quickly; metadata and hashes are computed in the background.
        # `filename` is the path relative to the folder, so subfolder photos keep their
        # structure inside thumbs/, web/, cancellate/ and preferite/.
        new_photos = [
            Photo(
                filename=img_file.relative_to(folder_path).as_posix(),
                filepath=str(img_file),
                folder_id=folder_obj.id,
                size=img_file.stat().st_size
            )
            for img_file in _find_new_images(db, folder_path, folder.recursive)
        ]
        db.add_all(new_photos)
        folder_obj.last_scanned = utcnow()
        folder_obj.recursive = bool(folder_obj.recursive or folder.recursive)
        folder_obj.hidden = False
        db.commit()

        # Groups proposed before this scan may reference removed photos or miss new ones
        if new_photos or removed_photos:
            clear_pending_groups(db, folder_obj.id)
        logger.info(f"Registradas {len(new_photos)} fotos nuevas en {folder_path}")
        
        # Update folder stats
        folder_obj.total_photos = db.query(Photo).filter(
            Photo.folder_id == folder_obj.id,
            Photo.is_deleted == False
        ).count()
        
        db.commit()
        
        return {
            "folder_id": folder_obj.id,
            "name": folder_obj.name,
            "path": str(folder_path),
            "total_photos": folder_obj.total_photos,
            "new_photos": len(new_photos),
            "removed_photos": removed_photos,
            "subfolders_created": True,
            "analysis_task_id": enqueue_folder_analysis(folder_obj.id)
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al escanear la carpeta: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/stats/{folder_id}")
def get_folder_stats(folder_id: int, db: Session = Depends(get_db)):
    """Get detailed stats for a folder"""
    try:
        folder = db.query(Folder).filter(Folder.id == folder_id).first()
        
        if not folder:
            raise HTTPException(status_code=404, detail="No se encuentra la carpeta")
        
        # All counts but `deleted_count` are over the photos still in the folder
        active = Photo.is_deleted == False
        total_photos = _count_photos(db, folder_id, active)
        thumbs_count = _count_photos(db, folder_id, active, Photo.has_thumb == True)
        web_count = _count_photos(db, folder_id, active, Photo.has_web == True)
        favorites_count = _count_photos(db, folder_id, active, Photo.is_favorite == True)
        deleted_count = _count_photos(db, folder_id, Photo.is_deleted == True)

        return {
            "id": folder.id,
            "name": folder.name,
            "path": folder.path,
            "total_photos": total_photos,
            "favorites_count": favorites_count,
            "deleted_count": deleted_count,
            "thumbs_count": thumbs_count,
            "web_count": web_count,
            "has_thumbs": thumbs_count == total_photos,
            "has_web": web_count > 0
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al leer los datos de la carpeta: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/new-photos/{folder_id}")
def count_new_photos(folder_id: int, db: Session = Depends(get_db)):
    """How many photos scanning the project again would add. `available` is false if it is not on the PC now."""
    folder = db.get(Folder, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="No se encuentra la carpeta")
    root = Path(folder.path)
    if not root.is_dir():
        return {"available": False, "new_photos": 0}
    return {"available": True, "new_photos": len(_find_new_images(db, root, _includes_subfolders(db, folder)))}


@router.post("/rescan/{folder_id}")
def rescan_folder(folder_id: int, db: Session = Depends(get_db)):
    """Scan a project again, with its subfolders if it was scanned with them. Same answer as /scan."""
    folder = db.get(Folder, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="No se encuentra la carpeta")
    return scan_folder(FolderCreate(path=folder.path, recursive=_includes_subfolders(db, folder)), db)


@router.get("/sizes/{folder_id}")
def get_folder_sizes(folder_id: int, db: Session = Depends(get_db)):
    """
    What the project takes on the PC by kind of file: originals, videos, web versions... Apart from
    /list because it goes through the whole folder. `available` is false if it is not on the PC now.
    """
    folder = db.get(Folder, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="No se encuentra la carpeta")
    root = Path(folder.path)
    if not root.is_dir():
        return {"available": False, "sizes": None, "total": None}
    # A project off the list has no card of its own: it is counted here
    others = frozenset(os.path.normcase(path) for (path,) in db.query(Folder.path)
                       .filter(Folder.id != folder_id, Folder.hidden.is_(False)))
    sizes = project_sizes(root, others)
    return {"available": True, "sizes": sizes, "total": sum(kind["bytes"] for kind in sizes.values())}


@router.post("/hide/{folder_id}")
def hide_folder(folder_id: int, db: Session = Depends(get_db)):
    """
    Take a project off the list. No file is touched and its favorites and discards are kept:
    scanning the folder again brings it back as it was.
    """
    folder = db.get(Folder, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="No se encuentra la carpeta")
    folder.hidden = True
    db.commit()
    return {"folder_id": folder_id, "hidden": True}


@router.get("/list")
def list_folders(db: Session = Depends(get_db)):
    """List the projects, but those the user took off the list"""
    try:
        folders = db.query(Folder).filter(Folder.hidden.is_(False)).all()
        backups = last_checks(db)
        
        result = []
        for folder in folders:
            result.append({
                "id": folder.id,
                "name": folder.name,
                "path": folder.path,
                "total_photos": _count_photos(db, folder.id, Photo.is_deleted == False),
                "favorites_count": _count_photos(db, folder.id, Photo.is_deleted == False, Photo.is_favorite == True),
                "deleted_count": _count_photos(db, folder.id, Photo.is_deleted == True),
                "created_at": folder.created_at.isoformat() if folder.created_at else None,
                "last_scanned": folder.last_scanned.isoformat() if folder.last_scanned else None,
                "backup": backups.get(folder.id)  # None: never compared with the backup disks
            })
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al listar las carpetas: {e}")
        raise HTTPException(status_code=500, detail=str(e))
