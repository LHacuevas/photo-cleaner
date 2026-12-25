"""
Copying between catalogued disks: into the paired folder, verified, never overwriting; moving
aside smaller versions and damaged files; renaming folders; validating a pair of folders.
"""

import hashlib
from pathlib import Path

import pytest

from conftest import make_checkerboard, make_scene
from database import Copy, FolderReview, Volume
from test_catalog import _copy_file, disks, empty_catalog, exif_with_offset, three_disks  # noqa: F401 (fixtures)
from utils import catalog, catalog_sync
from utils.catalog import CatalogError
from utils.catalog_runs import recent_runs
from utils.task_queue import task_queue


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def layouts(disk_a: Path, disk_b: Path):
    """
    A: Fotos/Roma (IMG_1, IMG_2, IMG_7, empty IMG_6), Fotos/Roma/dia2 (IMG_3), Fotos/Solo A (IMG_5)
    B: Todas/Viaje Roma (IMG_1, IMG_2, a good IMG_6), Todas/Viaje Roma/dia2 (IMG_3)
    """
    roma = disk_a / "Fotos" / "Roma"
    (roma / "dia2").mkdir(parents=True)
    (disk_a / "Fotos" / "Solo A").mkdir()
    make_scene(0).save(roma / "IMG_1.jpg", quality=92)
    make_checkerboard().save(roma / "IMG_2.jpg", quality=92)
    make_scene(60).save(roma / "IMG_7.jpg", quality=92)
    (roma / "IMG_6.jpg").write_bytes(b"")
    make_scene(40).save(roma / "dia2" / "IMG_3.jpg", quality=92)
    make_scene(120).save(disk_a / "Fotos" / "Solo A" / "IMG_5.jpg", quality=92)

    viaje = disk_b / "Todas" / "Viaje Roma"
    for name in ("IMG_1.jpg", "IMG_2.jpg"):
        _copy_file(roma / name, viaje / name)
    _copy_file(roma / "dia2" / "IMG_3.jpg", viaje / "dia2" / "IMG_3.jpg")
    make_scene(160).save(viaje / "IMG_6.jpg", quality=92)
    return roma, viaje


def scan_both(db, disk_a, disk_b):
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")


def paths_on(db, name):
    volume = db.query(Volume).filter_by(name=name).one()
    return {c.rel_path: c for c in db.query(Copy).filter_by(volume_id=volume.id)}


