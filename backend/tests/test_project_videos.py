"""
Reducing the videos of a project before sending it: chosen one by one, put in place at once, with the
original kept in cancellate/, and only the reduced one sent to the backup disks.
"""

import subprocess
import threading

import pytest

from conftest import make_scene
from database import Folder, VideoReduction
from test_catalog import disks, empty_catalog  # noqa: F401 (fixtures)
from test_video_reduce import copies_on, copy_to, make_video, sha
from utils import catalog, project_backup, project_videos, video_reduce
from utils.catalog import ASIDE_ORIGINALS, CatalogError, VolumeInfo
from utils.image_processing import ImageProcessor
from utils.video_reduce import worth_reducing

needs_ffmpeg = pytest.mark.skipif(not ImageProcessor.check_ffmpeg(), reason="FFmpeg not available")


@pytest.fixture
def project(db, disks, monkeypatch):  # noqa: F811 (fixture)
    """A folder of the PC with a photo, a heavy video (twice) and a light one; two empty backup disks"""
    disk_a, disk_b = disks
    root = disk_a.parent / "pc" / "Movil"
    root.mkdir(parents=True)
    fake = catalog.volume_info
    monkeypatch.setattr(catalog, 'volume_info', lambda path, size=True: (
        VolumeInfo(root.parent, "SERIAL-PC", "pc", 10**12) if root.parent in [path, *getattr(path, 'parents', [])]
        else fake(path, size)))
    make_scene(0).save(root / "IMG_1.jpg")
    make_video(root / "VID_1.mp4", seconds=2)
    copy_to(root / "VID_1.mp4", root / "otra" / "copia.mp4")
    make_video(root / "VID_2.mp4", noisy=False, seconds=2)
    for disk, name in ((disk_a, "Disco A"), (disk_b, "Disco B")):
        make_scene(200).save(disk / "x.jpg")
        catalog.scan(db, disk, name=name)
    folder = Folder(path=str(root), name="Movil")
    db.add(folder)
    db.commit()
    return root, folder.id, disk_a, disk_b


@needs_ffmpeg
def test_the_reduced_video_takes_the_place_of_the_original_and_is_the_one_sent(client, db, project):
    root, folder_id, disk_a, _ = project
    original, video = (root / "VID_1.mp4").read_bytes(), root / "VID_1.mp4"
    original_sha, mtime = sha(video), video.stat().st_mtime_ns

    found = client.get(f"/api/catalog/project/{folder_id}/videos/candidates").json()
    assert [v["rel_path"] for v in found["videos"]] == ["VID_1.mp4"]   # once, and not the light one
    assert project_videos.reduce_videos(db, folder_id)["pending"] == 1
    assert video.read_bytes() == original   # nothing changes until the user chooses

    # Reviewed in its project, not among the videos of the disks
    overview = client.get(f"/api/catalog/project/{folder_id}/videos").json()
    assert [(v["rel_path"], v["connected"]) for v in overview["pending"]] == [("VID_1.mp4", True)]
    assert video_reduce.overview(db)["pending"] == [] and video_reduce.accept_all_pending(db) == 0
    played = client.get(f"/api/catalog/project/{folder_id}/videos/original/{original_sha}")
    assert played.content == original
    assert project_videos.candidates(db, folder_id)[0] == []

    answer = client.post("/api/catalog/project/videos/decide",
                         json={"folder_id": folder_id, "sha256": original_sha, "keep": "reduced"})
    assert answer.json()["status"] == "accepted"
    db.expire_all()
    row = db.query(VideoReduction).one()
    for name in ("VID_1.mp4", "otra/copia.mp4"):
        assert sha(root / name) == row.reduced_sha256
        assert (root / "cancellate" / ASIDE_ORIGINALS / name).read_bytes() == original
    assert video.stat().st_mtime_ns == mtime
    assert not video_reduce.work_file(row).exists()
    assert project_videos.overview(db, folder_id)["set_aside"] == {"videos": 2, "bytes": 2 * len(original)}

    result = project_backup.send_project(db, folder_id, [("Disco A", "Movil"), ("Disco B", "Movil")])
    assert result["error_count"] == 0 and result["coverage"]["safe"]
    sent = copies_on(db, "Disco A")
    assert sent["Movil/VID_1.mp4"].sha256 == row.reduced_sha256
    assert not any(copy.sha256 == original_sha for copy in sent.values())
    assert catalog.scan(db, disk_a).changed == 0


