"""
Rescuing damaged photos with no good copy: the sharp part that still decodes, the rest from the
preview kept in the EXIF; chosen by the user, then put on every disk with the damaged file set aside.
"""

import io
from pathlib import Path

import piexif
import pytest
from PIL import Image, ImageChops, ImageStat

from conftest import full_exif, make_scene
from test_catalog import _copy_file, disks, empty_catalog, three_disks  # noqa: F401 (fixtures)
from utils import catalog, catalog_favorites, photo_reduce, photo_rescue, video_reduce


@pytest.fixture(autouse=True)
def work_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(video_reduce, 'WORK_DIR', tmp_path / "work")
    monkeypatch.setattr(photo_rescue, 'WORK_DIR', tmp_path / "work")


def photo_with_preview(seed: int = 0) -> bytes:
    """A camera JPEG (1600 x 1200) with a 160 x 120 preview inside its EXIF"""
    picture = make_scene(seed).resize((1600, 1200))
    small = io.BytesIO()
    picture.resize((160, 120)).save(small, "JPEG", quality=80)
    exif = piexif.load(full_exif())
    exif["1st"] = {piexif.ImageIFD.JPEGInterchangeFormat: 0, piexif.ImageIFD.JPEGInterchangeFormatLength: 0}
    exif["thumbnail"] = small.getvalue()
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=90, exif=piexif.dump(exif))
    return out.getvalue()


def cut(data: bytes, share: float) -> bytes:
    return data[:int(len(data) * share)]


def overwrite(data: bytes, start: float) -> bytes:
    """A stretch of the data overwritten by another file's (as an old disk does)"""
    at = int(len(data) * start)
    return data[:at] + bytes((i * 37) % 251 for i in range(len(data) - at))


def test_what_is_left_is_rescued_and_the_rest_comes_from_the_preview():
    whole = photo_with_preview()
    original = Image.open(io.BytesIO(whole)).convert("L")

    rescued = photo_rescue.rescue_image(cut(whole, 0.5))
    assert rescued.method == photo_rescue.PARTIAL_PREVIEW and rescued.image.size == (1600, 1200)
    assert 0.3 < rescued.share < 0.7
    assert piexif.load(rescued.exif)["0th"][piexif.ImageIFD.Make] == b"TestCam"   # date, camera, GPS kept
    # The top is the real picture, the bottom close to it (blurry): nothing grey is left
    top, bottom = (0, 0, 1600, 300), (0, 900, 1600, 1200)
    for box, limit in ((top, 6), (bottom, 40)):
        difference = ImageChops.difference(original.crop(box), rescued.image.convert("L").crop(box))
        assert ImageStat.Stat(difference).mean[0] < limit

    garbled = photo_rescue.rescue_image(overwrite(whole, 0.6))
    assert garbled.method == photo_rescue.PARTIAL_PREVIEW and garbled.share < 0.75

    # The start of the picture lost: only the preview, enlarged
    after_preview = whole.find(b"\xff\xd9")   # the end of the preview, inside the EXIF
    header_only = whole[:whole.find(b"\xff\xdb", after_preview)] + b"\x00" * 5000
    preview = photo_rescue.rescue_image(header_only)
    assert preview.method == photo_rescue.PREVIEW and max(preview.image.size) == photo_rescue.PREVIEW_SIDE

    # Without a preview: the sharp part, grey below
    plain = io.BytesIO()
    make_scene(3).resize((800, 600)).save(plain, "JPEG", quality=90)
    partial = photo_rescue.rescue_image(cut(plain.getvalue(), 0.5))
    assert partial.method == photo_rescue.PARTIAL and partial.share < 0.8

    assert photo_rescue.rescue_image(b"\x00" * 1000 + b"not a photo") is None


