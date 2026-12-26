"""
Catalog API - the archive disks seen folder by folder: space, average size per photo, on how
many backup disks the photos are, the user's review marks and the history of catalog.py runs.

Read-only for the disks: the only thing written is the review mark, in the catalog.
"""

import logging
import re
from dataclasses import asdict
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import VideoReduction, Volume, get_db
from utils import (catalog_album, catalog_cleanup, photo_reduce, photo_rescue, project_backup, project_in_backup,
                   project_videos, video_reduce)
from utils.catalog import (BOTH, CatalogError, check_kind, connected_roots, ensure_video_thumbnail, folder_comparison,
                           folder_tree, normalize_folder, open_in_explorer, original_path, set_folder_review, thumb_path, volume_statuses)

SHA256_RE = re.compile(r'[0-9a-f]{64}')
from utils.catalog_favorites import (FOLDER_FILES_LIMIT, folder_files, next_pending_folder, set_favorite,
                                     set_favorites_reviewed)
from utils.catalog_runs import recent_runs
from utils.catalog_sync import (check_sync, copy_folder, free_space, plan_copy, plan_repair, plan_sync, rename_folder,
                                repair_folder, sync_disks, validate_pair)
from utils.image_processing import ImageProcessor, needs_jpeg_preview
from utils.task_queue import task_queue

logger = logging.getLogger(__name__)

FULL_SIZE = 8192   # long side, in px: more than any phone photo has

router = APIRouter()


@router.get("/volumes")
def list_volumes(refresh: bool = False, db: Session = Depends(get_db)):
    """Catalogued disks, with their readable files and space, and whether they are connected now"""
    by_name = {v.name: v for v in db.query(Volume)}
    roots = connected_roots(refresh)
    result = []
    for v in volume_statuses(db):
        root = roots.get(v.serial)
        result.append({
            "name": v.name, "role": v.role, "files": v.files, "bytes": v.bytes,
            "capacity": by_name[v.name].total_bytes, "errors": v.errors, "missing": v.missing,
            "flagged": v.flagged, "last_scanned": v.last_scanned,
            "connected": root is not None, "root": str(root) if root else None,
        })
    return result


@router.get("/thumb/{sha256}")
def get_thumb(sha256: str, db: Session = Depends(get_db, scope="function")):
    """
    Thumbnail of a catalogued photo or video from the central cache: works with its disks
    disconnected. A video catalogued before videos had one gets it now, if a disk with it is connected.
    """
    if not SHA256_RE.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="No es un sha256")
    path = thumb_path(sha256)
    if not path.is_file() and not ensure_video_thumbnail(db, sha256):
        raise HTTPException(status_code=404, detail="No hay miniatura de este contenido (un archivo dañado, "
                            "o un vídeo cuyo disco no está conectado)")
    # Named after its content: it never changes
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})


# Endpoints that send files take their session with scope="function": it is closed as soon as the
# file is found, not when the response ends. A video read from a USB disk streams for minutes, and
# every seek in the player is a new request: holding a connection each ran the pool dry.
@router.get("/original")
def get_original(volume: str, path: str, db: Session = Depends(get_db, scope="function")):
    """
    A catalogued file at full size, read from its disk if it is connected (nothing is written).
    What browsers cannot show (HEIC, TIFF, RAW) is sent as JPEG.
    """
    try:
        file = original_path(db, volume, path)
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))
    if not needs_jpeg_preview(file):
        return FileResponse(file)
    try:
        return Response(ImageProcessor.render_jpeg(file, FULL_SIZE), media_type="image/jpeg")
    except Exception as e:   # damaged: the page shows its thumbnail, if there is one
        logger.warning(f"No se puede abrir {file}: {e}")
        raise HTTPException(status_code=422, detail=f"No se puede abrir «{path}»: el archivo puede estar dañado")


class OpenRequest(BaseModel):
    volume: str
    path: str = ""


@router.post("/open")
def open_folder(request: OpenRequest, db: Session = Depends(get_db)):
    """Show a folder or file of a connected disk in Windows Explorer (on this PC)"""
    try:
        return {"opened": open_in_explorer(db, request.volume, request.path)}
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/folders")
def get_folders(volume: str, db: Session = Depends(get_db)):
    """Every folder of a disk, parents before children"""
    try:
        tree = folder_tree(db, volume)
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {
        "volume": tree.volume, "role": tree.role, "last_scanned": tree.last_scanned,
        "backups": tree.backups, "folders": [asdict(node) for node in tree.folders],
    }


