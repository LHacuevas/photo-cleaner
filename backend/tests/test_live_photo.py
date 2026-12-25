"""
Live Photos: the video goes with its still when it is discarded or taken back, and only that video.
Also the sizes of a project by kind of file, and the HEIC of the disks seen at full size.
"""

import io
import os

import piexif
import pytest
from PIL import Image

from conftest import make_scene, wait_for_task
from database import Photo
from test_catalog import disks, empty_catalog  # noqa: F401 (fixtures)
from test_project_backup import BOTH, project  # noqa: F401 (fixture)
from utils import catalog, project_backup
from utils.live_photo import live_video

ID_1 = b"1A2B3C4D-0000-4000-8000-00000000000A"
ID_2 = b"1A2B3C4D-0000-4000-8000-00000000000B"


def save_still(path, identifier=None, shift=0):
    maker_note = b"Apple iOS\x00\x00\x01MM" + identifier + b"\x00" if identifier else b"none"
    exif = piexif.dump({"Exif": {piexif.ExifIFD.MakerNote: maker_note}})
    if path.suffix.lower() == ".heic":
        make_scene(shift).save(path, format="HEIF", exif=exif)
    else:
        make_scene(shift).save(path, exif=exif, quality=92)


def atom(kind: bytes, content: bytes) -> bytes:
    return (len(content) + 8).to_bytes(4, "big") + kind + content


def save_video(path, identifier=None, frames=b"frames"):
    key = b"com.apple.quicktime.content.identifier" + identifier if identifier else b"com.apple.quicktime.make"
    path.write_bytes(atom(b"ftyp", b"qt  ") + atom(b"mdat", frames) + atom(b"moov", key))


@pytest.fixture
def phone(client, tmp_path):
    """
    An iPhone folder: IMG_1 is a Live Photo; IMG_2 a photo and an ordinary video with its name; IMG_3
    a photo and the video of another Live Photo; IMG_4 a Live Photo kept as HEIC and as JPEG.
    """
    folder = tmp_path / "iphone"
    sub = folder / "100APPLE"
    sub.mkdir(parents=True)
    save_still(sub / "IMG_1.HEIC", ID_1)
    save_video(sub / "IMG_1.MOV", ID_1)
    save_still(sub / "IMG_2.HEIC", shift=20)
    save_video(sub / "IMG_2.MOV")
    save_still(sub / "IMG_3.JPG", ID_1, shift=40)
    save_video(sub / "IMG_3.MOV", ID_2)
    save_still(sub / "IMG_4.HEIC", ID_2, shift=60)
    save_still(sub / "IMG_4.JPG", ID_2, shift=60)
    save_video(sub / "IMG_4.MOV", ID_2)
    scan = client.post("/api/folders/scan", json={"path": str(folder), "recursive": True}).json()
    wait_for_task(client, scan["analysis_task_id"])
    photos = client.get(f"/api/photos/list/{scan['folder_id']}").json()["photos"]
    return folder, scan["folder_id"], {p["filename"].rpartition("/")[2]: p["id"] for p in photos}


def names(folder):
    return set(os.listdir(folder)) if folder.is_dir() else set()


def test_the_video_goes_with_its_live_photo_and_comes_back(client, phone):
    folder, _, ids = phone
    sub, trash = folder / "100APPLE", folder / "cancellate" / "100APPLE"
    video = (sub / "IMG_1.MOV").read_bytes()

    assert client.post(f"/api/photos/delete/{ids['IMG_1.HEIC']}").status_code == 200
    assert not {"IMG_1.HEIC", "IMG_1.MOV"} & names(sub)
    assert {"IMG_1.HEIC", "IMG_1.MOV"} <= names(trash)   # with its name as it was, also its case

    assert client.post(f"/api/photos/restore/{ids['IMG_1.HEIC']}").status_code == 200
    assert {"IMG_1.HEIC", "IMG_1.MOV"} <= names(sub) and not {"IMG_1.HEIC", "IMG_1.MOV"} & names(trash)
    assert (sub / "IMG_1.MOV").read_bytes() == video


def test_a_video_that_only_shares_the_name_stays(client, phone):
    folder, _, ids = phone
    result = client.post("/api/photos/batch-operation", json={
        "photo_ids": [ids["IMG_2.HEIC"], ids["IMG_3.JPG"]], "operation": "delete"})
    assert result.status_code == 200 and result.json()["success"] == 2, result.text
    assert {"IMG_2.MOV", "IMG_3.MOV"} <= names(folder / "100APPLE")
    assert not {"IMG_2.MOV", "IMG_3.MOV"} & names(folder / "cancellate" / "100APPLE")


def test_the_video_stays_while_another_still_of_it_does(client, phone):
    folder, _, ids = phone
    client.post(f"/api/photos/delete/{ids['IMG_4.JPG']}")
    assert {"IMG_4.HEIC", "IMG_4.MOV"} <= names(folder / "100APPLE")
    client.post(f"/api/photos/delete/{ids['IMG_4.HEIC']}")
    assert {"IMG_4.HEIC", "IMG_4.JPG", "IMG_4.MOV"} <= names(folder / "cancellate" / "100APPLE")


def test_a_video_already_in_the_trash_is_not_overwritten(client, phone):
    folder, _, ids = phone
    trash = folder / "cancellate" / "100APPLE"
    trash.mkdir(parents=True)
    (trash / "IMG_1.MOV").write_bytes(b"another one")
    assert client.post(f"/api/photos/delete/{ids['IMG_1.HEIC']}").status_code == 200
    assert (trash / "IMG_1.MOV").read_bytes() == b"another one" and (folder / "100APPLE" / "IMG_1.MOV").is_file()


