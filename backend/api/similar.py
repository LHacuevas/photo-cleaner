"""
Similar Photos API - Detect duplicates and similar photos using perceptual hashing,
and shots of the same scene using the time they were taken
"""

from fastapi import APIRouter, HTTPException, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from collections import defaultdict
from typing import Dict, List, Literal, Optional
import logging

import numpy as np

from database import get_db, Photo, SimilarGroup, PhotoSimilarGroup
from utils.analysis import enqueue_folder_analysis
from utils.photo_files import get_web_file_details, move_photo_variants
from utils.whatsapp import has_exif, is_whatsapp

logger = logging.getLogger(__name__)

router = APIRouter()

# 'similar': nearly the same picture (perceptual hash). 'scene': taken one right after another,
# whatever the pose or the framing. Each mode has its own groups, pending and reviewed.
GroupMode = Literal['similar', 'scene']
SCENE = 'scene'  # group_type of the groups of that mode

# Hash bits (of 64) that may differ between two nearly identical photos
SIMILAR_THRESHOLD = 8
# A longer pause between two photos starts another scene
SCENE_GAP_SECONDS = 10


def _in_mode(mode: GroupMode):
    """Condition for the groups of a mode"""
    return SimilarGroup.group_type == SCENE if mode == SCENE else SimilarGroup.group_type.is_distinct_from(SCENE)


def clear_pending_groups(db: Session, folder_id: int, mode: Optional[GroupMode] = None):
    """
    Forget the folder's unreviewed groups (of one mode, or of both); Compare regroups when none are pending.
    Called whenever the folder's photos or hashes change, so groups never go stale.
    """
    pending_group_ids = [
        group_id for (group_id,) in db.query(SimilarGroup.id).filter(
            SimilarGroup.folder_id == folder_id,
            SimilarGroup.is_reviewed == False,
            *([_in_mode(mode)] if mode else [])
        )
    ]
    if pending_group_ids:
        db.query(PhotoSimilarGroup).filter(
            PhotoSimilarGroup.group_id.in_(pending_group_ids)
        ).delete(synchronize_session=False)
        db.query(SimilarGroup).filter(
            SimilarGroup.id.in_(pending_group_ids)
        ).delete(synchronize_session=False)
        db.commit()


def _is_valid_hash(phash: str) -> bool:
    try:
        int(phash, 16)
        return True
    except (TypeError, ValueError):
        return False


def _hash_array(photos: List[Photo]) -> np.ndarray:
    """64-bit perceptual hashes as a uint64 array (same order as `photos`)"""
    return np.array([int(photo.phash, 16) for photo in photos], dtype=np.uint64)


def _find_groups(hashes: np.ndarray, threshold: int) -> List[List[int]]:
    """
    Greedy grouping by Hamming distance: each photo not grouped yet collects
    every later ungrouped photo within `threshold` bits. Returns index lists.
    Each row is one vectorized XOR + popcount instead of a Python pair loop.
    """
    available = np.ones(len(hashes), dtype=bool)
    groups = []
    
    for i in range(len(hashes)):
        if not available[i]:
            continue
        
        distances = np.bitwise_count(hashes[i + 1:] ^ hashes[i])
        matches = np.flatnonzero(available[i + 1:] & (distances <= threshold)) + i + 1
        
        if len(matches):
            members = [i, *matches.tolist()]
            available[members] = False
            groups.append(members)
    
    return groups


def _taken_order(photo: Photo):
    return photo.date_taken, photo.filename, photo.id


def _has_shot_time(photo: Photo) -> bool:
    """WhatsApp files without EXIF are dated by when they were sent, or just by the day"""
    return photo.date_taken is not None and (has_exif(photo) or not is_whatsapp(photo.filepath))


