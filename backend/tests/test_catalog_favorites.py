"""
Favorites in the archive catalog: marks on the content, so a photo marked while looking at one
disk is a favorite on every disk; folders looked at in search of favorites, shared the same way.
"""

from conftest import make_checkerboard, make_scene
from test_catalog import _copy_file, disks, empty_catalog  # noqa: F401 (fixtures)
from utils import catalog, catalog_favorites


def two_disks(db, disk_a, disk_b):
    """
    A: Fotos/Roma (IMG_1, IMG_2), Fotos/Roma/dia2 (IMG_3), Fotos/Paris (IMG_4), Fotos/Notas.txt
    B: Viaje a Roma (IMG_1, IMG_2: same photos, another folder name)
    """
    roma = disk_a / "Fotos" / "Roma"
    (roma / "dia2").mkdir(parents=True)
    (disk_a / "Fotos" / "Paris").mkdir()
    make_scene(0).save(roma / "IMG_1.jpg", quality=92)
    make_checkerboard().save(roma / "IMG_2.jpg", quality=92)
    make_scene(40).save(roma / "dia2" / "IMG_3.jpg", quality=92)
    make_scene(120).save(disk_a / "Fotos" / "Paris" / "IMG_4.jpg", quality=92)
    (disk_a / "Fotos" / "Notas.txt").write_text("not a photo")
    for name in ("IMG_1.jpg", "IMG_2.jpg"):
        _copy_file(roma / name, disk_b / "Viaje a Roma" / name)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")


def tree(db, name):
    return {f.path: f for f in catalog.folder_tree(db, name).folders}


def test_a_favorite_marked_on_one_disk_is_a_favorite_on_every_disk(client, db, disks):  # noqa: F811 (fixture)
    two_disks(db, *disks)
    files = client.get("/api/catalog/folder/files", params={"volume": "Disco A", "path": "Fotos/Roma"}).json()["files"]
    assert [f["rel_path"] for f in files] == ["Fotos/Roma/IMG_1.jpg", "Fotos/Roma/IMG_2.jpg"]   # not dia2
    img_1 = next(f for f in files if f["rel_path"].endswith("IMG_1.jpg"))
    assert not img_1["favorite"]
    # The photo-by-photo review shows its resolution (and camera, lens and GPS when it has them)
    assert img_1["width"] and img_1["height"]
    assert {"camera_model", "lens_model", "gps_latitude", "gps_longitude"} <= img_1.keys()

    response = client.post("/api/catalog/favorites", json={"asset_ids": [img_1["asset_id"]], "favorite": True})
    assert response.json() == {"changed": 1}

    on_b = client.get("/api/catalog/folder/files", params={"volume": "Disco B", "path": "Viaje a Roma"}).json()["files"]
    assert {f["rel_path"]: f["favorite"] for f in on_b} == {"Viaje a Roma/IMG_1.jpg": True, "Viaje a Roma/IMG_2.jpg": False}
    assert tree(db, "Disco B")["Viaje a Roma"].favorites == 1
    a = tree(db, "Disco A")
    assert (a["Fotos/Roma"].favorites, a["Fotos"].favorites, a[""].favorites) == (1, 1, 1)

    client.post("/api/catalog/favorites", json={"asset_ids": [img_1["asset_id"]], "favorite": False})
    assert tree(db, "Disco B")["Viaje a Roma"].favorites == 0


def test_a_folder_looked_at_for_favorites_counts_on_every_disk(client, db, disks):  # noqa: F811 (fixture)
    two_disks(db, *disks)
    a = tree(db, "Disco A")
    assert (a["Fotos/Roma"].own_media, a["Fotos"].own_media, a["Fotos"].photos) == (2, 0, 4)   # the .txt is not media

    response = client.post("/api/catalog/folders/favorites-reviewed",
                           json={"volume": "Disco A", "path": "Fotos/Roma", "reviewed": True})
    assert response.json() == {"changed": 2}
    a = tree(db, "Disco A")
    assert (a["Fotos/Roma"].own_fav_reviewed, a["Fotos/Roma"].fav_reviewed, a["Fotos/Roma/dia2"].fav_reviewed) == (2, 2, 0)
    assert a[""].fav_reviewed == 2
    # The same photos, in a folder with another name on the other disk: already looked at
    assert tree(db, "Disco B")["Viaje a Roma"].own_fav_reviewed == 2

    # What is left, in tree order: after Roma comes its subfolder, then Paris (Fotos has no photos of its own)
    assert catalog_favorites.next_pending_folder(db, "Disco A") == "Fotos/Paris"
    assert catalog_favorites.next_pending_folder(db, "Disco A", "Fotos/Roma") == "Fotos/Roma/dia2"
    assert catalog_favorites.next_pending_folder(db, "Disco B") is None

    # A folder with nothing of its own: only with everything inside it
    bad = client.post("/api/catalog/folders/favorites-reviewed", json={"volume": "Disco A", "path": "Fotos"})
    assert bad.status_code == 400
    client.post("/api/catalog/folders/favorites-reviewed",
                json={"volume": "Disco A", "path": "Fotos", "reviewed": True, "recursive": True})
    assert tree(db, "Disco A")[""].fav_reviewed == 4
    assert catalog_favorites.next_pending_folder(db, "Disco A") is None

    client.post("/api/catalog/folders/favorites-reviewed",
                json={"volume": "Disco B", "path": "Viaje a Roma", "reviewed": False})
    assert tree(db, "Disco A")["Fotos/Roma"].own_fav_reviewed == 0   # unmarked on B: unmarked everywhere
    files = client.get("/api/catalog/folder/files",
                       params={"volume": "Disco A", "path": "Fotos", "recursive": True}).json()
    assert len(files["files"]) == 4 and files["next_pending"] == "Fotos/Roma"


def test_the_similar_photos_review_discards_while_the_tab_closes(client, db, disks):  # noqa: F811 (fixture)
    """The ids go in the URL (no body): the browser sends it without a CORS preflight while closing"""
    two_disks(db, *disks)
    files = client.get("/api/catalog/folder/files", params={"volume": "Disco A", "path": "Fotos/Roma"}).json()["files"]
    ids = ",".join(str(f["asset_id"]) for f in files)

    response = client.post("/api/catalog/discard/on-page-hide", params={"asset_ids": ids})
    assert response.status_code == 200 and response.json() == {"changed": 2}
    on_b = client.get("/api/catalog/folder/files", params={"volume": "Disco B", "path": "Viaje a Roma"}).json()["files"]
    assert all(f["discarded"] for f in on_b)
    assert client.post("/api/catalog/discard/on-page-hide", params={"asset_ids": "1,x"}).status_code == 400
