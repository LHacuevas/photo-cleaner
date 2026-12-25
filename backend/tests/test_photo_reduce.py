"""
Minimizing a reviewed folder and discarding photos: decided once in the catalog, applied on every
disk, also on a disk that already had the folder complete and is connected later (Sync does it).
"""

import os
import random
from pathlib import Path

import piexif
import pytest
from PIL import Image

from test_catalog import _copy_file, disks, empty_catalog, exif_with_offset, three_disks  # noqa: F401 (fixtures)
from test_catalog_sync import ALL, three_connected  # noqa: F401 (fixture)
from utils import catalog, catalog_favorites, catalog_sync, photo_reduce, video_reduce
from utils.catalog import CatalogError


@pytest.fixture(autouse=True)
def work_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(video_reduce, 'WORK_DIR', tmp_path / "work")
    monkeypatch.setattr(photo_reduce, 'WORK_DIR', tmp_path / "work")


def big_photo(path: Path, seed: int):
    """A camera-sized JPEG (3200 x 2000, about 5 MB) with EXIF, different for each `seed`"""
    path.parent.mkdir(parents=True, exist_ok=True)
    noise = random.Random(seed).randbytes(800 * 500 * 3)
    Image.frombytes("RGB", (800, 500), noise).resize((3200, 2000), Image.BILINEAR).save(
        path, quality=98, exif=exif_with_offset())


def fill(disk_a: Path, others: list):
    """On A and on each other disk: IMG_1 (to be the favorite), IMG_2 (minimized), IMG_3 (discarded)"""
    roma = disk_a / "Fotos" / "Roma"
    for n in (1, 2, 3):
        big_photo(roma / f"IMG_{n}.jpg", n)
    for other in others:
        for n in (1, 2, 3):
            _copy_file(roma / f"IMG_{n}.jpg", other / "Viaje Roma" / f"IMG_{n}.jpg")
    return roma


def by_name(db, volume, path):
    return {Path(f.rel_path).name: f for f in catalog_favorites.folder_files(db, volume, path)}


def decide(db):
    """Favorite IMG_1, discard IMG_3, minimize the folder on A"""
    files = by_name(db, "Disco A", "Fotos/Roma")
    catalog_favorites.set_favorite(db, [files["IMG_1.jpg"].asset_id], True)
    photo_reduce.set_discarded(db, [files["IMG_3.jpg"].asset_id], True)
    assert [Path(p).name for p, _, _ in photo_reduce.to_minimize(db, "Disco A", "Fotos/Roma")] == ["IMG_2.jpg"]
    result = photo_reduce.minimize_folder(db, "Disco A", "Fotos/Roma")
    assert (result["reduced"], result["failed"]) == (1, 0) and result["saved_bytes"] > 0
    return files