def test_missing_files_go_to_the_paired_folder_verified_and_catalogued(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma, viaje = layouts(disk_a, disk_b)
    scan_both(db, disk_a, disk_b)

    plan = catalog_sync.plan_copy(db, "Disco A", "Disco B")
    targets = {a.source_path: a.target_path for a in plan.actions}
    assert targets == {
        "Fotos/Roma/IMG_7.jpg": "Todas/Viaje Roma/IMG_7.jpg",   # where its folder's other files are
        "Fotos/Solo A/IMG_5.jpg": "Todas/Solo A/IMG_5.jpg",     # a new folder, with the same name
    }
    assert plan.new_folders == ["Todas/Solo A"]
    assert plan.skipped == {'vacío, dañado o ilegible en el origen': 1}   # the empty IMG_6 is not copied

    result = catalog_sync.run_copy(db, plan)
    assert (result.copied, result.errors) == (2, [])
    assert sha(disk_b / "Todas" / "Solo A" / "IMG_5.jpg") == sha(disk_a / "Fotos" / "Solo A" / "IMG_5.jpg")
    assert (disk_b / "Todas" / "Viaje Roma" / "IMG_7.jpg").stat().st_mtime_ns == (roma / "IMG_7.jpg").stat().st_mtime_ns
    assert not list(disk_b.rglob("*.photo-cleaner-tmp"))
    copy = paths_on(db, "Disco B")["Todas/Solo A/IMG_5.jpg"]
    assert copy.status == "ok" and copy.asset_id is not None and copy.verified_at is not None

    # Nothing left to copy, and a rescan finds everything as recorded
    assert catalog_sync.plan_copy(db, "Disco A", "Disco B").actions == []
    rescan = catalog.scan(db, disk_b)
    assert (rescan.new, rescan.changed, rescan.missing) == (0, 0, 0)


def test_copy_and_repair_can_take_only_one_kind_of_file(client, db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma, _ = layouts(disk_a, disk_b)
    (roma / "VID_1.mp4").write_bytes(b"fake video" * 100)
    (disk_a / "Fotos" / "Solo A" / "VID_2.mp4").write_bytes(b"other video" * 100)
    scan_both(db, disk_a, disk_b)

    videos = catalog_sync.plan_copy(db, "Disco A", "Disco B", kind="video")
    # Where they go is still worked out from all the files: beside the photos already on B
    assert {a.source_path: a.target_path for a in videos.actions} == {
        "Fotos/Roma/VID_1.mp4": "Todas/Viaje Roma/VID_1.mp4",
        "Fotos/Solo A/VID_2.mp4": "Todas/Solo A/VID_2.mp4",
    }
    assert videos.skipped == {}   # the empty photo IMG_6 is not even looked at
    photos = catalog_sync.plan_copy(db, "Disco A", "Disco B", kind="photo")
    assert {a.source_path for a in photos.actions} == {"Fotos/Roma/IMG_7.jpg", "Fotos/Solo A/IMG_5.jpg"}

    assert catalog_sync.plan_repair(db, "Disco A", "Disco B", kind="video").actions == []
    assert [a.target_path for a in catalog_sync.plan_repair(db, "Disco A", "Disco B", kind="photo").actions] == [
        "Fotos/Roma/IMG_6.jpg"]

    plan = client.post("/api/catalog/copy/plan", json={
        "source": "Disco A", "targets": ["Disco B"], "path": "", "kind": "video"}).json()
    assert plan["plans"][0]["files"] == 2
    response = client.post("/api/catalog/copy/run", json={
        "source": "Disco A", "targets": ["Disco B"], "path": "", "kind": "videos"})
    assert response.status_code == 400   # checked before anything starts

    result = catalog_sync.copy_folder(db, "Disco A", ["Disco B"], kind="video")
    assert result["targets"]["Disco B"]["copied"] == 2
    assert (disk_b / "Todas" / "Viaje Roma" / "VID_1.mp4").is_file()
    assert not (disk_b / "Todas" / "Viaje Roma" / "IMG_7.jpg").exists()   # the photos are left for later


def test_the_original_replaces_a_smaller_version_which_is_kept_aside(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    (disk_a / "X").mkdir()
    make_scene(0).save(disk_a / "X" / "IMG_1.jpg", exif=exif_with_offset(), quality=92)
    (disk_b / "Y").mkdir()
    make_scene(0).save(disk_b / "Y" / "IMG_1.jpg", exif=exif_with_offset(), quality=60)   # recompressed
    small = (disk_b / "Y" / "IMG_1.jpg").read_bytes()
    scan_both(db, disk_a, disk_b)

    plan = catalog_sync.plan_copy(db, "Disco A", "Disco B", "X")
    (action,) = plan.actions
    assert (action.kind, action.target_path, action.aside_to) == (
        "replace_version", "Y/IMG_1.jpg", "_versiones_reducidas/Y/IMG_1.jpg")
    catalog_sync.run_copy(db, plan)

    assert (disk_b / "Y" / "IMG_1.jpg").read_bytes() == (disk_a / "X" / "IMG_1.jpg").read_bytes()
    assert (disk_b / "_versiones_reducidas" / "Y" / "IMG_1.jpg").read_bytes() == small   # nothing deleted
    on_b = paths_on(db, "Disco B")
    assert set(on_b) == {"Y/IMG_1.jpg", "_versiones_reducidas/Y/IMG_1.jpg"}

    # The other way round there is nothing to do: the small version, set aside, is out of the comparison
    back = catalog_sync.plan_copy(db, "Disco B", "Disco A")
    assert back.actions == [] and sum(back.skipped.values()) == 0


def test_nothing_is_overwritten_and_damaged_files_are_moved_aside(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma, viaje = layouts(disk_a, disk_b)
    make_checkerboard().rotate(90).save(viaje / "IMG_7.jpg", quality=80)   # same name, another photo
    other = (viaje / "IMG_7.jpg").read_bytes()
    (disk_b / "Todas" / "Solo A").mkdir()
    (disk_b / "Todas" / "Solo A" / "IMG_5.jpg").write_bytes(b"")             # a copy that never finished
    scan_both(db, disk_a, disk_b)

    # A name taken by another photo is left out to be looked at first...
    cautious = catalog_sync.plan_copy(db, "Disco A", "Disco B")
    assert "Fotos/Roma/IMG_7.jpg" not in {a.source_path for a in cautious.actions} and cautious.conflicts == 1

    # ...or copied beside it with another name, when asked
    plan = catalog_sync.plan_copy(db, "Disco A", "Disco B", conflicts=True)
    kinds = {a.source_path: (a.kind, a.target_path) for a in plan.actions}
    assert kinds["Fotos/Roma/IMG_7.jpg"] == ("copy", "Todas/Viaje Roma/IMG_7 (2).jpg")
    assert kinds["Fotos/Solo A/IMG_5.jpg"] == ("replace_damaged", "Todas/Solo A/IMG_5.jpg")
    assert plan.renamed == 1
    catalog_sync.run_copy(db, plan)

    assert (viaje / "IMG_7.jpg").read_bytes() == other
    assert sha(viaje / "IMG_7 (2).jpg") == sha(roma / "IMG_7.jpg")
    assert (disk_b / "_dañados" / "Todas" / "Solo A" / "IMG_5.jpg").read_bytes() == b""
    assert sha(disk_b / "Todas" / "Solo A" / "IMG_5.jpg") == sha(disk_a / "Fotos" / "Solo A" / "IMG_5.jpg")


def test_a_source_that_changed_since_the_scan_is_not_copied(db, disks, monkeypatch):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma, _ = layouts(disk_a, disk_b)
    scan_both(db, disk_a, disk_b)
    plan = catalog_sync.plan_copy(db, "Disco A", "Disco B")
    make_scene(61).save(roma / "IMG_7.jpg", quality=92)   # changed after the scan

    result = catalog_sync.run_copy(db, plan)
    assert result.copied == 1 and len(result.errors) == 1 and "vuelve a escanear" in result.errors[0][1]
    assert not (disk_b / "Todas" / "Viaje Roma" / "IMG_7.jpg").exists()
    assert not list(disk_b.rglob("*.photo-cleaner-tmp"))

    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a])   # B unplugged
    monkeypatch.setitem(catalog._connected, 'at', None)
    with pytest.raises(CatalogError, match="Conecta el disco «Disco B»"):
        catalog_sync.run_copy(db, plan)


def test_renaming_a_folder_follows_its_files_and_reviews(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    layouts(disk_a, disk_b)
    scan_both(db, disk_a, disk_b)
    catalog.set_folder_review(db, "Disco B", "Todas/Viaje Roma/dia2", True)

    assert catalog_sync.rename_folder(db, "Disco B", "Todas/Viaje Roma", "Roma") == 4
    assert (disk_b / "Todas" / "Roma" / "dia2" / "IMG_3.jpg").is_file() and not (disk_b / "Todas" / "Viaje Roma").exists()
    assert "Todas/Roma/dia2/IMG_3.jpg" in paths_on(db, "Disco B")
    assert db.query(FolderReview).one().rel_path == "Todas/Roma/dia2"
    rescan = catalog.scan(db, disk_b)
    assert (rescan.new, rescan.missing) == (0, 0)

    folders = {f.path: f for f in catalog.folder_comparison(db, "Disco A", "Disco B").folders}
    assert folders["Fotos/Roma"].partner == "Todas/Roma"

    with pytest.raises(CatalogError, match="no vale"):
        catalog_sync.rename_folder(db, "Disco B", "Todas/Roma", "a/b")
    (disk_b / "Todas" / "Otra").mkdir()
    with pytest.raises(CatalogError, match="Ya hay una carpeta"):
        catalog_sync.rename_folder(db, "Disco B", "Todas/Roma", "Otra")


def test_a_pair_is_validated_only_when_both_hold_the_same(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma, viaje = layouts(disk_a, disk_b)
    scan_both(db, disk_a, disk_b)

    with pytest.raises(CatalogError, match="Aún no coinciden"):
        catalog_sync.validate_pair(db, "Disco A", "Disco B", "Fotos/Roma")

    # dia2 is the same on both
    result = catalog_sync.validate_pair(db, "Disco A", "Disco B", "Fotos/Roma/dia2")
    assert result == {"a": 1, "b": 1, "partner": "Todas/Viaje Roma/dia2"}
    assert {f.path: f for f in catalog.folder_tree(db, "Disco B").folders}["Todas/Viaje Roma/dia2"].reviewed


def test_copy_api_plans_runs_in_the_background_and_validates(client, db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    layouts(disk_a, disk_b)
    scan_both(db, disk_a, disk_b)

    plan = client.post("/api/catalog/copy/plan", json={"source": "Disco A", "targets": ["Disco B"]}).json()
    assert plan["plans"][0]["files"] == 2 and plan["plans"][0]["new_folders"] == ["Todas/Solo A"]

    task_id = client.post("/api/catalog/copy/run", json={"source": "Disco A", "targets": ["Disco B"]}).json()["task_id"]
    task = task_queue.get_task(task_id)
    assert task.done.wait(20)
    assert task.result["targets"]["Disco B"]["copied"] == 2 and task.result["error_count"] == 0
    runs = client.get("/api/catalog/runs", params={"limit": 1}).json()
    assert runs[0]["command"] == "copiar" and runs[0]["outcome"] == "ok"

    folders = client.get("/api/catalog/compare", params={"a": "Disco A", "b": "Disco B"}).json()["folders"]
    assert {f["path"]: f["only"] for f in folders}["Fotos/Solo A"] == 0

    response = client.post("/api/catalog/compare/validate", json={"a": "Disco A", "b": "Disco B", "path": "Fotos/Solo A"})
    assert response.status_code == 200 and response.json()["partner"] == "Todas/Solo A"
    folders = client.get("/api/catalog/compare", params={"a": "Disco A", "b": "Disco B"}).json()["folders"]
    solo = {f["path"]: f for f in folders}["Fotos/Solo A"]
    assert solo["reviewed"] and solo["partner_reviewed"]

    response = client.post("/api/catalog/folders/rename", json={"volume": "Disco B", "path": "Todas/Solo A", "name": "Solo"})
    assert response.status_code == 200 and (disk_b / "Todas" / "Solo" / "IMG_5.jpg").is_file()
    bad = client.post("/api/catalog/folders/rename", json={"volume": "Disco B", "path": "Todas/Solo", "name": "a:b"})
    assert bad.status_code == 400


def broken_layouts(disk_a: Path, disk_b: Path):
    """
    A (broken): Fotos/Roma/IMG_1.jpg zero-filled, IMG_2.jpg empty, IMG_3.jpg cut in half (no good copy anywhere),
       IMG_4.jpg empty with no copy anywhere, Fotos/Roma/dup/IMG_5.jpg broken while A has it intact in Fotos/Roma
    B (good): Todas/Roma/IMG_1.jpg, IMG_2.jpg, IMG_5.jpg; and an unrelated IMG_3.jpg in another trip
    """
    roma, good = disk_a / "Fotos" / "Roma", disk_b / "Todas" / "Roma"
    (roma / "dup").mkdir(parents=True)
    good.mkdir(parents=True)
    make_scene(0).save(good / "IMG_1.jpg", quality=92)
    make_checkerboard().save(good / "IMG_2.jpg", quality=92)
    make_scene(30).save(good / "IMG_5.jpg", quality=92)
    _copy_file(good / "IMG_5.jpg", roma / "IMG_5.jpg")
    (roma / "IMG_1.jpg").write_bytes(b"\0" * (good / "IMG_1.jpg").stat().st_size)
    (roma / "IMG_2.jpg").write_bytes(b"")
    (roma / "IMG_4.jpg").write_bytes(b"")
    whole = make_scene(70)
    whole.save(roma / "IMG_3.jpg", quality=92)
    (roma / "IMG_3.jpg").write_bytes((roma / "IMG_3.jpg").read_bytes()[:400])   # cut: does not open
    (roma / "dup" / "IMG_5.jpg").write_bytes(b"\0" * (good / "IMG_5.jpg").stat().st_size)
    (disk_b / "Otro viaje").mkdir()
    make_scene(150).save(disk_b / "Otro viaje" / "IMG_3.jpg", quality=92)   # same name, another photo
    return roma, good


def test_broken_files_are_repaired_from_the_disk_that_has_them_intact(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma, good = broken_layouts(disk_a, disk_b)
    scan_both(db, disk_a, disk_b)

    plan = catalog_sync.plan_repair(db, "Disco A", "Disco B", "Fotos")
    actions = {a.target_path: a for a in plan.actions}
    assert actions["Fotos/Roma/IMG_1.jpg"].kind == "replace_damaged"
    assert actions["Fotos/Roma/IMG_1.jpg"].source_path == "Todas/Roma/IMG_1.jpg"
    assert actions["Fotos/Roma/IMG_2.jpg"].source_path == "Todas/Roma/IMG_2.jpg"
    # A broken extra copy of a photo A has intact elsewhere: set aside, nothing copied
    assert actions["Fotos/Roma/dup/IMG_5.jpg"].kind == "set_aside" and plan.intact_elsewhere == 1
    # The name alone in another folder of B is not enough (another photo); nothing to do without permission
    assert "Fotos/Roma/IMG_3.jpg" not in actions and "Fotos/Roma/IMG_4.jpg" not in actions
    assert sorted(p for p, _, _ in plan.unrecoverable) == ["Fotos/Roma/IMG_3.jpg", "Fotos/Roma/IMG_4.jpg"]

    result = catalog_sync.run_copy(db, plan)
    assert result.errors == [] and (result.replaced_damaged, result.set_aside) == (2, 1)
    assert sha(roma / "IMG_1.jpg") == sha(good / "IMG_1.jpg") and sha(roma / "IMG_2.jpg") == sha(good / "IMG_2.jpg")
    aside = disk_a / "_dañados" / "Fotos" / "Roma"
    assert (aside / "IMG_1.jpg").read_bytes()[:4] == b"\0\0\0\0" and (aside / "IMG_2.jpg").read_bytes() == b""
    assert (aside / "dup" / "IMG_5.jpg").is_file() and not (roma / "dup" / "IMG_5.jpg").exists()

    # The set-aside files no longer count as problems or differences
    folders = {f.path: f for f in catalog.folder_comparison(db, "Disco A", "Disco B").folders}
    assert folders["Fotos/Roma"].damaged + folders["Fotos/Roma"].empty == 2   # IMG_3 and IMG_4 are left
    rescan = catalog.scan(db, disk_a)
    assert (rescan.new, rescan.missing) == (0, 0)


def test_broken_files_without_a_good_copy_are_deleted_if_empty_else_set_aside(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma, _ = broken_layouts(disk_a, disk_b)
    scan_both(db, disk_a, disk_b)
    cut = (roma / "IMG_3.jpg").read_bytes()

    result = catalog_sync.repair_folder(db, "Disco A", "Disco B", "Fotos/Roma", set_aside=True)
    assert result["targets"]["Disco A"]["deleted"] == 1 and result["error_count"] == 0
    assert not (roma / "IMG_4.jpg").exists()                                      # empty: nothing was lost
    assert (disk_a / "_dañados" / "Fotos" / "Roma" / "IMG_3.jpg").read_bytes() == cut   # damaged: kept aside
    assert "Fotos/Roma/IMG_4.jpg" not in paths_on(db, "Disco A")
    folders = {f.path: f for f in catalog.folder_comparison(db, "Disco A", "Disco B").folders}
    assert folders[""].damaged + folders[""].empty == 0


def test_a_failed_repair_puts_the_old_file_back(db, disks):  # noqa: F811 (fixture)
    disk_a, disk_b = disks
    roma, good = broken_layouts(disk_a, disk_b)
    scan_both(db, disk_a, disk_b)
    plan = catalog_sync.plan_repair(db, "Disco A", "Disco B", "Fotos/Roma")
    make_scene(99).save(good / "IMG_1.jpg", quality=92)   # the good copy changed after the scan

    result = catalog_sync.run_copy(db, plan)
    assert any("vuelve a escanear" in message for _, message in result.errors)
    assert (roma / "IMG_1.jpg").read_bytes()[:4] == b"\0\0\0\0"                  # back in its place
    assert "Fotos/Roma/IMG_1.jpg" in paths_on(db, "Disco A")


# --- Syncing three disks ---

@pytest.fixture
def three_connected(three_disks, monkeypatch):  # noqa: F811 (fixture)
    disk_a, disk_b, disk_c = three_disks
    disk_c.mkdir(exist_ok=True)
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a, disk_b, disk_c])
    monkeypatch.setitem(catalog._connected, 'at', None)
    return disk_a, disk_b, disk_c


def three_layouts(disk_a: Path, disk_b: Path, disk_c: Path):
    """
    A: Fotos/Roma (IMG_1 original, IMG_3), Fotos/Solo A (IMG_5)
    B: Todas/Viaje Roma (IMG_1 recompressed, IMG_3), Todas/Solo B (IMG_8)
    C: Fotos/Roma (IMG_3)
    """
    roma = disk_a / "Fotos" / "Roma"
    roma.mkdir(parents=True)
    (disk_a / "Fotos" / "Solo A").mkdir()
    make_scene(0).save(roma / "IMG_1.jpg", exif=exif_with_offset(), quality=92)
    make_scene(40).save(roma / "IMG_3.jpg", quality=92)
    make_scene(120).save(disk_a / "Fotos" / "Solo A" / "IMG_5.jpg", quality=92)

    viaje = disk_b / "Todas" / "Viaje Roma"
    viaje.mkdir(parents=True)
    make_scene(0).save(viaje / "IMG_1.jpg", exif=exif_with_offset(), quality=60)   # recompressed
    _copy_file(roma / "IMG_3.jpg", viaje / "IMG_3.jpg")
    (disk_b / "Todas" / "Solo B").mkdir()
    make_scene(160).save(disk_b / "Todas" / "Solo B" / "IMG_8.jpg", quality=92)

    _copy_file(roma / "IMG_3.jpg", disk_c / "Fotos" / "Roma" / "IMG_3.jpg")
    return roma


def scan_three(db, disk_a, disk_b, disk_c):
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    catalog.scan(db, disk_c, name="Disco C")


ALL = ["Disco A", "Disco B", "Disco C"]


def test_sync_gives_every_disk_what_it_lacks_once_and_the_largest_version(db, three_connected):
    disk_a, disk_b, disk_c = three_connected
    roma = three_layouts(disk_a, disk_b, disk_c)
    scan_three(db, disk_a, disk_b, disk_c)

    def planned(target):
        return {(p.source, a.kind, a.source_path, a.target_path)
                for p in catalog_sync.plan_sync(db, ALL, target) for a in p.actions}

    assert planned("Disco A") == {("Disco B", "copy", "Todas/Solo B/IMG_8.jpg", "Fotos/Solo B/IMG_8.jpg")}
    assert planned("Disco B") == {
        ("Disco A", "replace_version", "Fotos/Roma/IMG_1.jpg", "Todas/Viaje Roma/IMG_1.jpg"),
        ("Disco A", "copy", "Fotos/Solo A/IMG_5.jpg", "Todas/Solo A/IMG_5.jpg"),
    }
    # C lacks IMG_1 in two versions (A's original, B's recompressed one): only the original goes
    to_c = catalog_sync.plan_sync(db, ALL, "Disco C")
    assert {(p.source, a.source_path, a.target_path) for p in to_c for a in p.actions} == {
        ("Disco A", "Fotos/Roma/IMG_1.jpg", "Fotos/Roma/IMG_1.jpg"),
        ("Disco A", "Fotos/Solo A/IMG_5.jpg", "Fotos/Solo A/IMG_5.jpg"),
        ("Disco B", "Todas/Solo B/IMG_8.jpg", "Fotos/Solo B/IMG_8.jpg"),
    }
    from_b = next(p for p in to_c if p.source == "Disco B")
    assert from_b.skipped[catalog_sync.SMALLER_VERSION_ELSEWHERE] == 1
    assert sorted(f for p in to_c for f in p.new_folders) == ["Fotos/Solo A", "Fotos/Solo B"]

    result = catalog_sync.sync_disks(db, ALL, ALL)
    assert result["error_count"] == 0 and not result["cancelled"]
    assert {name: t["copied"] for name, t in result["targets"].items()} == {"Disco A": 1, "Disco B": 2, "Disco C": 3}
    assert (disk_c / "Fotos" / "Roma" / "IMG_1.jpg").read_bytes() == (roma / "IMG_1.jpg").read_bytes()
    assert (disk_b / "_versiones_reducidas" / "Todas" / "Viaje Roma" / "IMG_1.jpg").is_file()   # kept aside

    # Everything everywhere: nothing left to do, and the coverage agrees
    assert all(not p.actions for target in ALL for p in catalog_sync.plan_sync(db, ALL, target))
    assert catalog.coverage(db, ALL).complete
    (run,) = recent_runs(db, 1)
    assert (run.command, run.outcome, run.volumes) == ("sincronizar", "ok", ALL)
    assert run.summary["copied"] == 6 and run.summary["targets"]["Disco C"]["copied"] == 3


def test_a_source_only_disk_gives_but_receives_nothing(db, three_connected):
    disk_a, disk_b, disk_c = three_connected
    three_layouts(disk_a, disk_b, disk_c)
    scan_three(db, disk_a, disk_b, disk_c)
    before = sorted(p.relative_to(disk_b) for p in disk_b.rglob("*"))

    result = catalog_sync.sync_disks(db, ALL, ["Disco A", "Disco C"])
    assert set(result["targets"]) == {"Disco A", "Disco C"}
    assert sorted(p.relative_to(disk_b) for p in disk_b.rglob("*")) == before
    assert (disk_a / "Fotos" / "Solo B" / "IMG_8.jpg").is_file()


def test_sync_does_not_start_without_room_or_with_a_disk_unplugged(db, three_connected, monkeypatch):
    disk_a, disk_b, disk_c = three_connected
    three_layouts(disk_a, disk_b, disk_c)
    scan_three(db, disk_a, disk_b, disk_c)
    files_before = sorted(disk_c.rglob("*"))

    monkeypatch.setattr(catalog_sync, 'free_space', lambda db, name: 10 if name == "Disco C" else 10**12)
    with pytest.raises(CatalogError, match="No cabe en «Disco C»"):
        catalog_sync.sync_disks(db, ALL, ALL)
    assert sorted(disk_c.rglob("*")) == files_before
    assert not (disk_a / "Fotos" / "Solo B").exists()   # not even the disks that had room: checked first

    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a, disk_b])
    monkeypatch.setitem(catalog._connected, 'at', None)
    with pytest.raises(CatalogError, match="Conecta «Disco C»"):
        catalog_sync.sync_disks(db, ALL, ["Disco A"])
    with pytest.raises(CatalogError, match="no tiene de dónde recibir"):
        catalog_sync.check_sync(db, ["Disco A"], ["Disco A"])


def test_sync_api_plans_and_runs_in_the_background(client, db, three_connected):
    disk_a, disk_b, disk_c = three_connected
    three_layouts(disk_a, disk_b, disk_c)
    scan_three(db, disk_a, disk_b, disk_c)

    plan = client.post("/api/catalog/sync/plan", json={"sources": ALL, "targets": ["Disco C"]}).json()
    (to_c,) = plan["plans"]
    assert to_c["files"] == 3 and to_c["free"] > 0
    assert {f["source"]: f["files"] for f in to_c["from"]} == {"Disco A": 2, "Disco B": 1}
    assert {a["source"] for a in to_c["actions"]} == {"Disco A", "Disco B"}

    bad = client.post("/api/catalog/sync/run", json={"sources": ["Disco C"], "targets": ["Disco C"]})
    assert bad.status_code == 400

    task_id = client.post("/api/catalog/sync/run", json={"sources": ALL, "targets": ["Disco C"]}).json()["task_id"]
    task = task_queue.get_task(task_id)
    assert task.done.wait(20)
    assert task.result["targets"]["Disco C"]["copied"] == 3


def test_a_small_disk_can_receive_only_the_favorites_in_the_same_folders(client, db, three_connected):
    from database import Asset
    disk_a, disk_b, disk_c = three_connected
    three_layouts(disk_a, disk_b, disk_c)
    scan_three(db, disk_a, disk_b, disk_c)
    img_5 = db.query(Copy).filter(Copy.rel_path == "Fotos/Solo A/IMG_5.jpg").one()
    db.query(Asset).filter(Asset.id == img_5.asset_id).update({"favorite": True})
    db.commit()

    plans = catalog_sync.plan_sync(db, ALL, "Disco C", favorites_only=True)
    assert [a.target_path for p in plans for a in p.actions] == ["Fotos/Solo A/IMG_5.jpg"]
    # IMG_8, and IMG_1 in its two versions (A's original, B's recompressed one)
    assert sum(p.skipped[catalog_sync.NOT_FAVORITE] for p in plans) == 3
    assert [f for p in plans for f in p.new_folders] == ["Fotos/Solo A"]

    plan = client.post("/api/catalog/sync/plan", json={"sources": ALL, "targets": ["Disco A", "Disco C"],
                                                         "favorites_only": ["Disco C"]}).json()
    assert {p["target"]: (p["files"], p["favorites_only"]) for p in plan["plans"]} == {
        "Disco A": (1, False), "Disco C": (1, True)}
    bad = client.post("/api/catalog/sync/plan", json={"sources": ALL, "targets": ["Disco A"],
                                                        "favorites_only": ["Disco C"]})
    assert bad.status_code == 400

    result = catalog_sync.sync_disks(db, ALL, ["Disco A", "Disco C"], favorites_only=["Disco C"])
    assert {name: t["copied"] for name, t in result["targets"].items()} == {"Disco A": 1, "Disco C": 1}
    assert (disk_c / "Fotos" / "Solo A" / "IMG_5.jpg").is_file()
    assert not (disk_c / "Fotos" / "Solo B").exists()
