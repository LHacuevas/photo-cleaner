"""
Freeing space without losing anything: identical copies inside a disk go to its trash, and the trash
is emptied only of what is safe to delete (a copy still in use on the disk, or a decision applied everywhere).
"""

import os
import stat
from pathlib import Path

import pytest

from conftest import make_scene
from database import Asset, Copy
from test_catalog import _copy_file, disks, empty_catalog, exif_with_offset, three_disks  # noqa: F401 (fixtures)
from test_photo_reduce import decide, fill, work_dir  # noqa: F401 (fixture)
from utils import catalog, catalog_cleanup, video_reduce
from utils.catalog_runs import recent_runs
from utils.task_queue import task_queue


def duplicated_disk(disk: Path):
    """
    Viajes/Paris: IMG_1, IMG_2, IMG_3 and «IMG_3 (2).jpg» (the same as IMG_3)
    Fotos/FotosConEstrella/Paris: IMG_1, IMG_2 (the best ones, copied there)
    """
    paris = disk / "Viajes" / "Paris"
    paris.mkdir(parents=True)
    for n, seed in ((1, 0), (2, 40), (3, 80)):
        make_scene(seed).save(paris / f"IMG_{n}.jpg", quality=92)
    _copy_file(paris / "IMG_3.jpg", paris / "IMG_3 (2).jpg")
    for n in (1, 2):
        _copy_file(paris / f"IMG_{n}.jpg", disk / "Fotos" / "FotosConEstrella" / "Paris" / f"IMG_{n}.jpg")
    return paris


def test_identical_copies_go_to_the_trash_keeping_one_in_the_folder_chosen(db, disks):  # noqa: F811 (fixture)
    disk_a, _ = disks
    paris = duplicated_disk(disk_a)
    catalog.scan(db, disk_a, name="Disco A")

    groups = {tuple(g.folders): g for g in catalog_cleanup.duplicate_groups(db, "Disco A")}
    assert set(groups) == {("Fotos/FotosConEstrella/Paris", "Viajes/Paris"), ("Viajes/Paris",)}
    best = groups[("Fotos/FotosConEstrella/Paris", "Viajes/Paris")]
    assert (best.files, best.extra, best.keep, best.favorites) == (2, 2, "Viajes/Paris", True)
    assert best.bytes == sum((paris / f"IMG_{n}.jpg").stat().st_size for n in (1, 2))
    assert best.own == {"Fotos/FotosConEstrella/Paris": 2, "Viajes/Paris": 4}
    assert groups[("Viajes/Paris",)].extra == 1
    assert catalog_cleanup.duplicate_groups(db, "Disco A", "Fotos") == [best]

    result = catalog_cleanup.remove_duplicates(db, "Disco A", [
        {"folders": best.folders, "keep": "Viajes/Paris", "favorites": True},
        {"folders": ["Viajes/Paris"], "keep": "Viajes/Paris"},
    ])
    assert (result["moved"], result["favorites"], result["error_count"]) == (3, 2, 0)
    assert sorted(p.name for p in paris.iterdir()) == ["IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg"]   # the plain name stays
    assert not (disk_a / "Fotos").exists()   # emptied folders are removed
    trash = disk_a / "_papelera"
    assert (trash / "Viajes" / "Paris" / "IMG_3 (2).jpg").is_file()
    assert (trash / "Fotos" / "FotosConEstrella" / "Paris" / "IMG_1.jpg").is_file()
    favorites = {Path(c.rel_path).name for c, a in db.query(Copy, Asset).join(Asset, Copy.asset_id == Asset.id)
                 if a.favorite and c.rel_path.startswith("Viajes/")}
    assert favorites == {"IMG_1.jpg", "IMG_2.jpg"}
    assert catalog_cleanup.duplicate_groups(db, "Disco A") == []

    # In the trash, each has its twin in use on the disk: it can go for good
    overview = catalog_cleanup.trash_overview(db)["Disco A"]
    assert (overview["files"], overview["can_go"], overview["waiting"], overview["unknown"]) == (3, 3, 0, 0)
    emptied = catalog_cleanup.empty_trash(db, "Disco A")
    assert (emptied["deleted"], emptied["kept"], emptied["error_count"]) == (3, 0, 0)
    assert not trash.exists()
    assert catalog_cleanup.trash_overview(db) == {}
    rescan = catalog.scan(db, disk_a)
    assert (rescan.new, rescan.changed, rescan.missing) == (0, 0, 0)   # the catalog followed every move
    assert [run.command for run in recent_runs(db, 3)][:2] == ["vaciar", "duplicados"]


