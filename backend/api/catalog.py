"""
Catalog API - the archive disks seen folder by folder: space, average size per photo, on how
many backup disks the photos are, the user's review marks and the history of catalog.py runs.

Read-only for the disks: the only thing written is the review mark, in the catalog.
"""

import re
from dataclasses import asdict
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import VideoReduction, Volume, get_db
from utils import video_reduce
from utils.catalog import (BOTH, CatalogError, check_kind, connected_roots, ensure_video_thumbnail, folder_comparison,
                           folder_tree, normalize_folder, open_in_explorer, original_path, set_folder_review, thumb_path, volume_statuses)

SHA256_RE = re.compile(r'[0-9a-f]{64}')
from utils.catalog_runs import recent_runs
from utils.catalog_sync import (check_sync, copy_folder, free_space, plan_copy, plan_repair, plan_sync, rename_folder,
                                repair_folder, sync_disks, validate_pair)
from utils.task_queue import task_queue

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
        raise HTTPException(status_code=400, detail="Not a sha256")
    path = thumb_path(sha256)
    if not path.is_file() and not ensure_video_thumbnail(db, sha256):
        raise HTTPException(status_code=404, detail="No thumbnail for this content (a damaged file, "
                                                    "or a video whose disk is not connected)")
    # Named after its content: it never changes
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=31536000, immutable"})


# Endpoints that send files take their session with scope="function": it is closed as soon as the
# file is found, not when the response ends. A video read from a USB disk streams for minutes, and
# every seek in the player is a new request: holding a connection each ran the pool dry.
@router.get("/original")
def get_original(volume: str, path: str, db: Session = Depends(get_db, scope="function")):
    """A catalogued file at full size, read from its disk if it is connected (nothing is written)"""
    try:
        return FileResponse(original_path(db, volume, path))
    except CatalogError as e:
        raise HTTPException(status_code=404, detail=str(e))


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

    task_id = task_queue.enqueue(f"Copy {request.path or '/'} from {request.source}", run)
    return {"task_id": task_id}


class SyncRequest(BaseModel):
    sources: list[str]    # the disks that give, in order of preference: the first sets where new folders go
    targets: list[str]    # the disks that receive what they lack of the others
    conflicts: bool = False


@router.post("/sync/plan")
def sync_plan(request: SyncRequest, db: Session = Depends(get_db)):
    """What each target lacks of the sources and where it would come from. Changes nothing."""
    result = []
    try:
        check_sync(db, request.sources, request.targets)
        for target in request.targets:
            plans = plan_sync(db, request.sources, target, request.conflicts)
            actions = [{**asdict(a), "source": p.source} for p in plans for a in p.actions]
            skipped = {}
            for p in plans:
                for reason, count in p.skipped.items():
                    skipped[reason] = skipped.get(reason, 0) + count
            result.append({
                "target": target, "free": free_space(db, target),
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
    return {"sources": request.sources, "plans": result}


@router.post("/sync/run")
def sync_run(request: SyncRequest, db: Session = Depends(get_db)):
    """Sync in the background; follow it with GET /api/photos/tasks/{task_id}"""
    try:
        check_sync(db, request.sources, request.targets)
    except CatalogError as e:
        raise HTTPException(status_code=400, detail=str(e))

    def run(task=None):
        from database import SessionLocal
        session = SessionLocal()
        try:
            return sync_disks(session, request.sources, request.targets, task, request.conflicts)
        finally:
            session.close()

    task_id = task_queue.enqueue(f"Sync {', '.join(request.targets)}", run)
    return {"task_id": task_id}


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

    task_id = task_queue.enqueue(f"Repair {request.path or '/'} of {request.disk}", run)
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

    task_id = task_queue.enqueue(f"Reduce videos of {request.path or '/'} on {request.volume}", run)
    return {"task_id": task_id}


@router.get("/videos/overview")
def videos_overview(db: Session = Depends(get_db)):
    """Reduced videos to review, those to put on each disk, and the originals set aside"""
    return video_reduce.overview(db)


@router.get("/videos/reduced/{sha256}")
def get_reduced(sha256: str, db: Session = Depends(get_db, scope="function")):
    """The reduced version (on the PC) of the video with this content"""
    if not SHA256_RE.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Not a sha256")
    row = db.query(VideoReduction).filter(VideoReduction.original_sha256 == sha256).first()
    if row is None or not video_reduce.work_file(row).is_file():
        raise HTTPException(status_code=404, detail="No reduced version of this video on the PC")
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

    task_id = task_queue.enqueue("Make the reduced videos again", run)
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

    task_id = task_queue.enqueue("Put the reduced videos on the disks", run)
    return {"task_id": task_id}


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
