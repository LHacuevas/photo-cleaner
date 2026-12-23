"""
Reducing videos: candidates by bitrate, reduced on the PC, the user's choice, and the reduced file put in
place of the original on every disk, as a variant of the same video.
"""

import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from database import Copy, VideoReduction, Volume
from test_catalog import disks, empty_catalog  # noqa: F401 (fixtures)
from utils import catalog, catalog_sync, video_reduce
from utils.catalog import CatalogError
from utils.image_processing import ImageProcessor
from utils.task_queue import task_queue

pytestmark = pytest.mark.skipif(not ImageProcessor.check_ffmpeg(), reason="FFmpeg not available")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_video(path: Path, noisy: bool = True, seconds: int = 3):
    """noisy: a heavy video (high bitrate for its size), worth reducing; else a light one"""
    path.parent.mkdir(parents=True, exist_ok=True)
    source = f'testsrc2=size=640x360:rate=25:duration={seconds}' + (',noise=alls=30:allf=t' if noisy else '')
    quality = ['-qp', '8'] if noisy else ['-crf', '35']
    subprocess.run([ImageProcessor.get_ffmpeg_path(), '-nostdin', '-loglevel', 'error', '-f', 'lavfi', '-i', source,
                    '-f', 'lavfi', '-i', f'sine=frequency=440:duration={seconds}', '-c:v', 'libx264', *quality,
                    '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest',
                    '-metadata', 'creation_time=2023-07-01T23:30:56Z', '-y', str(path)],
                   check=True, capture_output=True)
    os.utime(path, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))


def copy_to(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source.read_bytes())
    os.utime(target, ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns))


def copies_on(db, name):
    volume = db.query(Volume).filter_by(name=name).one()
    return {c.rel_path: c for c in db.query(Copy).filter_by(volume_id=volume.id)}