@router.get("/compare")
def compare_folders(a: str, b: str, kind: Optional[str] = None, db: Session = Depends(get_db)):
    """
    Disk A folder by folder against disk B: what is on both, only on A, damaged, and each folder's
    partner. With `kind` (photo, video, other), only those files of A.
    """
    try:
        result = folder_comparison(db, a, b, kind)
        reviewed_a = {f.path: f.reviewed for f in folder_tree(db, a).folders}
        reviewed_b = {f.path: f.reviewed for f in folder_tree(db, b).folders}
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    folders = []
    for node in result.folders:
        row = asdict(node)
        # Validated: the folder and its pair on B are both reviewed
        row["reviewed"] = reviewed_a.get(node.path, False)
        row["partner_reviewed"] = node.partner is not None and reviewed_b.get(node.partner, False)
        folders.append(row)
    return {"a": result.name_a, "b": result.name_b, "folders": folders}


COMPARE_FILES_LIMIT = 5000


@router.get("/compare/files")
def compare_files(a: str, b: str, path: str = "", everything: bool = False, recursive: bool = False,
                  kind: Optional[str] = None, db: Session = Depends(get_db)):
    """
    The files of a folder of A that are not fine on B (with `everything`, all of them); with
    `recursive`, those of its subfolders too; with `kind`, only photos, videos or other files.
    At most COMPARE_FILES_LIMIT, in path order.
    """
    try:
        result = folder_comparison(db, a, b, kind)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    folder = normalize_folder(path)
    if recursive:
        folders = sorted((f for f in result.files if not folder or f == folder or f.startswith(folder + "/")),
                         key=str.lower)
    else:
        folders = [folder]
    files = []
    for name in folders:
        files.extend(item for item in result.files.get(name, []) if everything or item.situation != BOTH)
        if len(files) >= COMPARE_FILES_LIMIT:
            break
    return [asdict(item) for item in files[:COMPARE_FILES_LIMIT]]


# --- Favorites: marks on the content, valid on every disk ---

@router.get("/folder/files")
def get_folder_files(volume: str, path: str = "", recursive: bool = False, db: Session = Depends(get_db)):
    """The photos and videos of a folder of a disk with their marks, and the next folder still to look at"""
    try:
        files = folder_files(db, volume, path, recursive)
        next_pending = next_pending_folder(db, volume, path)
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"volume": volume, "path": normalize_folder(path), "files": [asdict(f) for f in files],
            "limit": FOLDER_FILES_LIMIT, "next_pending": next_pending}


@router.get("/favorites/next-pending")
def get_next_pending(volume: str, after: Optional[str] = None, db: Session = Depends(get_db)):
    """The next folder of the disk with photos not yet looked at in search of favorites"""
    try:
        return {"path": next_pending_folder(db, volume, after)}
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))


class FavoriteRequest(BaseModel):
    asset_ids: list[int]
    favorite: bool = True


@router.post("/favorites")
def mark_favorites(request: FavoriteRequest, db: Session = Depends(get_db)):
    """Mark or unmark contents as favorites (on every disk at once)"""
    return {"changed": set_favorite(db, request.asset_ids, request.favorite)}


@router.get("/favorites/search")
def search_favorites(date_from: Optional[datetime] = None, date_to: Optional[datetime] = None, camera: str = "",
                     folder: str = "", kind: str = "", south: Optional[float] = None, north: Optional[float] = None,
                     west: Optional[float] = None, east: Optional[float] = None, db: Session = Depends(get_db)):
    """The favorites of every disk matching the filters (date, camera, folder, kind, a place's box), oldest first"""
    bbox = (south, north, west, east) if None not in (south, north, west, east) else None
    found = catalog_album.search_favorites(db, date_from, date_to, camera, folder, kind, bbox)
    return {**found, "favorites": [asdict(f) for f in found["favorites"]], "limit": catalog_album.SEARCH_LIMIT,
            "default_folder": str(catalog_album.default_folder())}


class AlbumRequest(BaseModel):
    asset_ids: list[int]
    destination: str          # a folder of the PC (full path)
    by_date: bool = True      # names starting with the date taken, so they sort by date