def test_minimize_and_discard_are_applied_on_every_connected_disk(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma = fill(disk_a, [disk_b])
    original_2 = (roma / "IMG_2.jpg").read_bytes()
    mtimes = {disk: (disk / where / "IMG_2.jpg").stat().st_mtime_ns
              for disk, where in ((disk_a, "Fotos/Roma"), (disk_b, "Viaje Roma"))}
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    files = decide(db)
    assert by_name(db, "Disco A", "Fotos/Roma")["IMG_2.jpg"].reduced == "pending"
    assert by_name(db, "Disco B", "Viaje Roma")["IMG_3.jpg"].discarded   # the mark holds on every disk
    changes = photo_reduce.pending_changes(db)
    assert {name: (c["reduce"], c["trash"]) for name, c in changes.items()} == {"Disco A": (1, 1), "Disco B": (1, 1)}
    assert (roma / "IMG_2.jpg").read_bytes() == original_2   # nothing written on the disks yet

    result = video_reduce.apply_reductions(db)
    assert (result["replaced"], result["trashed"], result["errors"]) == (2, 2, [])
    for disk, where in ((disk_a, "Fotos/Roma"), (disk_b, "Viaje Roma")):
        reduced = disk / where / "IMG_2.jpg"
        with Image.open(reduced) as image:
            assert max(image.size) == photo_reduce.MAX_SIDE
            exif = piexif.load(image.info["exif"])
        assert exif["Exif"][piexif.ExifIFD.OffsetTimeOriginal] == b"+02:00"   # date, offset (and GPS) kept
        assert reduced.stat().st_mtime_ns == mtimes[disk]   # the date of the file it replaces
        assert (disk / "_originales_reemplazados" / where / "IMG_2.jpg").read_bytes() == original_2
        assert (disk / "_papelera" / where / "IMG_3.jpg").is_file() and not (disk / where / "IMG_3.jpg").exists()
        assert (disk / where / "IMG_1.jpg").stat().st_size == (roma / "IMG_1.jpg").stat().st_size   # the favorite

    shown = by_name(db, "Disco A", "Fotos/Roma")
    assert set(shown) == {"IMG_1.jpg", "IMG_2.jpg"} and shown["IMG_2.jpg"].reduced == "applied"
    assert photo_reduce.pending_changes(db) == {}
    assert catalog.coverage(db, ["Disco A", "Disco B"]).complete
    # Once on a disk it cannot be undone from here, nor taken out of the trash
    assert photo_reduce.unminimize_folder(db, "Disco A", "Fotos/Roma") == 0
    with pytest.raises(CatalogError, match="papelera"):
        photo_reduce.set_discarded(db, [files["IMG_3.jpg"].asset_id], False)
    # A rescan finds every disk as the catalog says
    rescan = catalog.scan(db, disk_b)
    assert (rescan.new, rescan.changed, rescan.missing) == (0, 0, 0)


def test_decisions_can_be_undone_until_applied(db, disks):  # noqa: F811 (fixture)
    disk_a, _ = disks
    fill(disk_a, [])
    catalog.scan(db, disk_a, name="Disco A")
    files = decide(db)

    # Marking the minimized photo as a favorite undoes its minimizing; so does undoing the folder
    catalog_favorites.set_favorite(db, [files["IMG_2.jpg"].asset_id], True)
    assert by_name(db, "Disco A", "Fotos/Roma")["IMG_2.jpg"].reduced == ""
    assert not list((photo_reduce.WORK_DIR).glob("*.jpg"))
    catalog_favorites.set_favorite(db, [files["IMG_2.jpg"].asset_id], False)
    photo_reduce.minimize_folder(db, "Disco A", "Fotos/Roma")
    assert photo_reduce.unminimize_folder(db, "Disco A", "Fotos/Roma") == 1

    # A discarded photo is taken back; a favorite cannot stay discarded
    photo_reduce.set_discarded(db, [files["IMG_3.jpg"].asset_id], False)
    assert not by_name(db, "Disco A", "Fotos/Roma")["IMG_3.jpg"].discarded
    photo_reduce.set_discarded(db, [files["IMG_1.jpg"].asset_id], True)
    assert not by_name(db, "Disco A", "Fotos/Roma")["IMG_1.jpg"].favorite
    catalog_favorites.set_favorite(db, [files["IMG_1.jpg"].asset_id], True)
    assert not by_name(db, "Disco A", "Fotos/Roma")["IMG_1.jpg"].discarded

    assert video_reduce.apply_reductions(db)["replaced"] == 0


def test_sync_applies_the_decisions_on_a_disk_that_already_had_the_folder(db, three_connected, monkeypatch):  # noqa: F811
    disk_a, disk_b, disk_c = three_connected
    fill(disk_a, [disk_b, disk_c])
    for disk, name in ((disk_a, "Disco A"), (disk_b, "Disco B"), (disk_c, "Disco C")):
        catalog.scan(db, disk, name=name)
    decide(db)

    # Applied while C is unplugged
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a, disk_b])
    monkeypatch.setitem(catalog._connected, 'at', None)
    assert video_reduce.apply_reductions(db)["replaced"] == 2
    assert set(photo_reduce.pending_changes(db)) == {"Disco C"}
    # Meanwhile nothing is copied back: neither the discarded photo nor the big original
    plan = catalog_sync.plan_copy(db, "Disco C", "Disco A")
    assert plan.actions == []

    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a, disk_b, disk_c])
    monkeypatch.setitem(catalog._connected, 'at', None)
    result = catalog_sync.sync_disks(db, ALL, ALL)
    assert (result["applied"]["replaced"], result["applied"]["trashed"]) == (1, 1)
    assert (disk_c / "_papelera" / "Viaje Roma" / "IMG_3.jpg").is_file()
    assert (disk_c / "Viaje Roma" / "IMG_2.jpg").read_bytes() == (disk_a / "Fotos" / "Roma" / "IMG_2.jpg").read_bytes()
    assert photo_reduce.pending_changes(db) == {}
    assert catalog.coverage(db, ALL).complete
    assert os.listdir(disk_c / "Viaje Roma") == ["IMG_1.jpg", "IMG_2.jpg"]