@needs_ffmpeg
def test_a_disk_that_had_the_original_is_not_sent_it_again_and_gets_the_reduced_one(db, project):
    root, folder_id, disk_a, _ = project
    project_backup.send_project(db, folder_id, [("Disco A", "Movil")])
    original_sha = sha(root / "VID_1.mp4")
    project_videos.reduce_videos(db, folder_id)
    row = project_videos.decide(db, folder_id, original_sha, "reduced")
    assert video_reduce.work_file(row).exists()   # still needed for disk A

    plan = project_backup.preview(db, folder_id, [("Disco A", "Movil")])
    assert plan["plans"][0]["files"] == 0 and plan["coverage"]["disks"]["Disco A"] == plan["coverage"]["files"]
    assert video_reduce.overview(db)["to_apply"]["Disco A"]["videos"] == 1
    assert video_reduce.apply_reductions(db)["replaced"] == 1
    assert sha(disk_a / "Movil" / "VID_1.mp4") == row.reduced_sha256 == sha(root / "VID_1.mp4")


@needs_ffmpeg
def test_keeping_the_original_or_neither(db, project):
    root, folder_id, _, _ = project
    make_video(root / "VID_3.mp4", seconds=3)
    one, three = sha(root / "VID_1.mp4"), sha(root / "VID_3.mp4")
    project_videos.reduce_videos(db, folder_id)
    project_videos.decide(db, folder_id, three, "original")
    assert sha(root / "VID_3.mp4") == three

    row = project_videos.decide(db, folder_id, one, "none")
    assert not (root / "VID_1.mp4").exists() and not (root / "otra" / "copia.mp4").exists()
    assert sha(root / "cancellate" / "VID_1.mp4") == one
    assert not video_reduce.work_file(row).exists()
    assert project_videos.candidates(db, folder_id)[0] == []   # both decided
    with pytest.raises(CatalogError):
        project_videos.decide(db, folder_id, one, "reduced")


@needs_ffmpeg
def test_a_video_left_as_it_is_is_not_offered_again_until_asked(client, db, project, monkeypatch):
    root, folder_id, _, _ = project
    one = sha(root / "VID_1.mp4")
    body = {"folder_id": folder_id, "sha256": one}

    def offered():
        return [v["sha256"] for v in client.get(f"/api/catalog/project/{folder_id}/videos/candidates").json()["videos"]]

    # Also one that could not be reduced
    db.add(VideoReduction(original_sha256=one, status="failed", error="x", folder_id=folder_id, rel_path="VID_1.mp4"))
    db.commit()
    assert offered() == [one]
    keep = client.post("/api/catalog/project/videos/keep", json={"folder_id": folder_id, "shas": [one, "0" * 64]})
    assert keep.json() == {"kept": 1}
    assert offered() == [] and project_videos.reduce_videos(db, folder_id, [one])["pending"] == 0
    seen = client.get(f"/api/catalog/project/{folder_id}/videos").json()
    assert [v["rel_path"] for v in seen["kept"]] == ["VID_1.mp4"]
    assert seen["pending"] == [] and seen["failed"] == []
    assert sha(root / "VID_1.mp4") == one == sha(root / "otra" / "copia.mp4")

    # Sent as it is
    result = project_backup.send_project(db, folder_id, [("Disco A", "Movil")])
    assert result["error_count"] == 0 and copies_on(db, "Disco A")["Movil/VID_1.mp4"].sha256 == one

    assert client.post("/api/catalog/project/videos/offer-again", json=body).status_code == 200
    assert offered() == [one]
    assert client.get(f"/api/catalog/project/{folder_id}/videos").json()["kept"] == []
    assert client.post("/api/catalog/project/videos/offer-again", json=body).status_code == 400

    # Not while videos are being reduced
    with project_videos._reduce_lock:
        assert client.post("/api/catalog/project/videos/keep",
                           json={"folder_id": folder_id, "shas": [one]}).status_code == 400
    assert offered() == [one]


@needs_ffmpeg
def test_if_the_copy_fails_the_original_goes_back(db, project, monkeypatch):
    root, folder_id, _, _ = project
    original_sha = sha(root / "VID_1.mp4")
    project_videos.reduce_videos(db, folder_id)

    def fail(*_):
        raise OSError("disk full")

    with monkeypatch.context() as broken:
        broken.setattr(project_videos, "_copy_verified", fail)
        with pytest.raises(CatalogError):
            project_videos.decide(db, folder_id, original_sha, "reduced")
    assert sha(root / "VID_1.mp4") == original_sha == sha(root / "otra" / "copia.mp4")
    assert project_videos.decide(db, folder_id, original_sha, "reduced").status == "accepted"   # and it can be tried again