@router.post("/album/export")
def export_album(request: AlbumRequest):
    """Copy the chosen favorites to a folder of the PC, in the background, from the connected disks"""
    if not request.asset_ids:
        raise HTTPException(status_code=400, detail="No hay ninguna foto elegida")

    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return catalog_album.export_album(session, request.asset_ids, request.destination, request.by_date, task)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Copiar {len(request.asset_ids)} favoritas al álbum", run)
    return {"task_id": task_id}


class ReviewRequest(BaseModel):
    volume: str
    path: str = ""
    reviewed: bool = True
    recursive: bool = False


@router.post("/folders/review")
def review_folder(request: ReviewRequest, db: Session = Depends(get_db)):
    """Mark a folder (and with `recursive`, everything inside it) as reviewed or not"""
    try:
        changed = set_folder_review(db, request.volume, request.path, request.reviewed, request.recursive)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"changed": changed}


class DiscardRequest(BaseModel):
    asset_ids: list[int]
    discarded: bool = True


@router.post("/discard")
def discard(request: DiscardRequest, db: Session = Depends(get_db)):
    """Discard contents (to the trash of every disk when the changes are applied), or take them back"""
    try:
        return {"changed": photo_reduce.set_discarded(db, request.asset_ids, request.discarded)}
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/discard/on-page-hide")
def discard_on_page_hide(asset_ids: str, db: Session = Depends(get_db)):
    """
    The same, sent while the tab closes (the undo window of the similar photos review): the ids go
    in the URL, "1,2,3", so the browser can send it without a CORS preflight, which it would not wait for
    """
    try:
        ids = [int(i) for i in asset_ids.split(',') if i.strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="asset_ids: números separados por comas")
    try:
        return {"changed": photo_reduce.set_discarded(db, ids, True)}
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))


class FolderRequest(BaseModel):
    volume: str
    path: str = ""
    recursive: bool = False


@router.post("/folder/minimize/preview")
def minimize_preview(request: FolderRequest, db: Session = Depends(get_db)):
    """How many photos of the folder minimizing would reduce (the non-favorites), and their size"""
    try:
        photos = photo_reduce.to_minimize(db, request.volume, request.path, request.recursive)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"photos": len(photos), "bytes": sum(size or 0 for _, size, _ in photos),
            "max_side": photo_reduce.MAX_SIDE, "quality": photo_reduce.QUALITY}


@router.post("/folder/minimize")
def minimize(request: FolderRequest):
    """Reduce the non-favorite photos of a folder on the PC, in the background (the disk is only read)"""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return photo_reduce.minimize_folder(session, request.volume, request.path, request.recursive, task)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Minimizar {request.path or '/'} de {request.volume}", run)
    return {"task_id": task_id}


@router.post("/folder/unminimize")
def unminimize(request: FolderRequest, db: Session = Depends(get_db)):
    """Undo the minimizing of a folder where it is not yet on any disk"""
    try:
        return {"cancelled": photo_reduce.unminimize_folder(db, request.volume, request.path, request.recursive)}
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/changes")
def get_changes(db: Session = Depends(get_db)):
    """What applying the user's decisions would do on each disk (reduce, to the trash)"""
    return photo_reduce.pending_changes(db)


@router.post("/changes/apply")
def apply_changes():
    """Apply the decisions on the connected disks, in the background: reduced versions in place, discards to the trash"""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return video_reduce.apply_reductions(session, task)
        finally:
            session.close()

    task_id = task_queue.enqueue("Aplicar los cambios en los discos", run)
    return {"task_id": task_id}


@router.post("/folders/favorites-reviewed")
def review_folder_favorites(request: ReviewRequest, db: Session = Depends(get_db)):
    """Mark the photos of a folder (with `recursive`, of everything inside it) as looked at for favorites, or not"""
    try:
        changed = set_favorites_reviewed(db, request.volume, request.path, request.reviewed, request.recursive)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"changed": changed}


@router.get("/runs")
def list_runs(limit: int = Query(20, ge=1, le=500), volume: Optional[str] = None, db: Session = Depends(get_db)):
    """History of catalog.py scans, comparisons and coverage reports, newest first"""
    return [{**asdict(run), "seconds": run.seconds} for run in recent_runs(db, limit, volume)]


