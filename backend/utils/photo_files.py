"""
Filesystem layout of a photo and its derivatives (thumbs, web, preferite, cancellate)
"""

from pathlib import Path
from typing import Optional
import logging
import os
import shutil

from sqlalchemy.orm import object_session

from database import Photo
from utils.file_times import copy_file_times
from utils.image_processing import ImageProcessor, needs_jpeg_preview
from utils.live_photo import has_other_still, live_video
from utils.whatsapp import is_whatsapp

logger = logging.getLogger(__name__)


class PhotoFileConflict(Exception):
    """The destination of a delete/restore is taken by another file: moving would overwrite it."""


def get_folder_root(photo: Photo) -> Path:
    if photo.folder and photo.folder.path:
        return Path(photo.folder.path)
    return Path(photo.filepath).parent.parent if Path(photo.filepath).parent.name == 'cancellate' else Path(photo.filepath).parent


def _get_base(photo: Photo, deleted: Optional[bool]) -> Path:
    root = get_folder_root(photo)
    target_deleted = photo.is_deleted if deleted is None else deleted
    return root / 'cancellate' if target_deleted else root


def get_original_path(photo: Photo, deleted: Optional[bool] = None) -> Path:
    return _get_base(photo, deleted) / photo.filename


def get_thumb_path(photo: Photo, deleted: Optional[bool] = None) -> Path:
    return _get_base(photo, deleted) / 'thumbs' / photo.filename


def get_web_path(photo: Photo, deleted: Optional[bool] = None) -> Path:
    return _get_base(photo, deleted) / 'web' / photo.filename


def wants_web_version(photo: Photo) -> bool:
    """WhatsApp photos are already compressed: no web version, unless the browser cannot show the original"""
    path = get_original_path(photo)
    return needs_jpeg_preview(path) or not is_whatsapp(path)


def get_favorite_path(photo: Photo, deleted: Optional[bool] = None) -> Path:
    return _get_base(photo, deleted) / 'preferite' / photo.filename


def _ensure_variant_folders(root: Path):
    for subfolder in ['thumbs', 'web', 'preferite']:
        (root / subfolder).mkdir(parents=True, exist_ok=True)


def refresh_photo_file_state(photo: Photo):
    photo.filepath = str(get_original_path(photo))
    photo.has_thumb = get_thumb_path(photo).exists()
    photo.has_web = get_web_path(photo).exists()


def _move_file(source: Path, destination: Path):
    # os.replace, not shutil.move: always on the same disk (cancellate/ is inside the folder),
    # and if the file is locked it fails cleanly instead of leaving a copy behind
    os.replace(source, destination)


def _path_taken_by_other_photo(photo: Photo, path: Path) -> bool:
    session = object_session(photo)
    if session is None:
        return False
    return session.query(Photo.id).filter(Photo.filepath == str(path), Photo.id != photo.id).first() is not None


def move_photo_variants(photo: Photo, target_deleted: bool):
    """
    Move the original and all its derivatives in or out of cancellate/ (non-destructive delete/restore).
    The video of a Live Photo goes with it, unless another still of the same Live Photo stays.

    Never overwrites another photo: if the original's destination already exists (e.g. a
    new photo with the same name was added after this one was deleted) PhotoFileConflict
    is raised before anything moves. If a move fails halfway, the files already moved are
    put back, so the disk keeps matching the database.
    """
    source_deleted = photo.is_deleted
    if source_deleted == target_deleted:
        refresh_photo_file_state(photo)
        return

    moves = [
        (get_path(photo, deleted=source_deleted), get_path(photo, deleted=target_deleted))
        for get_path in (get_original_path, get_thumb_path, get_web_path, get_favorite_path)
    ]
    original_destination = moves[0][1]
    if original_destination.exists() or _path_taken_by_other_photo(photo, original_destination):
        raise PhotoFileConflict(f"{original_destination} ya existe")

    original = moves[0][0]
    video = live_video(original)
    if video is not None and not (target_deleted and has_other_still(original, video)):
        video_destination = original_destination.with_name(video.name)
        if video_destination.exists():
            logger.warning(f"El vídeo de la Live Photo se queda en {video}: {video_destination} ya existe")
        else:
            moves.append((video, video_destination))

    _ensure_variant_folders(_get_base(photo, target_deleted))
    done = []
    try:
        for source, destination in moves:
            if source.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                _move_file(source, destination)
                done.append((source, destination))
    except Exception:
        for source, destination in reversed(done):
            try:
                _move_file(destination, source)
            except Exception:
                logger.exception(f"No se ha podido devolver {destination} a {source}")
        raise

    photo.is_deleted = target_deleted
    photo.in_backup = False   # deleted by the user, unless utils/project_in_backup.py says otherwise after this
    refresh_photo_file_state(photo)


def set_favorite(photo: Photo, is_favorite: bool):
    """Mark/unmark a favorite, keeping the copy in preferite/ in sync."""
    favorite_path = get_favorite_path(photo)

    if is_favorite:
        favorite_path.parent.mkdir(parents=True, exist_ok=True)
        original_path = get_original_path(photo)
        shutil.copy2(original_path, favorite_path)
        copy_file_times(original_path, favorite_path)  # copy2 doesn't keep the creation date on Windows
    elif favorite_path.exists():
        favorite_path.unlink()

    photo.is_favorite = is_favorite


def get_web_file_details(photo: Photo) -> dict:
    """Return file metadata for the generated web version if it exists."""
    web_path = get_web_path(photo)
    if not web_path.exists():
        return {
            "web_size": None,
            "web_width": None,
            "web_height": None
        }

    web_info = ImageProcessor.get_image_info(web_path) or {}
    return {
        "web_size": web_info.get("size", web_path.stat().st_size),
        "web_width": web_info.get("width"),
        "web_height": web_info.get("height")
    }