@pytest.fixture
def two_disks_with_a_video(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    make_video(disk_a / "Viaje" / "VID_1.mp4")
    make_video(disk_a / "Viaje" / "VID_2.mp4", noisy=False)
    copy_to(disk_a / "Viaje" / "VID_1.mp4", disk_b / "Copia" / "VID_1.mp4")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    return disk_a, disk_b


def test_reduce_choose_and_put_it_on_every_disk(db, two_disks_with_a_video):
    disk_a, disk_b = two_disks_with_a_video
    original = disk_a / "Viaje" / "VID_1.mp4"
    original_sha, original_bytes, mtime = sha(original), original.read_bytes(), original.stat().st_mtime_ns

    found = video_reduce.candidates(db, "Disco A", "Viaje")
    assert [(c.rel_path, c.disks) for c in found] == [("Viaje/VID_1.mp4", 2)]   # the light VID_2 is not worth it
    assert found[0].estimated_size < found[0].size

    counts = video_reduce.reduce_videos(db, "Disco A", "Viaje")
    assert counts["pending"] == 1 and counts["saved_bytes"] > 0
    row = db.query(VideoReduction).one()
    assert row.status == "pending" and row.reduced_size < row.original_size
    assert video_reduce.work_file(row).is_file() and catalog.thumb_path(row.reduced_sha256).is_file()
    assert original.read_bytes() == original_bytes   # the disks were only read

    video_reduce.decide(db, original_sha, "reduced")
    assert video_reduce.candidates(db, "Disco A") == []   # decided: not offered again
    assert video_reduce.overview(db)["to_apply"]["Disco B"]["videos"] == 1

    result = video_reduce.apply_reductions(db)
    assert result["replaced"] == 2 and result["errors"] == []
    for disk, rel_path in ((disk_a, "Viaje/VID_1.mp4"), (disk_b, "Copia/VID_1.mp4")):
        assert sha(disk / rel_path) == row.reduced_sha256 and (disk / rel_path).stat().st_mtime_ns == mtime
        assert (disk / catalog.ASIDE_ORIGINALS / rel_path).read_bytes() == original_bytes   # set aside, not deleted
    reduced = copies_on(db, "Disco A")["Viaje/VID_1.mp4"]
    set_aside = copies_on(db, "Disco A")[f"{catalog.ASIDE_ORIGINALS}/Viaje/VID_1.mp4"]
    assert reduced.variant == "reducida" and reduced.asset_id == set_aside.asset_id   # the same video
    assert not video_reduce.work_file(row).exists()   # on every disk now: the PC copy is not needed

    # Both disks still have the same videos, and a rescan finds what was recorded
    root = catalog.folder_comparison(db, "Disco A", "Disco B").folders[0]
    assert (root.only, root.both) == (1, 1)   # VID_2 was only on A from the start
    assert (catalog.scan(db, disk_a).new, catalog.scan(db, disk_a).changed) == (0, 0)
    assert video_reduce.overview(db)["set_aside"]["Disco A"]["videos"] == 1
    with pytest.raises(CatalogError):
        video_reduce.decide(db, original_sha, "original")   # already on the disks


def test_a_disk_connected_later_gets_it_and_the_original_is_not_copied_meanwhile(db, disks, monkeypatch):  # noqa: F811
    disk_a, disk_b = disks
    make_video(disk_a / "Viaje" / "VID_1.mp4")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    video_reduce.reduce_videos(db, "Disco A")
    row = db.query(VideoReduction).one()
    video_reduce.decide(db, row.original_sha256, "reduced")

    # Chosen but not put in place yet: the original is not copied to B
    plan = catalog_sync.plan_copy(db, "Disco A", "Disco B")
    assert plan.actions == [] and sum(plan.skipped.values()) == 1

    video_reduce.apply_reductions(db)
    plan = catalog_sync.plan_copy(db, "Disco A", "Disco B")
    assert [(a.source_path, a.sha256) for a in plan.actions] == [("Viaje/VID_1.mp4", row.reduced_sha256)]
    catalog_sync.run_copy(db, plan)
    on_b = copies_on(db, "Disco B")["Viaje/VID_1.mp4"]
    assert on_b.variant == "reducida" and on_b.asset_id == copies_on(db, "Disco A")["Viaje/VID_1.mp4"].asset_id

    # A disk with the original, scanned later, is told apart: it still has to get the reduced one
    copy_to(disk_a / catalog.ASIDE_ORIGINALS / "Viaje" / "VID_1.mp4", disk_b / "Otra" / "VID_1.mp4")
    catalog.scan(db, disk_b)
    assert video_reduce.overview(db)["to_apply"]["Disco B"] == {
        "videos": 1, "bytes": row.original_size, "saves": row.original_size - row.reduced_size,
        "trash": 0, "trash_bytes": 0, "connected": True}


def test_deleting_both_moves_the_video_to_the_trash_of_every_disk(db, disks, monkeypatch):  # noqa: F811
    disk_a, disk_b = disks
    make_video(disk_a / "Viaje" / "VID_1.mp4")
    copy_to(disk_a / "Viaje" / "VID_1.mp4", disk_b / "Copia" / "VID_1.mp4")
    make_video(disk_a / "Viaje" / "VID_3.mp4", seconds=2)   # another video, only on A, for the copy check
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    video_reduce.reduce_videos(db, "Disco A")
    one, three = (db.query(VideoReduction).filter(VideoReduction.rel_path == f"Viaje/{name}").one()
                  for name in ("VID_1.mp4", "VID_3.mp4"))
    original = (disk_a / "Viaje" / "VID_1.mp4").read_bytes()

    video_reduce.decide(db, one.original_sha256, "none")
    video_reduce.decide(db, three.original_sha256, "none")
    assert catalog_sync.plan_copy(db, "Disco A", "Disco B").actions == []   # not copied anywhere
    video_reduce.decide(db, three.original_sha256, "original")   # changed my mind about this one
    assert [a.source_path for a in catalog_sync.plan_copy(db, "Disco A", "Disco B").actions] == ["Viaje/VID_3.mp4"]
    assert video_reduce.overview(db)["to_apply"]["Disco B"]["trash"] == 1

    # Disk B unplugged: only A's copy goes now, B's when it is connected
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a])
    monkeypatch.setitem(catalog._connected, 'at', None)
    result = video_reduce.apply_reductions(db)
    assert (result["trashed"], result["replaced"], result["errors"]) == (1, 0, [])
    assert not (disk_a / "Viaje" / "VID_1.mp4").exists()
    assert (disk_a / catalog.ASIDE_TRASH / "Viaje" / "VID_1.mp4").read_bytes() == original   # moved, not deleted
    assert not video_reduce.work_file(one).exists() and not video_reduce.work_file(three).exists()
    with pytest.raises(CatalogError):
        video_reduce.decide(db, one.original_sha256, "original")   # already in a trash: by hand

    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a, disk_b])
    monkeypatch.setitem(catalog._connected, 'at', None)
    assert video_reduce.apply_reductions(db)["trashed"] == 1
    assert (disk_b / catalog.ASIDE_TRASH / "Copia" / "VID_1.mp4").is_file()
    overview = video_reduce.overview(db)
    assert overview["to_apply"] == {} and overview["trash"]["Disco B"]["videos"] == 1
    # The trash does not count as a difference between the disks
    assert catalog.folder_comparison(db, "Disco B", "Disco A").folders[0].only == 0