# --- Writing to the disks: copying, renaming, validating ---

class CopyRequest(BaseModel):
    source: str
    targets: list[str]
    path: str = ""
    conflicts: bool = False   # also copy, as «name (2)», files whose name is taken by another file
    kind: Optional[str] = None   # only photos, videos or other files (the filter of the Compare page)


def _check_kind(kind: Optional[str]):
    try:
        check_kind(kind)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))


PLAN_ACTIONS_SHOWN = 200


@router.post("/copy/plan")
def copy_plan(request: CopyRequest, db: Session = Depends(get_db)):
    """What copying a folder to each target would do. Changes nothing."""
    plans = []
    for target in request.targets:
        try:
            plan = plan_copy(db, request.source, target, request.path, request.conflicts, request.kind)
        except CatalogError as e:
            raise HTTPException(status_code=400, detail=str(e))
        plans.append({
            "target": plan.target, "files": len(plan.actions), "bytes": plan.bytes,
            "copies": plan.count("copy"), "replace_versions": plan.count("replace_version"),
            "replace_damaged": plan.count("replace_damaged"), "renamed": plan.renamed, "conflicts": plan.conflicts,
            "new_folders": plan.new_folders, "skipped": dict(plan.skipped),
            "actions": [asdict(a) for a in plan.actions[:PLAN_ACTIONS_SHOWN]],
        })
    return {"source": request.source, "path": request.path, "plans": plans}


@router.post("/copy/run")
def copy_run(request: CopyRequest):
    """Copy in the background; follow it with GET /api/photos/tasks/{task_id}"""
    if not request.targets:
        raise HTTPException(status_code=400, detail="Elige al menos un disco de destino")
    _check_kind(request.kind)

    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return copy_folder(session, request.source, request.targets, request.path, task, request.conflicts,
                               request.kind)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Copiar {request.path or '/'} desde {request.source}", run)
    return {"task_id": task_id}


class SyncRequest(BaseModel):
    sources: list[str]    # the disks that give, in order of preference: the first sets where new folders go
    targets: list[str]    # the disks that receive what they lack of the others
    conflicts: bool = False
    favorites_only: list[str] = []   # targets that only receive the favorites (a small disk)


@router.post("/sync/plan")
def sync_plan(request: SyncRequest, db: Session = Depends(get_db)):
    """What each target lacks of the sources and where it would come from. Changes nothing."""
    result = []
    try:
        check_sync(db, request.sources, request.targets, request.favorites_only)
        for target in request.targets:
            plans = plan_sync(db, request.sources, target, request.conflicts, target in request.favorites_only)
            actions = [{**asdict(a), "source": p.source} for p in plans for a in p.actions]
            skipped = {}
            for p in plans:
                for reason, count in p.skipped.items():
                    skipped[reason] = skipped.get(reason, 0) + count
            result.append({
                "target": target, "free": free_space(db, target), "favorites_only": target in request.favorites_only,
                "files": len(actions), "bytes": sum(p.bytes for p in plans),
                "copies": sum(p.count("copy") for p in plans),
                "replace_versions": sum(p.count("replace_version") for p in plans),
                "replace_damaged": sum(p.count("replace_damaged") for p in plans),
                "renamed": sum(p.renamed for p in plans), "conflicts": sum(p.conflicts for p in plans),
                "new_folders": [f for p in plans for f in p.new_folders], "skipped": skipped,
                "from": [{"source": p.source, "files": len(p.actions), "bytes": p.bytes} for p in plans if p.actions],
                "actions": actions[:PLAN_ACTIONS_SHOWN],
            })
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Applied first on the disks taking part: reductions in place of originals, discards to the trash
    changes = photo_reduce.pending_changes(db)
    disks = {*request.sources, *request.targets}
    return {"sources": request.sources, "plans": result,
            "changes": {name: entry for name, entry in changes.items() if name in disks}}


@router.post("/sync/run")
def sync_run(request: SyncRequest, db: Session = Depends(get_db)):
    """Sync in the background; follow it with GET /api/photos/tasks/{task_id}"""
    try:
        check_sync(db, request.sources, request.targets, request.favorites_only)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))

    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return sync_disks(session, request.sources, request.targets, task, request.conflicts,
                              request.favorites_only)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Sincronizar {', '.join(request.targets)}", run)
    return {"task_id": task_id}