@needs_ffmpeg
def test_a_video_still_being_played_is_waited_for(db, project, monkeypatch):
    # Windows does not move an open file, and the page has both versions in its players
    root, folder_id, _, _ = project
    original_sha = sha(root / "VID_1.mp4")
    project_videos.reduce_videos(db, folder_id)
    row = db.query(VideoReduction).one()
    original, reduced = open(root / "VID_1.mp4", "rb"), open(video_reduce.work_file(row), "rb")
    threading.Timer(0.5, original.close).start()
    try:
        assert project_videos.decide(db, folder_id, original_sha, "reduced").status == "accepted"
        assert sha(root / "VID_1.mp4") == row.reduced_sha256
    finally:
        original.close()
        reduced.close()


HEVC = {"codec": "hevc", "width": 1920, "height": 1080, "duration": 10.0, "frames": 300, "pix_fmt": "yuv420p"}


def test_h265_is_only_reduced_in_projects_and_slow_motion_is_allowed_more():
    size = 15_000_000   # 12 Mbps
    assert worth_reducing(HEVC, size) is None
    assert worth_reducing(HEVC, size, ("hevc",)).estimated_size == 9_000_000
    assert worth_reducing({**HEVC, "frames": 2100}, size, ("hevc",)) is None
    assert worth_reducing({**HEVC, "frames": 2100}, 5 * size, ("hevc",)).fps == 210


def test_hdr_videos_and_live_photos_are_left_alone(db, project, monkeypatch):
    root, folder_id, _, _ = project
    uuid = b"12345678-1234-1234-1234-123456789ABC"
    moov = b"com.apple.quicktime.content.identifier" + uuid
    for name in ("LIVE.MOV", "HDR.MOV", "NORMAL.MOV"):
        body = moov if name == "LIVE.MOV" else name.encode()
        (root / name).write_bytes((len(body) + 8).to_bytes(4, "big") + b"moov" + body + b"\0\0\0\0")
    (root / "LIVE.HEIC").write_bytes(b"photo " + uuid)
    (root / "NORMAL.HEIC").write_bytes(b"another photo with the same name")

    def fake_probe(path):
        tiny = {**HEVC, "duration": 0.00001, "frames": None}   # a huge bitrate
        return {**tiny, "pix_fmt": "yuv420p10le"} if path.name == "HDR.MOV" else tiny if path.suffix == ".MOV" else {}

    monkeypatch.setattr(project_videos, "probe", fake_probe)
    monkeypatch.setattr(project_videos, "_by_file", {})
    found, left = project_videos.candidates(db, folder_id)
    assert [c.rel_path for c in found] == ["NORMAL.MOV"]
    assert left == {"live": 1, "hdr": 1}


@needs_ffmpeg
def test_an_h265_video_is_reduced_and_keeps_its_date(db, project):
    root, folder_id, _, _ = project
    source = root / "VID_1.mp4"
    subprocess.run([ImageProcessor.get_ffmpeg_path(), '-nostdin', '-loglevel', 'error', '-i', str(source), '-map_metadata', '0',
                    '-c:v', 'libx265', '-crf', '10', '-x265-params', 'log-level=error', '-tag:v', 'hvc1', '-an', '-y',
                    str(root / "IMG_9.MOV")], check=True, capture_output=True)
    nine = sha(root / "IMG_9.MOV")
    assert "IMG_9.MOV" in [c.rel_path for c in project_videos.candidates(db, folder_id)[0]]
    assert project_videos.reduce_videos(db, folder_id, [nine])["pending"] == 1
    project_videos.decide(db, folder_id, nine, "reduced")
    tags = subprocess.run([ImageProcessor.get_ffmpeg_path(), '-hide_banner', '-i', str(root / "IMG_9.MOV")],
                          capture_output=True, text=True, errors='replace').stderr
    assert "hevc" in tags and "2023-07-01T23:30:56" in tags


def test_an_unknown_project_is_a_404(client):
    assert client.get("/api/catalog/project/999999/videos").status_code == 404
    assert client.get("/api/catalog/project/999999/videos/candidates").status_code == 404