def _find_scenes(dates: list, gap_seconds: float) -> List[List[int]]:
    """Runs of (sorted) dates in which each one follows the previous within the gap. Index lists"""
    scenes = []
    current = []
    for i, date in enumerate(dates):
        if current and (date - dates[i - 1]).total_seconds() > gap_seconds:
            scenes.append(current)
            current = []
        current.append(i)
    scenes.append(current)
    return [scene for scene in scenes if len(scene) > 1]


def _average_distance(hashes: np.ndarray) -> float:
    """Mean pairwise Hamming distance within a group"""
    pairwise = np.bitwise_count(hashes[:, None] ^ hashes[None, :])
    return float(pairwise[np.triu_indices(len(hashes), k=1)].mean())


@router.post("/analyze/{folder_id}")
def analyze_similar_photos(folder_id: int):
    """
    Compute missing hashes/metadata for the folder in the background.
    Returns the task to poll (an already running analysis is reused); group once it finishes.
    """
    try:
        task_id = enqueue_folder_analysis(folder_id)
        
        if not task_id:
            return {"task_id": None, "message": "Todas las fotos están ya analizadas"}
        
        return {
            "status": "started",
            "task_id": task_id,
            "status_url": f"/api/photos/tasks/{task_id}",
            "message": "Analizando las fotos en segundo plano"
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al empezar el análisis: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/group/{folder_id}")
def group_similar_photos(
    folder_id: int,
    mode: GroupMode = 'similar',
    threshold: int = Query(SIMILAR_THRESHOLD, ge=0, le=64),
    db: Session = Depends(get_db)
):
    """
    Group similar photos based on perceptual hash similarity, or (mode 'scene') the photos
    taken one right after another
    
    threshold: Hamming distance (0-64), for the mode 'similar'
        0-5: Nearly identical (duplicates/burst)
        6-10: Very similar
        11-15: Similar
    """
    try:
        # Re-grouping replaces the pending (unreviewed) groups instead of piling up duplicates
        clear_pending_groups(db, folder_id, mode)

        # Photos already reviewed in a group of this mode are not proposed again
        reviewed_photo_ids = select(PhotoSimilarGroup.photo_id).join(
            SimilarGroup, SimilarGroup.id == PhotoSimilarGroup.group_id
        ).where(
            SimilarGroup.folder_id == folder_id,
            SimilarGroup.is_reviewed == True,
            _in_mode(mode)
        )

        # Get all photos with hashes
        photos = db.query(Photo).filter(
            Photo.folder_id == folder_id,
            Photo.is_deleted == False,
            Photo.phash != None,
            Photo.id.not_in(reviewed_photo_ids)
        ).order_by(Photo.filename, Photo.id).all()  # greedy grouping depends on order
        
        photos = [photo for photo in photos if _is_valid_hash(photo.phash)]
        if mode == SCENE:
            photos = sorted((photo for photo in photos if _has_shot_time(photo)), key=_taken_order)
        
        if len(photos) < 2:
            return {"message": "No hay suficientes fotos para comparar"}
        
        hashes = _hash_array(photos)
        if mode == SCENE:
            groups = _find_scenes([photo.date_taken for photo in photos], SCENE_GAP_SECONDS)
        else:
            groups = _find_groups(hashes, threshold)
        
        # Save groups to database
        saved_groups = []
        
        for members in groups:
            avg_distance = _average_distance(hashes[members])
            
            # Classify group
            if mode == SCENE:
                group_type = SCENE
            elif avg_distance <= 3:
                group_type = 'duplicate'
            elif avg_distance <= 5:
                group_type = 'burst'
            else:
                group_type = 'similar'
            
            similar_group = SimilarGroup(
                folder_id=folder_id,
                similarity_score=avg_distance,
                group_type=group_type
            )
            db.add(similar_group)
            db.flush()  # assigns similar_group.id
            
            db.add_all(
                PhotoSimilarGroup(photo_id=photos[i].id, group_id=similar_group.id)
                for i in members
            )
            
            saved_groups.append({
                "id": similar_group.id,
                "photo_count": len(members),
                "similarity_score": avg_distance,
                "group_type": group_type
            })
        
        db.commit()
        
        return {
            "groups_found": len(saved_groups),
            "photos_grouped": sum(len(members) for members in groups),
            "groups": saved_groups
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al agrupar las fotos parecidas: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _photo_details(p: Photo, web_file: bool = True) -> dict:
    """
    What the review page shows of each photo. web_file: also the size of its web version, which
    means opening the file (13 s for the 3,300 photos of a big project's scenes)
    """
    details = {
        "id": p.id,
        "filename": p.filename,
        "filepath": p.filepath,
        "width": p.width,
        "height": p.height,
        "size": p.size,
        "has_web": p.has_web,
        "phash": p.phash,
        "date_taken": p.date_taken.isoformat() if p.date_taken else None,
        # An original and its WhatsApp copy (no EXIF) must be told apart before deleting one
        "is_whatsapp": is_whatsapp(p.filepath),
        "has_exif": has_exif(p),
        "camera_model": p.camera_model,
        "gps_latitude": p.gps_latitude,
        "is_favorite": p.is_favorite,
        "is_deleted": p.is_deleted
    }
    if web_file:
        details.update(get_web_file_details(p) if p.has_web else {
            "web_size": None,
            "web_width": None,
            "web_height": None
        })
    return details


def _group_members(db: Session, *filters) -> Dict[int, List[Photo]]:
    """Photos of every group that matches, in one query. Scenes go in the order they were taken"""
    members = defaultdict(list)
    rows = db.query(SimilarGroup.id, SimilarGroup.group_type, Photo).join(
        PhotoSimilarGroup, PhotoSimilarGroup.group_id == SimilarGroup.id
    ).join(Photo, Photo.id == PhotoSimilarGroup.photo_id).filter(*filters).order_by(Photo.id)
    scenes = set()
    for group_id, group_type, photo in rows:
        members[group_id].append(photo)
        if group_type == SCENE:
            scenes.add(group_id)
    for group_id in scenes:
        members[group_id].sort(key=_taken_order)
    return members


def _seen_together(photos: List[Photo], reviewed_groups: Dict[int, set]) -> bool:
    """Whether the photos left in a group were already reviewed side by side, in either mode"""
    left = [reviewed_groups.get(photo.id, set()) for photo in photos if not photo.is_deleted]
    return bool(left) and bool(set.intersection(*left))


@router.get("/groups/{folder_id}")
def get_similar_groups(
    folder_id: int,
    only_unreviewed: bool = False,
    mode: Optional[GroupMode] = None,
    include_photos: bool = False,
    db: Session = Depends(get_db)
):
    """
    Get the similar photo groups of a folder, of one mode or of both.

    only_unreviewed: also leaves out the groups whose photos were already reviewed together in
        the other mode. include_photos: with the details of their photos (hundreds of groups
        are then one request), except those of the web versions
    """
    try:
        filters = [SimilarGroup.folder_id == folder_id]
        if only_unreviewed:
            filters.append(SimilarGroup.is_reviewed == False)
        if mode:
            filters.append(_in_mode(mode))
        
        groups = db.query(SimilarGroup).filter(*filters).order_by(SimilarGroup.id).all()
        members = _group_members(db, *filters)
        
        if only_unreviewed:
            reviewed_groups = defaultdict(set)
            for photo_id, group_id in db.query(
                PhotoSimilarGroup.photo_id, PhotoSimilarGroup.group_id
            ).join(SimilarGroup, SimilarGroup.id == PhotoSimilarGroup.group_id).filter(
                SimilarGroup.folder_id == folder_id, SimilarGroup.is_reviewed == True
            ):
                reviewed_groups[photo_id].add(group_id)
            groups = [group for group in groups if not _seen_together(members[group.id], reviewed_groups)]
        
        result = []
        for group in groups:
            photos = members[group.id]
            result.append({
                "id": group.id,
                "photo_count": len(photos),
                "similarity_score": group.similarity_score,
                "group_type": group.group_type,
                "is_reviewed": group.is_reviewed,
                "selected_photo_id": group.selected_photo_id,
                "photo_ids": [photo.id for photo in photos],
                **({"photos": [_photo_details(photo, web_file=False) for photo in photos]} if include_photos else {})
            })
        
        return {
            "total_groups": len(result),
            "groups": result
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al leer los grupos de fotos parecidas: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/group/{group_id}")
def get_group_details(group_id: int, db: Session = Depends(get_db)):
    """Get detailed information about a specific group"""
    try:
        group = db.query(SimilarGroup).filter(SimilarGroup.id == group_id).first()
        
        if not group:
            raise HTTPException(status_code=404, detail="No se encuentra el grupo")
        
        photos = _group_members(db, SimilarGroup.id == group_id)[group_id]
        
        return {
            "id": group.id,
            "similarity_score": group.similarity_score,
            "group_type": group.group_type,
            "is_reviewed": group.is_reviewed,
            "selected_photo_id": group.selected_photo_id,
            "photos": [
                _photo_details(p)
                for p in photos
            ]
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al leer los datos del grupo: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/group/{group_id}/select/{photo_id}")
def select_best_photo(
    group_id: int,
    photo_id: int,
    delete_others: bool = False,
    db: Session = Depends(get_db)
):
    """
    Select the best photo from a group
    Optionally delete the others
    """
    try:
        group = db.query(SimilarGroup).filter(SimilarGroup.id == group_id).first()
        
        if not group:
            raise HTTPException(status_code=404, detail="No se encuentra el grupo")
        
        group_photo_ids = [
            pid for (pid,) in db.query(PhotoSimilarGroup.photo_id).filter(
                PhotoSimilarGroup.group_id == group_id
            )
        ]
        if photo_id not in group_photo_ids:
            raise HTTPException(status_code=400, detail="La foto no pertenece a este grupo")
        
        # Mark group as reviewed and set selected photo
        group.is_reviewed = True
        group.selected_photo_id = photo_id
        
        deleted_count = 0
        if delete_others:
            photos_to_delete = db.query(Photo).filter(
                Photo.id.in_(group_photo_ids),
                Photo.id != photo_id,
                Photo.is_deleted == False
            ).all()
            
            # Same non-destructive move as the regular delete (original + thumbs/web/preferite).
            # Each move either completes or is undone, so the ones that worked are committed
            # even if another fails; the group then stays pending so it can be finished later.
            failed = []
            for photo in photos_to_delete:
                try:
                    move_photo_variants(photo, True)
                    deleted_count += 1
                except Exception as e:
                    logger.error(f"Error al borrar {photo.filename} del grupo {group_id}: {e}")
                    failed.append(photo.filename)

            if failed:
                group.is_reviewed = False
                group.selected_photo_id = None
                db.commit()
                raise HTTPException(
                    status_code=409,
                    detail=f"{deleted_count} borradas; no se han podido borrar: {', '.join(failed)}"
                )
        
        db.commit()
        
        return {
            "group_id": group_id,
            "selected_photo_id": photo_id,
            "deleted_count": deleted_count
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al elegir la mejor foto: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/group/{group_id}/skip")
def skip_group(group_id: int, db: Session = Depends(get_db)):
    """Mark group as reviewed without selecting a photo"""
    try:
        group = db.query(SimilarGroup).filter(SimilarGroup.id == group_id).first()
        
        if not group:
            raise HTTPException(status_code=404, detail="No se encuentra el grupo")
        
        group.is_reviewed = True
        db.commit()
        
        return {
            "group_id": group_id,
            "is_reviewed": True
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al saltar el grupo: {e}")
        raise HTTPException(status_code=500, detail=str(e))