# --- Sending a project of the PC to the backup disks ---

class ProjectTarget(BaseModel):
    volume: str
    path: Optional[str] = None   # folder on the disk for the project; none: the one suggested


class ProjectBackupRequest(BaseModel):
    folder_id: int               # the project (a scanned folder)
    targets: list[ProjectTarget]


def _enqueue_project(request: ProjectBackupRequest, name: str, action) -> dict:
    targets = [(t.volume, t.path) for t in request.targets]

    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return action(session, request.folder_id, targets, task)
        finally:
            session.close()

    return {"task_id": task_queue.enqueue(name, run)}


@router.post("/project/plan")
def project_plan(request: ProjectBackupRequest):
    """What each disk lacks of a project. In the background (it reads the whole project); copies nothing."""
    return _enqueue_project(request, f"Comparar el proyecto {request.folder_id} con los backups", project_backup.preview)


@router.post("/project/check")
def project_check():
    """How much of every project each backup disk has, for the project cards. In the background; copies nothing."""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return project_backup.check_projects(session, task)
        finally:
            session.close()

    return {"task_id": task_queue.enqueue("Comparar los proyectos con los backups", run)}


@router.post("/project/run")
def project_run(request: ProjectBackupRequest):
    """Copy a project to the disks in the background; follow it with GET /api/photos/tasks/{task_id}"""
    if not request.targets:
        raise HTTPException(status_code=400, detail="Elige al menos un disco de destino")
    return _enqueue_project(request, f"Enviar el proyecto {request.folder_id} a los backups", project_backup.send_project)


@router.post("/project/discard")
def project_discard(request: ProjectBackupRequest):
    """
    Discard on the backup disks what was discarded in the project after sending it: to `_papelera/` on the
    connected disks in `targets`, and pending on the others. In the background.
    """
    if not request.targets:
        raise HTTPException(status_code=400, detail="Elige al menos un disco")

    def discard_there(session, folder_id, targets, task):
        return project_backup.discard_on_disks(session, folder_id, [name for name, _ in targets], task)

    return _enqueue_project(request, f"Descartar en los backups lo descartado en el proyecto {request.folder_id}",
                            discard_there)


# --- What the backup disks already have of a project, to take it out of the project ---

class ProjectInBackupRequest(BaseModel):
    folder_id: int
    paths: Optional[list[str]] = None   # inside the project; to restore, none is all of them


def _enqueue_in_backup(name: str, action, *args) -> dict:
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return action(session, *args, task)
        finally:
            session.close()

    return {"task_id": task_queue.enqueue(name, run)}


@router.post("/project/in-backup")
def project_in_backup_find(request: ProjectInBackupRequest):
    """The files of the project the backup disks already have, each with its copies. In the background; changes nothing."""
    return _enqueue_in_backup(f"Buscar lo que ya está en los backups del proyecto {request.folder_id}",
                              project_in_backup.find, request.folder_id)


@router.post("/project/in-backup/remove")
def project_in_backup_remove(request: ProjectInBackupRequest):
    """Move the chosen ones to the project's `cancellate/`, without discarding them on the disks. In the background."""
    if not request.paths:
        raise HTTPException(status_code=400, detail="No has marcado ningún archivo")
    return _enqueue_in_backup(f"Quitar del proyecto {request.folder_id} lo que ya está en los backups",
                              project_in_backup.remove, request.folder_id, request.paths)


@router.post("/project/in-backup/restore")
def project_in_backup_restore(request: ProjectInBackupRequest):
    """Put back in the project what was taken out that way (`paths`, or all of it). In the background."""
    return _enqueue_in_backup(f"Devolver al proyecto {request.folder_id} lo que se quitó por estar en los backups",
                              project_in_backup.restore, request.folder_id, request.paths)


@router.get("/project/{folder_id}/file")
def project_file(folder_id: int, path: str, db: Session = Depends(get_db, scope="function")):
    """A file of the project the gallery does not show (a video)"""
    try:
        return FileResponse(project_in_backup.project_file(db, folder_id, path))
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))


# --- Reducing the videos of a project before sending it ---

