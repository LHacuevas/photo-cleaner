"""
WhatsApp photos: already compressed (no web version) and without EXIF (told apart from the original).
"""

import pytest

from conftest import full_exif, make_scene, wait_for_task
from utils.image_processing import ImageProcessor
from utils.whatsapp import is_whatsapp


@pytest.mark.parametrize("path, expected", [
    ("C:\\Fotos\\WhatsApp Images\\Sent\\foto.jpg", True),
    ("Viaje/Whatsapp/2023/enero/foto.jpg", True),
    ("Viaje/Camera/IMG-20230512-WA0007.jpg", True),
    ("Viaje/Camera/IMG-20230512-WA0007(1).jpg", True),
    ("Viaje/Camera/IMG_20230512_133240.jpg", False),
    ("Viaje/Camera/IOWA0007.jpg", False),
    ("Viaje-WA0001/IMG_20230512_133240.jpg", False),
])
def test_is_whatsapp(path, expected):
    assert is_whatsapp(path) is expected


@pytest.fixture
def mixed(client, tmp_path):
    """An original with EXIF, and the copies WhatsApp made of it: (folder, folder_id, {name: id})"""
    folder = tmp_path / "viaje"
    (folder / "Camera").mkdir(parents=True)
    (folder / "WhatsApp Images" / "Sent").mkdir(parents=True)
    make_scene(0).save(folder / "Camera" / "IMG_20240501_100000.jpg", exif=full_exif(), quality=92)
    make_scene(0).resize((300, 200)).save(folder / "WhatsApp Images" / "Sent" / "IMG-20240501-WA0001.jpg")
    # An original somebody put in the WhatsApp folder
    make_scene(0).save(folder / "WhatsApp Images" / "document.jpg", exif=full_exif(), quality=95)
    response = client.post("/api/folders/scan", json={"path": str(folder), "recursive": True}).json()
    wait_for_task(client, response["analysis_task_id"])
    folder_id = response["folder_id"]
    photos = client.get(f"/api/photos/list/{folder_id}").json()["photos"]
    return folder, folder_id, {p["filename"]: p["id"] for p in photos}


def test_no_web_version_for_compressed_photos(client, mixed, monkeypatch):
    folder, folder_id, ids = mixed
    made = []

    def fake_web_version(source, target, mode="web"):
        made.append(source.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        return True
    monkeypatch.setattr(ImageProcessor, "generate_web_version", fake_web_version)

    result = client.post(f"/api/photos/generate-web/{folder_id}").json()

    assert made == ["IMG_20240501_100000.jpg"]
    assert (result["total"], result["success"]) == (1, 1)
    again = client.post(f"/api/photos/generate-web-async/{folder_id}").json()
    assert again["status"] == "already_exists"
    assert "2 fotos de WhatsApp no la necesitan" in again["message"]


def test_thumbnails_are_still_made_for_whatsapp_photos(client, mixed, monkeypatch):
    _, folder_id, _ = mixed
    monkeypatch.setattr(ImageProcessor, "generate_thumbnail", lambda source, target: True)

    assert client.post(f"/api/photos/generate-thumbs/{folder_id}").json()["total"] == 3


def test_group_tells_the_original_from_the_whatsapp_copy(client, mixed):
    _, folder_id, _ = mixed

    groups = client.post(f"/api/similar/group/{folder_id}").json()["groups"]
    photos = client.get(f"/api/similar/group/{groups[0]['id']}").json()["photos"]

    # The date read from the name of the copy does not count as EXIF
    assert {p["filename"]: (p["is_whatsapp"], p["has_exif"]) for p in photos} == {
        "Camera/IMG_20240501_100000.jpg": (False, True),
        "WhatsApp Images/Sent/IMG-20240501-WA0001.jpg": (True, False),
        "WhatsApp Images/document.jpg": (True, True),
    }
    copy = next(p for p in photos if not p["has_exif"])
    assert copy["date_taken"] is not None