def test_if_the_video_cannot_be_moved_nothing_is(client, phone, monkeypatch):
    from utils import photo_files
    folder, _, ids = phone
    move = photo_files._move_file

    def locked(source, destination):
        if source.suffix == ".MOV":
            raise PermissionError("in use")
        move(source, destination)

    monkeypatch.setattr(photo_files, "_move_file", locked)
    assert client.post(f"/api/photos/delete/{ids['IMG_1.HEIC']}").status_code == 500
    assert {"IMG_1.HEIC", "IMG_1.MOV"} <= names(folder / "100APPLE")


def test_damaged_videos_are_no_live_photo(tmp_path):
    save_still(tmp_path / "IMG_1.HEIC", ID_1)
    for content in (b"", b"\x00" * 64, b"\x00\x00\x00\x01mdat\xff\xff\xff\xff\xff\xff\xff\xff", os.urandom(500)):
        (tmp_path / "IMG_1.MOV").write_bytes(content)
        assert live_video(tmp_path / "IMG_1.HEIC") is None


def test_the_video_of_a_photo_discarded_after_sending_leaves_the_disks_too(client, db, project):  # noqa: F811
    folder, folder_id, disk_a, disk_b = project
    save_still(folder / "LIVE.HEIC", ID_1, shift=150)
    save_video(folder / "LIVE.MOV", ID_1)
    scan = client.post("/api/folders/scan", json={"path": str(folder), "recursive": True}).json()
    wait_for_task(client, scan["analysis_task_id"])
    project_backup.send_project(db, folder_id, BOTH)
    on_disks = [disk_a / "Fotos/Movil", disk_b / "Pictures/Movil"]
    assert all({"LIVE.HEIC", "LIVE.MOV"} <= names(place) for place in on_disks)

    photo = db.query(Photo).filter_by(folder_id=folder_id, filename="LIVE.HEIC").one()
    client.post(f"/api/photos/delete/{photo.id}")
    db.expire_all()
    found = project_backup.preview(db, folder_id, [])["discards"]
    assert (found["on_disks"], found["videos"]) == (2, 1) and found["disks"] == {"Disco A": 2, "Disco B": 2}
    assert project_backup.discard_on_disks(db, folder_id, ["Disco A", "Disco B"])["trashed"] == 4
    assert not any({"LIVE.HEIC", "LIVE.MOV"} & names(place) for place in on_disks)
    assert {"LIVE.HEIC", "LIVE.MOV"} <= names(disk_a / "_papelera/Fotos/Movil")


def test_sizes_by_kind_of_file(client, phone):
    folder, folder_id, ids = phone
    (folder / "100APPLE" / "IMG_1.AAE").write_bytes(b"x" * 10)
    for place, size in (("thumbs", 20), ("web", 30), ("preferite", 40)):
        (folder / place / "100APPLE").mkdir(parents=True, exist_ok=True)
        (folder / place / "100APPLE" / "a.jpg").write_bytes(b"x" * size)
    (folder / "Thumbs.db").write_bytes(b"x" * 999)
    client.post(f"/api/photos/delete/{ids['IMG_2.HEIC']}")

    # A project inside this one has its own card
    inner = folder / "Viaje"
    inner.mkdir()
    save_still(inner / "x.jpg")
    scan = client.post("/api/folders/scan", json={"path": str(inner)}).json()
    wait_for_task(client, scan["analysis_task_id"])

    data = client.get(f"/api/folders/sizes/{folder_id}").json()
    sizes = data["sizes"]
    sub = folder / "100APPLE"
    assert data["available"] and {kind: s["files"] for kind, s in sizes.items()} == {
        "originals": 4, "videos": 4, "others": 1, "thumbs": 1, "web": 1, "favorites": 1, "discarded": 1}
    assert sizes["originals"]["bytes"] == sum(p.stat().st_size for p in sub.iterdir() if p.suffix in (".HEIC", ".JPG"))
    assert sizes["videos"]["bytes"] == sum(p.stat().st_size for p in sub.glob("*.MOV"))
    assert [sizes[k]["bytes"] for k in ("others", "thumbs", "web", "favorites")] == [10, 20, 30, 40]
    assert data["total"] == sum(s["bytes"] for s in sizes.values())
    assert client.get("/api/folders/sizes/999999").status_code == 404

    folder.rename(folder.with_name("fuera"))
    assert client.get(f"/api/folders/sizes/{folder_id}").json()["available"] is False


def test_heic_on_a_disk_is_seen_at_full_size(client, db, disks):  # noqa: F811 (fixture)
    disk_a, _ = disks
    big = make_scene().resize((3000, 2000))
    big.save(disk_a / "IMG_1.HEIC", format="HEIF")
    (disk_a / "IMG_2.HEIC").write_bytes(b"not a photo")
    before = (disk_a / "IMG_1.HEIC").read_bytes()
    catalog.scan(db, disk_a, name="Disco A")

    seen = client.get("/api/catalog/original", params={"volume": "Disco A", "path": "IMG_1.HEIC"})
    assert seen.status_code == 200 and seen.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(seen.content)) as img:
        assert (img.format, img.size) == ("JPEG", (3000, 2000))
    assert (disk_a / "IMG_1.HEIC").read_bytes() == before

    damaged = client.get("/api/catalog/original", params={"volume": "Disco A", "path": "IMG_2.HEIC"})
    assert damaged.status_code == 422 and "dañado" in damaged.json()["detail"]