def test_the_trash_keeps_what_another_disk_still_uses_and_what_it_does_not_know(db, disks, monkeypatch):  # noqa: F811
    disk_a, disk_b = disks
    fill(disk_a, [disk_b])
    # Something the user dropped in the trash by hand: not known why, never deleted
    (disk_a / "_papelera").mkdir()
    make_scene(200).save(disk_a / "_papelera" / "a mano.jpg")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    decide(db)   # IMG_2 minimized, IMG_3 discarded

    # Applied on A only: B still has the original IMG_2 and IMG_3 in use
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a])
    monkeypatch.setitem(catalog._connected, 'at', None)
    assert video_reduce.apply_reductions(db)["replaced"] == 1
    items = {Path(i.rel_path).name: i for i in catalog_cleanup.trash_items(db)}
    assert {name: (i.state, i.waiting_on) for name, i in items.items()} == {
        "IMG_2.jpg": ("waiting", ["Disco B"]), "IMG_3.jpg": ("waiting", ["Disco B"]), "a mano.jpg": ("unknown", [])}
    # A large trash is looked up reading every copy once: the same answer
    with monkeypatch.context() as large:
        large.setattr(catalog_cleanup, 'SCAN_FROM', 0)
        assert {Path(i.rel_path).name: i for i in catalog_cleanup.trash_items(db)} == items
    result = catalog_cleanup.empty_trash(db, "Disco A")
    assert (result["deleted"], result["kept"]) == (0, 3)

    # Applied on B too: the reduced IMG_2 is on both disks and nobody uses IMG_3 any more
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a, disk_b])
    monkeypatch.setitem(catalog._connected, 'at', None)
    video_reduce.apply_reductions(db)
    overview = catalog_cleanup.trash_overview(db)
    assert {name: (e["can_go"], e["unknown"]) for name, e in overview.items()} == {"Disco A": (2, 1), "Disco B": (2, 0)}
    result = catalog_cleanup.empty_trash(db, "Disco A")
    assert (result["deleted"], result["kept"]) == (2, 1)
    assert (disk_a / "_papelera" / "a mano.jpg").is_file()
    assert not (disk_a / "_originales_reemplazados").exists()
    assert catalog.coverage(db, ["Disco A", "Disco B"]).complete


def test_a_read_only_file_is_deleted_and_keeps_its_mark_if_it_cannot_be(tmp_path, monkeypatch):
    path = tmp_path / "foto.jpg"
    path.write_bytes(b"x")
    path.chmod(stat.S_IREAD)
    remove = os.remove

    def denied(target):
        raise PermissionError(13, "Acceso denegado")

    monkeypatch.setattr(os, 'remove', denied)   # in use, or no permission: the read-only mark was not the reason
    with pytest.raises(PermissionError):
        catalog_cleanup._delete(path)
    assert path.is_file() and not path.stat().st_mode & stat.S_IWRITE
    monkeypatch.setattr(os, 'remove', remove)
    catalog_cleanup._delete(path)
    assert not path.exists()


def test_emptying_the_trash_deletes_read_only_files_but_only_the_safe_ones(db, disks):  # noqa: F811 (fixture)
    disk_a, _ = disks
    duplicated_disk(disk_a)
    (disk_a / "_papelera").mkdir()
    unknown, repeated = disk_a / "_papelera" / "a mano.jpg", disk_a / "_papelera" / "IMG_1.jpg"
    make_scene(200).save(unknown)
    _copy_file(disk_a / "Viajes" / "Paris" / "IMG_1.jpg", repeated)
    unknown.chmod(stat.S_IREAD)
    repeated.chmod(stat.S_IREAD)
    catalog.scan(db, disk_a, name="Disco A")
    result = catalog_cleanup.empty_trash(db, "Disco A")
    assert (result["deleted"], result["kept"], result["error_count"]) == (1, 1, 0)
    assert not repeated.exists() and unknown.is_file() and not unknown.stat().st_mode & stat.S_IWRITE
    unknown.chmod(stat.S_IWRITE)


