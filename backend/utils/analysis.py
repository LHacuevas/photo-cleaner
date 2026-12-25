"""
Background analysis of photos: dimensions, EXIF metadata and perceptual hashes
"""

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Optional

from sqlalchemy import func, update

from database import SessionLocal, Photo
from utils.filename_dates import date_from_filename
from utils.image_processing import ImageProcessor
from utils.photo_files import get_original_path
from utils.task_queue import task_queue

logger = logging.getLogger(__name__)

# PIL releases the GIL while decoding, so threads use several cores
ANALYSIS_WORKERS = os.cpu_count() or 4

# folder_id -> task_id of its pending/running analysis, so a folder is never analyzed twice at once
_folder_tasks: dict[int, str] = {}
_folder_tasks_lock = threading.Lock()


def _date_from_name(path: Path):
    try:
        modified = path.stat().st_mtime
    except OSError:
        modified = None
    return date_from_filename(path.name, modified)


def _analyze_file(path: Path) -> dict:
    """Read everything that gets indexed from one image file (runs in worker threads)"""
    exif = ImageProcessor.extract_exif(path)
    if not exif.get("date_taken"):
        # No EXIF date (WhatsApp removes it): the one in the file name, if any
        exif = {**exif, "date_taken": _date_from_name(path)}
    return {
        "info": ImageProcessor.get_image_info(path),
        "exif": exif,
        "hashes": ImageProcessor.compute_hashes(path),
    }


def _analysis_values(data: dict) -> dict:
    values = {}
    info = data["info"]
    if info:
        values.update(width=info["width"], height=info["height"], format=info["format"], size=info["size"])

    values.update(data["exif"])

    # A rotate/flip during the analysis already stored the hashes of the new orientation
    values["phash"] = func.coalesce(Photo.phash, data["hashes"]["phash"])
    values["dhash"] = func.coalesce(Photo.dhash, data["hashes"]["dhash"])
    return values


def _save(db, results: list):
    """
    Store the (photo id, data) read so far, and commit: the first UPDATE locks the database for every
    other task until the commit, so nothing slow may happen in between.
    """
    for photo_id, data in results:
        # A per-row UPDATE, not ORM objects: a rescan may delete rows meanwhile, and
        # an ORM flush would then fail (StaleDataError) and lose the whole batch
        db.execute(update(Photo).where(Photo.id == photo_id).values(**_analysis_values(data)))
    db.commit()
    results.clear()


def analyze_folder(folder_id: int, task=None) -> dict:
    """
    Analyze every non-deleted photo of the folder that has no hash yet, also those a scan
    adds meanwhile (while this runs, that scan does not start another analysis)
    """
    db = SessionLocal()
    try:
        tried = set()   # a file that cannot be read stays without a hash: it is tried once
        done = analyzed = 0
        cancelled = False

        while not cancelled:
            photos = db.query(Photo).filter(
                Photo.folder_id == folder_id,
                Photo.is_deleted == False,
                Photo.phash == None
            ).all()

            # Resolve paths up front: ORM objects must not be touched from worker threads
            jobs = [(photo.id, get_original_path(photo)) for photo in photos if photo.id not in tried]
            if not jobs:
                break
            tried.update(photo_id for photo_id, _ in jobs)
            unsaved = []

            with ThreadPoolExecutor(max_workers=ANALYSIS_WORKERS) as pool:
                futures = {pool.submit(_analyze_file, path): photo_id for photo_id, path in jobs}

                for future in as_completed(futures):
                    data = future.result()
                    done += 1
                    unsaved.append((futures[future], data))
                    if data["hashes"]["phash"]:
                        analyzed += 1

                    if len(unsaved) >= 100:
                        _save(db, unsaved)

                    if task:
                        task.set_progress(done, len(tried))
                        if task.is_cancelled:
                            pool.shutdown(cancel_futures=True)
                            cancelled = True
                            break

            _save(db, unsaved)

        logger.info(f"Analizadas {analyzed}/{len(tried)} fotos de la carpeta {folder_id}")

        return {
            "total": len(tried),
            "analyzed": analyzed,
            "errors": len(tried) - analyzed,
        }
    finally:
        db.close()


def enqueue_folder_analysis(folder_id: int) -> Optional[str]:
    """
    Start analyzing the folder's pending photos in the background.
    Returns the task ID (an already running one if there is), or None if nothing is pending.
    """
    with _folder_tasks_lock:
        running_id = _folder_tasks.get(folder_id)
        running = task_queue.get_task(running_id) if running_id else None
        if running and not running.done.is_set():
            return running_id  # also while a cancelled analysis is still winding down

        db = SessionLocal()
        try:
            pending = db.query(Photo.id).filter(
                Photo.folder_id == folder_id,
                Photo.is_deleted == False,
                Photo.phash == None
            ).count()
        finally:
            db.close()

        if not pending:
            _folder_tasks.pop(folder_id, None)
            return None

        task_id = task_queue.enqueue(
            f"Analizar {pending} fotos de la carpeta {folder_id}",
            analyze_folder,
            args=[folder_id]
        )
        _folder_tasks[folder_id] = task_id
        return task_id
