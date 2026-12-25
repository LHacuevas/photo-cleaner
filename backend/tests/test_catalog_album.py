"""
Albums from the favorites: found across every disk by date, place, camera and folder, and copied
(checked by hash) to a folder of the PC from whichever connected disk has them.
"""

from datetime import datetime

import pytest

from conftest import full_exif, make_scene
from database import Copy
from test_catalog import _copy_file, disks, empty_catalog, three_disks  # noqa: F401 (fixtures)
from utils import catalog, catalog_album, catalog_favorites
from utils.catalog import CatalogError
from utils.task_queue import task_queue


def favorites_on_two_disks(db, disk_a, disk_b):
    """A: Roma/IMG_1 (Barcelona GPS, TestCam), Roma/IMG_2 (no EXIF), Otros/IMG_9; B: Viaje/IMG_3 only. 1, 2, 3 favorites."""
    roma = disk_a / "Roma"
    roma.mkdir()
    make_scene(0).save(roma / "IMG_1.jpg", exif=full_exif(), quality=92)
    make_scene(40).save(roma / "IMG_2.jpg", quality=92)
    (disk_a / "Otros").mkdir()
    make_scene(80).save(disk_a / "Otros" / "IMG_9.jpg", quality=92)
    (disk_b / "Viaje").mkdir()
    make_scene(120).save(disk_b / "Viaje" / "IMG_3.jpg", quality=92)
    _copy_file(roma / "IMG_1.jpg", disk_b / "Viaje" / "IMG_1.jpg")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    ids = {c.rel_path.rpartition('/')[2]: c.asset_id for c in db.query(Copy)}
    catalog_favorites.set_favorite(db, [ids["IMG_1.jpg"], ids["IMG_2.jpg"], ids["IMG_3.jpg"]], True)
    return ids


def names(found):
    return [f.places[0][1].rpartition('/')[2] for f in found["favorites"]]


def test_favorites_are_found_by_date_place_camera_and_folder(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    ids = favorites_on_two_disks(db, disk_a, disk_b)

    everything = catalog_album.search_favorites(db)
    assert names(everything)[0] == "IMG_1.jpg" and set(names(everything)) == {"IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg"}
    assert everything["cameras"] == ["TestCam"]
    (img_1,) = [f for f in everything["favorites"] if f.asset_id == ids["IMG_1.jpg"]]
    assert sorted(img_1.places) == [["Disco A", "Roma/IMG_1.jpg"], ["Disco B", "Viaje/IMG_1.jpg"]]

    assert names(catalog_album.search_favorites(db, camera="TestCam")) == ["IMG_1.jpg"]
    assert names(catalog_album.search_favorites(db, bbox=(41.0, 42.0, 2.0, 2.5))) == ["IMG_1.jpg"]   # Barcelona
    assert names(catalog_album.search_favorites(db, bbox=(48.0, 49.0, 2.0, 2.5))) == []               # Paris
    assert names(catalog_album.search_favorites(db, folder="viaje")) == ["IMG_1.jpg", "IMG_3.jpg"]
    assert names(catalog_album.search_favorites(db, date_from=datetime(2000, 1, 1))) == ["IMG_1.jpg"]
    assert names(catalog_album.search_favorites(db, date_to=datetime(2000, 1, 1))) == []


def test_an_album_is_copied_from_the_connected_disks_checked_and_named_by_date(db, disks, tmp_path, monkeypatch):  # noqa: F811
    disk_a, disk_b = disks
    ids = favorites_on_two_disks(db, disk_a, disk_b)
    album = tmp_path / "Albums" / "Roma"
    album.mkdir(parents=True)
    (album / "IMG_2.jpg").write_bytes(b"already there")   # never overwritten

    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a])   # B unplugged
    monkeypatch.setitem(catalog._connected, 'at', None)
    chosen = [ids["IMG_1.jpg"], ids["IMG_2.jpg"], ids["IMG_3.jpg"]]
    result = catalog_album.export_album(db, chosen, str(album))
    assert (result["copied"], result["not_connected"], result["error_count"]) == (2, ["Viaje/IMG_3.jpg"], 0)
    files = sorted(p.name for p in album.iterdir())
    dated = [n for n in files if n.endswith(" IMG_1.jpg")]
    assert len(dated) == 1 and dated[0][:4].isdigit()          # «2024-05-01 10-00-00 IMG_1.jpg»
    assert "IMG_2 (2).jpg" in files and (album / "IMG_2.jpg").read_bytes() == b"already there"
    assert (album / dated[0]).read_bytes() == (disk_a / "Roma" / "IMG_1.jpg").read_bytes()

    # B connected: exporting again adds only what was missing
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a, disk_b])
    monkeypatch.setitem(catalog._connected, 'at', None)
    again = catalog_album.export_album(db, chosen, str(album))
    assert (again["copied"], again["already"], again["not_connected"]) == (1, 2, [])
    assert len(list(album.iterdir())) == len(files) + 1

    with pytest.raises(CatalogError, match="ruta completa"):
        catalog_album.export_album(db, chosen, "Roma")


def test_album_api(client, db, disks, tmp_path):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    favorites_on_two_disks(db, disk_a, disk_b)
    found = client.get("/api/catalog/favorites/search", params={"folder": "roma"}).json()
    assert found["total"] == 2 and found["default_folder"]
    ids = [f["asset_id"] for f in found["favorites"]]
    task_id = client.post("/api/catalog/album/export", json={"asset_ids": ids, "destination": str(tmp_path / "A"),
                                                              "by_date": False}).json()["task_id"]
    task = task_queue.get_task(task_id)
    assert task.done.wait(20) and task.result["copied"] == 2
    assert sorted(p.name for p in (tmp_path / "A").iterdir()) == ["IMG_1.jpg", "IMG_2.jpg"]