def test_a_replaced_original_waits_until_its_reduced_version_is_on_two_disks(db, disks):  # noqa: F811 (fixture)
    disk_a, _ = disks
    fill(disk_a, [])
    catalog.scan(db, disk_a, name="Disco A")
    decide(db)
    video_reduce.apply_reductions(db)
    (original,) = [i for i in catalog_cleanup.trash_items(db) if i.rel_path.startswith("_originales")]
    assert (original.state, original.few_copies) == ("waiting", True)
    assert catalog_cleanup.trash_overview(db)["Disco A"]["few_copies"] == 1


def test_cleanup_api(client, db, disks):  # noqa: F811 (fixture)
    disk_a, _ = disks
    duplicated_disk(disk_a)
    catalog.scan(db, disk_a, name="Disco A")

    listed = client.get("/api/catalog/duplicates", params={"volume": "Disco A"}).json()
    assert listed["extra"] == 3 and len(listed["groups"]) == 2
    bad = client.post("/api/catalog/duplicates/remove", json={
        "volume": "Disco A", "choices": [{"folders": ["Viajes/Paris"], "keep": "Otra"}]})
    assert bad.status_code == 400

    choices = [{"folders": g["folders"], "keep": g["keep"]} for g in listed["groups"]]
    task_id = client.post("/api/catalog/duplicates/remove", json={"volume": "Disco A", "choices": choices}).json()["task_id"]
    task = task_queue.get_task(task_id)
    assert task.done.wait(20) and task.result["moved"] == 3
    assert client.get("/api/catalog/trash").json()["Disco A"]["can_go"] == 3

    task_id = client.post("/api/catalog/trash/empty", json={"volume": "Disco A"}).json()["task_id"]
    task = task_queue.get_task(task_id)
    assert task.done.wait(20) and task.result["deleted"] == 3


def test_files_deleted_by_hand_are_forgotten_by_folder_warning_of_lost_photos(client, db, disks):  # noqa: F811
    import shutil
    disk_a, disk_b = disks
    (disk_a / "otras cosas" / "Musica").mkdir(parents=True)
    (disk_a / "otras cosas" / "Musica" / "cancion.mp3").write_bytes(b"music" * 100)
    (disk_a / "otras cosas" / "notas.txt").write_text("old")
    (disk_a / "Fotos").mkdir()
    make_scene(0).save(disk_a / "Fotos" / "IMG_1.jpg")       # only on this disk
    make_scene(40).save(disk_a / "Fotos" / "IMG_2.jpg")
    _copy_file(disk_a / "Fotos" / "IMG_2.jpg", disk_b / "IMG_2.jpg")   # also on B
    make_scene(80).save(disk_a / "Fotos" / "IMG_3.jpg")      # stays
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    (disk_a / "_dañados").mkdir()   # (set-aside folders do not hide anything)

    shutil.rmtree(disk_a / "otras cosas")
    (disk_a / "Fotos" / "IMG_1.jpg").unlink()
    (disk_a / "Fotos" / "IMG_2.jpg").unlink()
    catalog.scan(db, disk_a)

    groups = {g.path: g for g in catalog_cleanup.gone_groups(db, "Disco A")}
    assert set(groups) == {"otras cosas", "Fotos"}   # the highest folder emptied, not «otras cosas/Musica»
    assert (groups["otras cosas"].whole, groups["otras cosas"].files, groups["otras cosas"].lost) == (True, 2, 0)
    assert (groups["Fotos"].whole, groups["Fotos"].files, groups["Fotos"].media, groups["Fotos"].lost) == (False, 2, 2, 1)
    listed = client.get("/api/catalog/gone", params={"volume": "Disco A"}).json()
    assert (listed["files"], listed["lost"]) == (4, 1)

    result = client.post("/api/catalog/gone/forget", json={"volume": "Disco A", "paths": ["otras cosas"]}).json()
    assert result["files"] == 2
    assert [g.path for g in catalog_cleanup.gone_groups(db, "Disco A")] == ["Fotos"]
    folders = {f.path for f in catalog.folder_tree(db, "Disco A").folders}
    assert "otras cosas" not in folders and "otras cosas/Musica" not in folders
    assert catalog.scan(db, disk_a).missing == 0   # the next scan does not bring them back
    catalog_cleanup.forget_gone(db, "Disco A", ["Fotos"])
    assert catalog_cleanup.gone_groups(db, "Disco A") == []
    assert (disk_a / "Fotos" / "IMG_3.jpg").is_file()