@router.get("/project/{folder_id}/videos")
def project_videos_overview(folder_id: int, db: Session = Depends(get_db)):
    """Reduced videos of the project to review, and the originals replaced that still take space"""
    try:
        return project_videos.overview(db, folder_id)
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/project/{folder_id}/videos/candidates")
def project_video_candidates(folder_id: int, db: Session = Depends(get_db)):
    """Videos of the project worth reducing, and how many heavy ones are left alone (`live`, `hdr`)"""
    try:
        found, left = project_videos.candidates(db, folder_id)
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"videos": [asdict(c) for c in found], "left_alone": left}


@router.get("/project/{folder_id}/videos/original/{sha256}")
def project_video_original(folder_id: int, sha256: str, db: Session = Depends(get_db, scope="function")):
    """The original, in the project, of a video being reviewed"""
    try:
        return FileResponse(project_videos.original_file(db, folder_id, sha256))
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))


class ProjectReduceRequest(BaseModel):
    folder_id: int
    shas: Optional[list[str]] = None   # the chosen candidates (default: all of them)


@router.post("/project/videos/reduce")
def reduce_project_videos(request: ProjectReduceRequest):
    """Make the reduced versions in the background; the project does not change until the user chooses"""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return project_videos.reduce_videos(session, request.folder_id, request.shas, task)
        finally:
            session.close()

    return {"task_id": task_queue.enqueue(f"Reducir vídeos del proyecto {request.folder_id}", run)}


class ProjectDecideRequest(BaseModel):
    folder_id: int
    sha256: str
    keep: str   # reduced | original | none


@router.post("/project/videos/decide")
def decide_project_video(request: ProjectDecideRequest, db: Session = Depends(get_db)):
    """Apply the choice to the project at once; what is replaced or not wanted goes to `cancellate/`"""
    try:
        row = project_videos.decide(db, request.folder_id, request.sha256, request.keep)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"sha256": row.original_sha256, "status": row.status}


class ProjectKeepRequest(BaseModel):
    folder_id: int
    shas: list[str]


@router.post("/project/videos/keep")
def keep_project_videos(request: ProjectKeepRequest, db: Session = Depends(get_db)):
    """Leave these candidates as they are, without reducing them: they are not offered again"""
    try:
        return {"kept": project_videos.keep_as_is(db, request.folder_id, request.shas)}
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))


class ProjectOfferRequest(BaseModel):
    folder_id: int
    sha256: str


@router.post("/project/videos/offer-again")
def offer_project_video_again(request: ProjectOfferRequest, db: Session = Depends(get_db)):
    """Take back `keep` (or the choice of the original)"""
    try:
        project_videos.offer_again(db, request.folder_id, request.sha256)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"sha256": request.sha256}


class RepairRequest(BaseModel):
    disk: str            # the disk with the broken files
    source: str          # the disk the good copies are taken from
    path: str = ""
    set_aside: bool = False   # also deal with those that have no good copy: delete if empty, else set aside
    kind: Optional[str] = None   # only photos, videos or other files


@router.post("/repair/plan")
def repair_plan(request: RepairRequest, db: Session = Depends(get_db)):
    """What repairing the broken files of a folder would do. Changes nothing."""
    try:
        plan = plan_repair(db, request.disk, request.source, request.path, request.set_aside, request.kind)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "disk": plan.target, "source": plan.source, "path": plan.folder, "bytes": plan.bytes,
        "repairs": plan.count("replace_damaged"), "intact_elsewhere": plan.intact_elsewhere,
        "set_aside": plan.count("set_aside") - plan.intact_elsewhere,
        "deletes": plan.count("delete_empty"),
        "unrecoverable": [{"path": p, "situation": s, "size": z} for p, s, z in plan.unrecoverable[:500]],
        "unrecoverable_count": len(plan.unrecoverable),
        "unrecoverable_empty": sum(1 for _, situation, _ in plan.unrecoverable if situation == "empty"),
        "actions": [asdict(a) for a in plan.actions[:PLAN_ACTIONS_SHOWN]],
    }


@router.post("/repair/run")
def repair_run(request: RepairRequest):
    """Repair in the background; follow it with GET /api/photos/tasks/{task_id}"""
    _check_kind(request.kind)

    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return repair_folder(session, request.disk, request.source, request.path, request.set_aside, task,
                                 request.kind)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Reparar {request.path or '/'} de {request.disk}", run)
    return {"task_id": task_id}