def test_a_rescued_photo_is_chosen_and_put_on_every_disk_with_the_damaged_one_set_aside(db, disks):  # noqa: F811
    disk_a, disk_b = disks
    damaged = cut(photo_with_preview(), 0.6)
    for disk, folder in ((disk_a, "Fotos/Lisboa"), (disk_b, "Viaje Lisboa")):
        (disk / folder).mkdir(parents=True)
        (disk / folder / "IMG_0439.JPG").write_bytes(damaged)
        (disk / folder / "IMG_0440.JPG").write_bytes(b"\x00" * 10 + b"nothing left")
    make_scene(9).save(disk_b / "Viaje Lisboa" / "IMG_0441.JPG")   # a photo that is fine
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    listed = {Path(d.rel_path).name: d for d in photo_rescue.damaged_photos(db, "Disco A")}
    assert set(listed) == {"IMG_0439.JPG", "IMG_0440.JPG"} and not any(d.twin for d in listed.values())
    result = photo_rescue.rescue_folder(db, "Disco A", "Fotos")
    assert (result["rescued"], result["nothing"], result[photo_rescue.PARTIAL_PREVIEW]) == (1, 1, 1)
    (item,) = [d for d in photo_rescue.damaged_photos(db, "Disco A") if d.status == "pending"]
    assert item.method == photo_rescue.PARTIAL_PREVIEW and 0.3 < item.share < 0.8
    assert catalog.thumb_path(item.rescued_sha256).exists()
    assert photo_rescue.rescue_folder(db, "Disco A")["rescued"] == 0   # not tried again

    assert photo_rescue.choose(db, [item.sha256], True) == 1
    changes = photo_reduce.pending_changes(db)
    assert {name: c["rescue"] for name, c in changes.items()} == {"Disco A": 1, "Disco B": 1}

    applied = video_reduce.apply_reductions(db)
    assert (applied["replaced"], applied["errors"]) == (2, [])
    for disk, folder in ((disk_a, "Fotos/Lisboa"), (disk_b, "Viaje Lisboa")):
        with Image.open(disk / folder / "IMG_0439.JPG") as image:
            image.load()   # opens whole now
            assert image.size == (1600, 1200)
        assert (disk / "_dañados" / folder / "IMG_0439.JPG").read_bytes() == damaged   # kept, not deleted
    shown = {Path(f.rel_path).name: f for f in catalog_favorites.folder_files(db, "Disco B", "Viaje Lisboa")}
    assert shown["IMG_0439.JPG"].reduced == "rescued" and "IMG_0440.JPG" not in shown
    assert photo_rescue.choose(db, [item.sha256], False) == 0   # on the disks: no going back from here
    rescan = catalog.scan(db, disk_b)
    assert (rescan.new, rescan.changed, rescan.missing) == (0, 0, 0)


def test_a_damaged_photo_with_a_likely_good_copy_elsewhere_says_so(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    whole = photo_with_preview()
    (disk_a / "Irlanda").mkdir()
    (disk_a / "Irlanda" / "IM005264.JPG").write_bytes(cut(whole, 0.5))
    (disk_b / "Irlanda").mkdir()
    (disk_b / "Irlanda" / "IM005264.JPG").write_bytes(whole)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    (item,) = photo_rescue.damaged_photos(db, "Disco A")
    assert "Disco B" in item.twin


def test_rescue_api(client, db, disks):  # noqa: F811 (fixture)
    disk_a, _ = disks
    (disk_a / "X").mkdir()
    (disk_a / "X" / "IMG_1.jpg").write_bytes(cut(photo_with_preview(), 0.5))
    catalog.scan(db, disk_a, name="Disco A")
    from utils.task_queue import task_queue
    task_id = client.post("/api/catalog/rescue/run", json={"volume": "Disco A", "path": "", "recursive": True}).json()["task_id"]
    task = task_queue.get_task(task_id)
    assert task.done.wait(20) and task.result["rescued"] == 1
    listed = client.get("/api/catalog/rescue", params={"volume": "Disco A"}).json()
    (photo,) = listed["photos"]
    assert listed["counts"] == {"pending": 1}
    image = client.get(f"/api/catalog/rescue/file/{photo['sha256']}")
    assert image.status_code == 200 and image.content[:2] == b"\xff\xd8"
    chosen = client.post("/api/catalog/rescue/choose", json={"shas": [photo["sha256"]], "keep": True}).json()
    assert chosen == {"changed": 1}
