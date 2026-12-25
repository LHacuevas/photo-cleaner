"""
Date taken read from the file name when the photo has no EXIF date (WhatsApp removes it):
the rule itself, the gallery analysis and the archive catalog.
"""

import os
from datetime import datetime

import piexif
import pytest
from PIL import Image

from conftest import full_exif, make_scene, wait_for_task
from database import Asset, Copy, FolderReview, VideoReduction, Volume, init_db
from utils import catalog
from utils.filename_dates import date_from_filename

# Photo saved (modified) on 2026-01-16 at 21:30, local time of the PC
SAVED = datetime(2026, 1, 16, 21, 30, 5).timestamp()


@pytest.mark.parametrize("name, expected", [
    ("IMG_20260116_195017.jpg", datetime(2026, 1, 16, 19, 50, 17)),
    ("VID_20260116_195017.mp4", datetime(2026, 1, 16, 19, 50, 17)),
    ("PXL_20260116_195017123.jpg", datetime(2026, 1, 16, 19, 50, 17)),
    ("20260116_195017.jpg", datetime(2026, 1, 16, 19, 50, 17)),
    ("Screenshot_2021-04-11-09-18-31-376_com.android.chrome.jpg", datetime(2021, 4, 11, 9, 18, 31)),
    ("WhatsApp Image 2020-04-23 at 20.45.39.jpeg", datetime(2020, 4, 23, 20, 45, 39)),
])
def test_names_with_day_and_time(name, expected):
    assert date_from_filename(name, SAVED) == expected  # the name wins over the file's own date


def test_whatsapp_name_takes_the_time_from_the_file_when_it_is_the_same_day():
    assert date_from_filename("IMG-20260116-WA0003.jpg", SAVED) == datetime(2026, 1, 16, 21, 30, 5)
    assert date_from_filename("IMG-20260116-WA0003(1).jpg", SAVED) == datetime(2026, 1, 16, 21, 30, 5)


def test_whatsapp_name_saved_another_day_or_without_file_date_gives_the_day():
    assert date_from_filename("IMG-20260113-WA0003.jpg", SAVED) == datetime(2026, 1, 13)
    assert date_from_filename("VID-20260113-WA0003.mp4") == datetime(2026, 1, 13)


@pytest.mark.parametrize("name", [
    "IMG_7624.JPG", "100_1695.JPG", "1324074496898.jpg", "20260116.jpg",  # no date, or not a sure one
    "IMG_20261340_195017.jpg", "IMG_20260116_256017.jpg",                  # impossible date or time
    "IMG_18500116_195017.jpg", "IMG-29990116-WA0001.jpg",                  # out of range
])
def test_names_without_a_usable_date(name):
    assert date_from_filename(name, SAVED) is None


def test_gallery_photo_without_exif_date_takes_it_from_its_name(client, tmp_path):
    photo_folder = tmp_path / "phone"
    photo_folder.mkdir()
    make_scene().save(photo_folder / "IMG_20260116_195017.jpg")
    make_scene(5).save(photo_folder / "IMG-20260116-WA0003.jpg")
    os.utime(photo_folder / "IMG-20260116-WA0003.jpg", (SAVED, SAVED))
    make_scene(10).save(photo_folder / "IMG_20200101_000000.jpg", exif=full_exif())  # EXIF says 2024-05-01 10:00

    scan = client.post("/api/folders/scan", json={"path": str(photo_folder)}).json()
    wait_for_task(client, scan["analysis_task_id"])
    photos = client.get(f"/api/photos/list/{scan['folder_id']}", params={"sort": "date"}).json()["photos"]
    dates = {photo["filename"]: client.get(f"/api/photos/get/{photo['id']}").json()["date_taken"] for photo in photos}

    assert dates == {
        "IMG_20260116_195017.jpg": "2026-01-16T19:50:17",
        "IMG-20260116-WA0003.jpg": "2026-01-16T21:30:05",
        "IMG_20200101_000000.jpg": "2024-05-01T10:00:00",  # the EXIF date wins over the name
    }
    assert [photo["filename"] for photo in photos] == [
        "IMG_20200101_000000.jpg", "IMG_20260116_195017.jpg", "IMG-20260116-WA0003.jpg"]


@pytest.fixture
def empty_catalog(db):
    init_db()
    db.query(VideoReduction).delete()
    db.query(FolderReview).delete()
    db.query(Copy).delete()
    db.query(Asset).delete()
    db.query(Volume).delete()
    db.commit()


def test_catalog_photo_and_video_without_date_take_it_from_their_name(db, empty_catalog, tmp_path, monkeypatch):
    disk = tmp_path / "disk"
    disk.mkdir()
    monkeypatch.setattr(catalog, 'volume_info', lambda path, size=True: catalog.VolumeInfo(disk, "SERIAL", "label", 10**12))
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk])
    monkeypatch.setitem(catalog._connected, 'at', None)
    make_scene().save(disk / "IMG-20260116-WA0003.jpg")
    os.utime(disk / "IMG-20260116-WA0003.jpg", (SAVED, SAVED))
    (disk / "VID_20210928_144501.mp4").write_bytes(b"not really a video")
    make_scene(5).save(disk / "IMG_20200101_000000.jpg", exif=piexif.dump(
        {"Exif": {piexif.ExifIFD.DateTimeOriginal: b"2024:05:01 10:00:00"}}))
    Image.new("RGB", (60, 40)).save(disk / "IMG_7624.jpg")

    catalog.scan(db, disk, name="Disco")

    dates = {copy.rel_path: copy.asset.date_taken for copy in db.query(Copy)}
    assert dates == {
        "IMG-20260116-WA0003.jpg": datetime(2026, 1, 16, 21, 30, 5),
        "VID_20210928_144501.mp4": datetime(2021, 9, 28, 14, 45, 1),
        "IMG_20200101_000000.jpg": datetime(2024, 5, 1, 10, 0),
        "IMG_7624.jpg": None,
    }