# --- Reducing videos: candidates, reduce on the PC, choose, apply on the disks ---

@router.get("/videos/candidates")
def video_candidates(volume: str, path: str = "", db: Session = Depends(get_db)):
    """Videos of a folder of a connected disk worth reducing, most space saved first (reads their headers)"""
    try:
        found = video_reduce.candidates(db, volume, path)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"volume": volume, "path": path, "videos": [asdict(c) for c in found]}


class ReduceRequest(BaseModel):
    volume: str
    path: str = ""
    shas: Optional[list[str]] = None   # the chosen candidates (default: all of them)


@router.post("/videos/reduce")
def reduce_videos(request: ReduceRequest):
    """Make the reduced versions on the PC in the background (the disks are only read)"""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return video_reduce.reduce_videos(session, request.volume, request.path, request.shas, task)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Reducir vídeos de {request.path or '/'} en {request.volume}", run)
    return {"task_id": task_id}


@router.get("/videos/overview")
def videos_overview(db: Session = Depends(get_db)):
    """Reduced videos to review, those to put on each disk, and the originals set aside"""
    return video_reduce.overview(db)


@router.get("/videos/reduced/{sha256}")
def get_reduced(sha256: str, db: Session = Depends(get_db, scope="function")):
    """The reduced version (on the PC) of the video with this content"""
    if not SHA256_RE.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="No es un sha256")
    row = db.query(VideoReduction).filter(VideoReduction.original_sha256 == sha256).first()
    if row is None or not video_reduce.work_file(row).is_file():
        raise HTTPException(status_code=404, detail="No hay una versión reducida de este vídeo en el PC")
    return FileResponse(video_reduce.work_file(row), media_type="video/mp4")


class DecideRequest(BaseModel):
    sha256: str
    keep: str   # reduced | original | none (delete both: the video goes to `_papelera/` on every disk)


@router.post("/videos/decide")
def decide_video(request: DecideRequest, db: Session = Depends(get_db)):
    try:
        row = video_reduce.decide(db, request.sha256, request.keep)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"sha256": row.original_sha256, "status": row.status}


@router.post("/videos/accept-all")
def accept_all_videos(db: Session = Depends(get_db)):
    """Keep the reduced version of every video still to review"""
    return {"accepted": video_reduce.accept_all_pending(db)}


@router.post("/videos/reencode")
def reencode_videos():
    """Make again, in the background, the reduced videos made before the current settings (not yet on a disk)"""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return video_reduce.reencode(session, task)
        finally:
            session.close()

    task_id = task_queue.enqueue("Volver a hacer los vídeos reducidos", run)
    return {"task_id": task_id}


@router.post("/videos/apply")
def apply_videos():
    """Put the chosen reduced videos in place of their originals on the connected disks, in the background"""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return video_reduce.apply_reductions(session, task)
        finally:
            session.close()

    task_id = task_queue.enqueue("Poner los vídeos reducidos en los discos", run)
    return {"task_id": task_id}


# --- Freeing space: identical copies inside a disk, and emptying the trash ---

@router.get("/duplicates")
def get_duplicates(volume: str, path: str = "", db: Session = Depends(get_db)):
    """The groups of folders of a disk holding the same files, the largest space first"""
    try:
        groups = catalog_cleanup.duplicate_groups(db, volume, path)
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"volume": volume, "groups": [asdict(g) for g in groups],
            "extra": sum(g.extra for g in groups), "bytes": sum(g.bytes for g in groups)}


class DuplicateChoice(BaseModel):
    folders: list[str]   # a group, as listed
    keep: str            # the folder that keeps the files
    favorites: bool = False   # also mark them as favorites (the other folder was a selection of the best)


class DuplicatesRequest(BaseModel):
    volume: str
    choices: list[DuplicateChoice]


@router.post("/duplicates/remove")
def remove_duplicates(request: DuplicatesRequest):
    """Move the extra identical copies to the trash of the disk, in the background (the disk must be connected)"""
    for choice in request.choices:
        if choice.keep not in choice.folders:
            raise HTTPException(status_code=400, detail=f"«{choice.keep}» no es una de las carpetas del grupo")

    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return catalog_cleanup.remove_duplicates(session, request.volume,
                                                     [c.model_dump() for c in request.choices], task)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Quitar copias idénticas en {request.volume}", run)
    return {"task_id": task_id}