def keyframes(path: Path) -> list:
    out = subprocess.run([video_reduce._ffprobe(), '-v', 'error', '-select_streams', 'v:0', '-skip_frame', 'nokey',
                          '-show_entries', 'frame=pts_time', '-of', 'csv=p=0', str(path)],
                         capture_output=True, text=True, check=True).stdout
    return sorted(float(t) for t in out.split())


def test_reduced_videos_can_be_jumped_through_and_are_made_again_until_put_on_a_disk(db, disks):  # noqa: F811
    disk_a, _ = disks
    make_video(disk_a / "Viaje" / "VID_1.mp4", seconds=6)
    make_video(disk_a / "Viaje" / "VID_3.mp4", seconds=4)
    catalog.scan(db, disk_a, name="Disco A")
    video_reduce.reduce_videos(db, "Disco A")
    one, three = (db.query(VideoReduction).filter(VideoReduction.rel_path == f"Viaje/{name}").one()
                  for name in ("VID_1.mp4", "VID_3.mp4"))
    # 6 s at 25 fps: a keyframe every 60 frames (2.4 s), so a player can jump anywhere at once
    assert keyframes(video_reduce.work_file(one)) == pytest.approx([0, 2.4, 4.8], abs=0.05)

    assert video_reduce.reencode(db)["redone"] == 0   # made with the current settings already
    for row in (one, three):
        row.encoder = "hevc_qsv"   # as if made before them
    db.commit()
    assert video_reduce.overview(db)["outdated"] == 2
    video_reduce.decide(db, three.original_sha256, "reduced")
    video_reduce.apply_reductions(db)   # VID_3's reduced file is on the disk now: it is not made again
    assert video_reduce.overview(db)["outdated"] == 1
    counts = video_reduce.reencode(db)
    assert (counts["redone"], counts["failed"]) == (1, 0)
    db.refresh(one)
    assert video_reduce.work_file(one).is_file() and one.reduced_sha256 == sha(video_reduce.work_file(one))
    assert one.encoder.endswith(video_reduce.MADE_WITH) and video_reduce.reencode(db)["redone"] == 0
    assert video_reduce.overview(db)["outdated"] == 0
    assert catalog.thumb_path(one.reduced_sha256).is_file()


def test_keeping_the_original_leaves_the_disks_alone(client, db, two_disks_with_a_video):
    disk_a, _ = two_disks_with_a_video
    original = disk_a / "Viaje" / "VID_1.mp4"
    before = original.read_bytes()

    response = client.post("/api/catalog/videos/reduce", json={"volume": "Disco A", "path": "Viaje"})
    task = task_queue.get_task(response.json()["task_id"])
    assert task.done.wait(120) and task.result["pending"] == 1
    overview = client.get("/api/catalog/videos/overview").json()
    pending = overview["pending"][0]
    assert pending["rel_path"] == "Viaje/VID_1.mp4" and pending["connected"]
    reduced = client.get(f"/api/catalog/videos/reduced/{pending['original_sha256']}")
    assert reduced.status_code == 200 and len(reduced.content) == pending["reduced_size"]

    decided = client.post("/api/catalog/videos/decide", json={"sha256": pending["original_sha256"], "keep": "original"})
    assert decided.json()["status"] == "rejected"
    assert video_reduce.apply_reductions(db)["replaced"] == 0
    assert original.read_bytes() == before
    assert client.post("/api/catalog/videos/decide", json={"sha256": "0" * 64, "keep": "reduced"}).status_code == 400