@router.get("/trash")
def get_trash(db: Session = Depends(get_db)):
    """What the trash folders of each disk hold, and what can be deleted for good now"""
    return catalog_cleanup.trash_overview(db)


class VolumeRequest(BaseModel):
    volume: str


@router.get("/gone")
def get_gone(volume: str, db: Session = Depends(get_db)):
    """What a disk had at the last scans and is no longer there (deleted by hand), by folder"""
    try:
        groups = catalog_cleanup.gone_groups(db, volume)
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"volume": volume, "groups": [asdict(g) for g in groups],
            "files": sum(g.files for g in groups), "lost": sum(g.lost for g in groups)}


class ForgetRequest(BaseModel):
    volume: str
    paths: list[str]   # groups, as listed


@router.post("/gone/forget")
def forget_gone(request: ForgetRequest, db: Session = Depends(get_db)):
    """Forget in the catalog the files of these folders that are gone from the disk (deleted on purpose)"""
    try:
        return catalog_cleanup.forget_gone(db, request.volume, request.paths)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/trash/empty")
def empty_trash(request: VolumeRequest):
    """Delete for good, in the background, what can go from the trash folders of a connected disk"""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return catalog_cleanup.empty_trash(session, request.volume, task)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Vaciar la papelera de {request.volume}", run)
    return {"task_id": task_id}


# --- Rescuing what is left of damaged photos with no good copy ---

@router.get("/rescue")
def get_rescue(volume: str, path: str = "", recursive: bool = True, db: Session = Depends(get_db)):
    """The damaged photos of a folder of a disk, with what was rescued of each, if it was tried"""
    try:
        items = photo_rescue.damaged_photos(db, volume, path, recursive)
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))
    counts = {}
    for item in items:
        counts[item.status or "untried"] = counts.get(item.status or "untried", 0) + 1
    return {"volume": volume, "path": normalize_folder(path), "photos": [asdict(i) for i in items], "counts": counts,
            "twins": sum(1 for i in items if i.twin)}


@router.post("/rescue/run")
def rescue_run(request: FolderRequest):
    """Make, in the background, the rescued version of the damaged photos not tried yet (the disk is only read)"""
    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return photo_rescue.rescue_folder(session, request.volume, request.path, request.recursive, task)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Rescatar fotos dañadas de {request.path or '/'} en {request.volume}", run)
    return {"task_id": task_id}


class ChooseRequest(BaseModel):
    shas: list[str]     # of the damaged contents
    keep: bool = True   # keep the rescued version (put on every disk), or leave it


@router.post("/rescue/choose")
def rescue_choose(request: ChooseRequest, db: Session = Depends(get_db)):
    return {"changed": photo_rescue.choose(db, request.shas, request.keep)}


@router.get("/rescue/file/{sha256}")
def get_rescued(sha256: str, db: Session = Depends(get_db, scope="function")):
    """The rescued version (on the PC) of the damaged photo with this content"""
    if not SHA256_RE.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="No es un sha256")
    row = db.query(VideoReduction).filter(VideoReduction.original_sha256 == sha256).first()
    if row is None or row.kind != photo_rescue.RESCUE or not video_reduce.work_file(row).is_file():
        raise HTTPException(status_code=404, detail="No hay una versión rescatada de esta foto en el PC")
    return FileResponse(video_reduce.work_file(row))


class RenameRequest(BaseModel):
    volume: str
    path: str
    name: str


@router.post("/folders/rename")
def rename(request: RenameRequest, db: Session = Depends(get_db)):
    """Rename a folder of a connected disk (only its name)"""
    try:
        moved = rename_folder(db, request.volume, request.path, request.name)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OSError as e:
        raise HTTPException(status_code=409, detail=f"Windows no deja renombrarla: {e}")
    return {"files": moved}


class ValidateRequest(BaseModel):
    a: str
    b: str
    path: str


@router.post("/compare/validate")
def validate(request: ValidateRequest, db: Session = Depends(get_db)):
    """Mark a folder and its pair on the other disk as reviewed, once they hold the same"""
    try:
        return validate_pair(db, request.a, request.b, request.path)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))
