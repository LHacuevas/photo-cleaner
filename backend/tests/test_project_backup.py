"""
Sending a project of the PC to the backup disks: only what each lacks, verified, recorded in the
catalog without a scan, never overwriting, and without the discarded photos.
"""

import hashlib
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import make_checkerboard, make_scene, wait_for_task
from database import Asset, Copy, Folder, Photo, PhotoSimilarGroup, SimilarGroup, Volume, utcnow
from test_catalog import _copy_file, disks, empty_catalog  # noqa: F401 (fixtures)
from utils import catalog, catalog_runs, project_backup
from utils.catalog import CatalogError, VolumeInfo
from utils.catalog_runs import finish_run, recent_runs, start_run


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def paths_on(db, name):
    volume = db.query(Volume).filter_by(name=name).one()
    db.expire_all()
    return {c.rel_path: c for c in db.query(Copy).filter_by(volume_id=volume.id)}


@pytest.fixture
def project(client, db, disks, monkeypatch):  # noqa: F811 (fixture)
    """
    A project on the PC: Movil/ with IMG_1 (favorite), IMG_2, dia2/IMG_3, IMG_9 (discarded), a video,
    an empty file and a repeated copy of IMG_1. Disk A has IMG_2 in an old folder; disk B, something else.
    """
    # The projects of other tests have the same pictures, and a discarded photo kept in one is left alone
    for table in (PhotoSimilarGroup, SimilarGroup, Photo, Folder):
        db.query(table).delete()
    db.commit()
    disk_a, disk_b = disks
    folder = disk_a.parent / "pc" / "Movil"
    (folder / "dia2").mkdir(parents=True)
    fake = catalog.volume_info
    monkeypatch.setattr(catalog, 'volume_info', lambda path, size=True: (
        VolumeInfo(folder.parent, "SERIAL-PC", "pc", 10**12) if folder.parent in [Path(path), *Path(path).parents]
        else fake(path, size)))

    make_scene(0).save(folder / "IMG_1.jpg", quality=92)
    make_checkerboard().save(folder / "IMG_2.jpg", quality=92)
    make_scene(40).save(folder / "dia2" / "IMG_3.jpg", quality=92)
    make_scene(90).save(folder / "IMG_9.jpg", quality=92)
    response = client.post("/api/folders/scan", json={"path": str(folder), "recursive": True}).json()
    wait_for_task(client, response["analysis_task_id"])
    photos = client.get(f"/api/photos/list/{response['folder_id']}").json()["photos"]
    ids = {p["filename"]: p["id"] for p in photos}
    client.post(f"/api/photos/favorite/{ids['IMG_1.jpg']}")
    assert client.post(f"/api/photos/delete/{ids['IMG_9.jpg']}").status_code == 200
    (folder / "video.mp4").write_bytes(b"a video")
    (folder / "empty.jpg").write_bytes(b"")
    _copy_file(folder / "IMG_1.jpg", folder / "dia2" / "copy.jpg")

    _copy_file(folder / "IMG_2.jpg", disk_a / "Fotos" / "Viejas" / "otra.jpg")
    make_scene(200).save(disk_b / "x.jpg", quality=92)
    (disk_b / "Pictures").mkdir()
    shutil.move(disk_b / "x.jpg", disk_b / "Pictures" / "x.jpg")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    return folder, response["folder_id"], disk_a, disk_b


BOTH = [("Disco A", None), ("Disco B", None)]


def test_each_disk_gets_what_it_lacks_and_the_catalog_knows(db, project):
    folder, folder_id, disk_a, disk_b = project

    plan = project_backup.preview(db, folder_id, BOTH)
    a, b = plan['plans']
    assert (a['folder'], a['files'], a['present']) == ("Fotos/Movil", 3, 1)
    assert (b['folder'], b['files'], b['present']) == ("Pictures/Movil", 4, 0)
    assert a['skipped'] == {project_backup.EMPTY_FILE: 1, project_backup.REPEATED: 1}
    assert plan['coverage'] == {'files': 5, 'none': 4, 'one': 1, 'two_or_more': 0, 'unreadable': 0, 'safe': False,
                                'disks': {"Disco A": 1, "Disco B": 0}}
    assert not (disk_a / "Fotos" / "Movil").exists()   # a preview writes nothing

    result = project_backup.send_project(db, folder_id, BOTH)
    assert result['error_count'] == 0 and not result['cancelled']
    assert {name: t['copied'] for name, t in result['targets'].items()} == {"Disco A": 3, "Disco B": 4}
    assert result['coverage'] == {'files': 5, 'none': 0, 'one': 0, 'two_or_more': 5, 'unreadable': 0, 'safe': True,
                                  'disks': {"Disco A": 5, "Disco B": 5}}
    sent = {p.relative_to(disk_b / "Pictures" / "Movil").as_posix() for p in (disk_b / "Pictures" / "Movil").rglob("*")
            if p.is_file()}
    assert "IMG_2.jpg" in sent and "video.mp4" in sent and len(sent) == 4
    assert not any("IMG_9" in name or name.split("/")[0] in ("thumbs", "web", "preferite", "cancellate") for name in sent)
    copy = paths_on(db, "Disco B")["Pictures/Movil/IMG_2.jpg"]
    assert copy.sha256 == sha(folder / "IMG_2.jpg") and copy.verified_at and copy.asset_id

    # The project's favorite is one of the archive now
    favorite = db.query(Asset).filter_by(sha256=sha(folder / "IMG_1.jpg")).one()
    assert favorite.favorite and result['favorites'] == 1
    assert recent_runs(db, 1)[0].command == 'enviar' and recent_runs(db, 1)[0].outcome == 'ok'

    # A scan finds everything as recorded, and nothing is left to send
    scan = catalog.scan(db, disk_b)
    assert (scan.new, scan.changed, scan.missing, scan.unchanged) == (0, 0, 0, 5)
    assert [p['files'] for p in project_backup.preview(db, folder_id, BOTH)['plans']] == [0, 0]


def test_never_overwrites_and_recognises_what_was_copied_by_hand(db, project):
    folder, folder_id, disk_a, _ = project
    there = disk_a / "Backup" / "Movil"
    # Copied outside the app and not scanned. As the Explorer does, with the date of the original
    (there / "dia2").mkdir(parents=True)
    shutil.copy2(folder / "dia2" / "IMG_3.jpg", there / "dia2" / "IMG_3.jpg")
    make_scene(150).save(there / "IMG_1.jpg", quality=92)                     # another photo with the same name
    before = sha(there / "IMG_1.jpg")
    targets = [("Disco A", "\\Backup\\Movil\\")]

    plan = project_backup.preview(db, folder_id, targets)['plans'][0]
    assert (plan['folder'], plan['register'], plan['renamed']) == ("Backup/Movil", 1, 1)
    result = project_backup.send_project(db, folder_id, targets)
    assert (result['targets']["Disco A"]['copied'], result['targets']["Disco A"]['registered']) == (2, 1)
    assert sha(there / "IMG_1.jpg") == before
    catalogued = paths_on(db, "Disco A")
    assert "Backup/Movil/dia2/IMG_3.jpg" in catalogued
    assert catalogued["Backup/Movil/IMG_1 (2).jpg"].sha256 == sha(folder / "IMG_1.jpg")


def test_a_copy_deleted_by_hand_does_not_count_and_is_sent_again(db, project):
    folder, folder_id, _, disk_b = project
    project_backup.send_project(db, folder_id, [("Disco B", None)])
    lost = disk_b / "Pictures" / "Movil" / "IMG_2.jpg"
    lost.unlink()
    plan = project_backup.preview(db, folder_id, [("Disco B", None)])
    assert plan['plans'][0]['files'] == 1 and plan['plans'][0]['folder'] == "Pictures/Movil"
    result = project_backup.send_project(db, folder_id, [("Disco B", None)])
    assert result['error_count'] == 0 and sha(lost) == sha(folder / "IMG_2.jpg")


def test_refuses_bad_targets(db, project, monkeypatch):
    _, folder_id, disk_a, _ = project
    for path in ("../fuera", "Fotos/a:b", "_papelera/Movil", "C:\\Fotos"):
        with pytest.raises(CatalogError):
            project_backup.preview(db, folder_id, [("Disco A", path)])
    with pytest.raises(CatalogError, match="Elige"):
        project_backup.send_project(db, folder_id, [])

    monkeypatch.setattr(project_backup, 'FREE_SPACE_MARGIN', 10**18)
    with pytest.raises(CatalogError, match="No cabe"):
        project_backup.send_project(db, folder_id, BOTH)
    assert not (disk_a / "Fotos" / "Movil").exists()

    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a])
    with pytest.raises(CatalogError, match="Conecta"):
        project_backup.preview(db, folder_id, BOTH)


def test_from_the_api(client, project):
    _, folder_id, _, disk_b = project
    body = {"folder_id": folder_id, "targets": [{"volume": "Disco B"}]}
    plan = wait_for_task(client, client.post("/api/catalog/project/plan", json=body).json()["task_id"])
    assert plan["status"] == "completed", plan
    assert plan["result"]["plans"][0]["folder"] == "Pictures/Movil"
    body["targets"][0]["path"] = "Pictures/2024 Movil"
    run = wait_for_task(client, client.post("/api/catalog/project/run", json=body).json()["task_id"])
    assert run["status"] == "completed" and run["result"]["targets"]["Disco B"]["copied"] == 4
    assert (disk_b / "Pictures" / "2024 Movil" / "video.mp4").is_file()
    assert client.post("/api/catalog/project/run", json={"folder_id": folder_id, "targets": []}).status_code == 400


def _discard(client, db, folder_id, *names):
    for name in names:
        photo = db.query(Photo).filter(Photo.folder_id == folder_id, Photo.filename.in_(
            [name, name.replace("/", "\\")])).one()
        assert client.post(f"/api/photos/delete/{photo.id}").status_code == 200


def test_what_is_discarded_after_sending_can_be_discarded_on_the_disks(client, db, project, monkeypatch):
    folder, folder_id, disk_a, disk_b = project
    project_backup.send_project(db, folder_id, BOTH)
    first = project_backup.preview(db, folder_id, [])['discards']
    assert (first['discarded'], first['on_disks'], first['disks']) == (1, 0, {})   # IMG_9 was never sent

    _discard(client, db, folder_id, "dia2/IMG_3.jpg")
    plan = project_backup.preview(db, folder_id, BOTH)
    assert plan['discards']['disks'] == {"Disco A": 1, "Disco B": 1} and plan['discards']['marked'] == 0
    assert card(client, folder_id)["discards"]["on_disks"] == 1
    on_a, on_b = disk_a / "Fotos/Movil/dia2/IMG_3.jpg", disk_b / "Pictures/Movil/dia2/IMG_3.jpg"
    assert on_a.is_file() and on_b.is_file()   # looking changes nothing

    # Another decision waiting in the archive is not carried out from here
    other = db.query(Asset).join(Copy).filter(Copy.rel_path == "Pictures/x.jpg").one()
    other.discarded = True
    db.commit()

    # Only disk B is connected: disk A is left pending
    everywhere = catalog._drive_roots
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_b])
    with pytest.raises(CatalogError, match="Conecta"):
        project_backup.discard_on_disks(db, folder_id, ["Disco A"])
    body = {"folder_id": folder_id, "targets": [{"volume": "Disco B"}]}
    run = wait_for_task(client, client.post("/api/catalog/project/discard", json=body).json()["task_id"])
    assert run["status"] == "completed", run
    assert (run["result"]["trashed"], run["result"]["error_count"]) == (1, 0)
    assert not on_b.exists() and (disk_b / "_papelera/Pictures/Movil/dia2/IMG_3.jpg").is_file()
    assert (disk_b / "Pictures/x.jpg").is_file()
    assert on_a.is_file()
    assert run["result"]["discards"]["disks"] == {"Disco A": 1} and run["result"]["discards"]["marked"] == 1
    assert not card(client, folder_id)["outdated"] and card(client, folder_id)["coverage"]["safe"]

    monkeypatch.setattr(catalog, '_drive_roots', everywhere)
    assert project_backup.discard_on_disks(db, folder_id, ["Disco A"])['trashed'] == 1
    assert not on_a.exists() and (disk_a / "_papelera/Fotos/Movil/dia2/IMG_3.jpg").is_file()
    db.expire_all()
    with pytest.raises(CatalogError, match="ya no tienen"):
        project_backup.discard_on_disks(db, folder_id, ["Disco A"])
    assert [p['files'] for p in project_backup.preview(db, folder_id, BOTH)['plans']] == [0, 0]   # nor sent again


def test_discarded_photos_that_must_stay_on_the_disks(client, db, project):
    """Identical to one kept, favorite of the archive, or also in another folder of a disk"""
    folder, folder_id, disk_a, disk_b = project
    project_backup.send_project(db, folder_id, BOTH)
    # IMG_1 has an identical copy in the project (dia2/copy.jpg); IMG_2 is also in Fotos/Viejas of disk A
    _discard(client, db, folder_id, "IMG_1.jpg", "IMG_2.jpg", "dia2/IMG_3.jpg")
    db.query(Asset).filter_by(sha256=sha(disk_b / "Pictures/Movil/dia2/IMG_3.jpg")).one().favorite = True
    db.commit()
    before = {p for disk in (disk_a, disk_b) for p in disk.rglob("*.jpg")}

    found = project_backup.preview(db, folder_id, BOTH)['discards']
    assert (found['discarded'], found['on_disks'], found['disks']) == (4, 0, {})
    assert (found['kept'], found['favorites'], found['elsewhere']) == (1, 1, 1)
    with pytest.raises(CatalogError, match="ya no tienen"):
        project_backup.discard_on_disks(db, folder_id, ["Disco A", "Disco B"])
    assert {p for disk in (disk_a, disk_b) for p in disk.rglob("*.jpg")} == before

    # Without its file in cancellate/ there is nothing to compare: it is counted, not guessed
    (folder / "cancellate" / "IMG_9.jpg").unlink()
    assert project_backup.preview(db, folder_id, [])['discards']['unknown'] == 1


def test_a_discarded_photo_kept_in_another_project_stays(client, db, project):
    folder, folder_id, _, disk_b = project
    project_backup.send_project(db, folder_id, BOTH)
    other = folder.parent / "Album"
    _copy_file(folder / "dia2" / "IMG_3.jpg", other / "best.jpg")
    scan = client.post("/api/folders/scan", json={"path": str(other), "recursive": True}).json()
    wait_for_task(client, scan["analysis_task_id"])
    _discard(client, db, folder_id, "dia2/IMG_3.jpg")
    found = project_backup.preview(db, folder_id, [])['discards']
    assert (found['on_disks'], found['kept']) == (0, 1)
    assert (disk_b / "Pictures/Movil/dia2/IMG_3.jpg").is_file()


def card(client, folder_id):
    return next(f for f in client.get("/api/folders/list").json() if f["id"] == folder_id)["backup"]


def test_the_card_keeps_the_last_check_until_something_changes(client, db, project):
    folder, folder_id, disk_a, _ = project
    assert card(client, folder_id) is None   # never compared

    check = wait_for_task(client, client.post("/api/catalog/project/check").json()["task_id"])
    assert check["status"] == "completed" and check["result"]["checked"] >= 1
    first = card(client, folder_id)
    assert first["coverage"]["disks"] == {"Disco A": 1, "Disco B": 0} and not first["outdated"]
    assert not (disk_a / "Fotos" / "Movil").exists()   # it copies nothing

    # Sending updates it, and its own entry in the history does not make it old
    sent = project_backup.send_project(db, folder_id, BOTH)
    after = card(client, folder_id)
    assert after["coverage"] == sent["coverage"] and after["coverage"]["safe"] and not after["outdated"]
    assert after["checked_at"] > first["checked_at"]

    # Trash emptied, or another disk scanned: still good. Its disk scanned: some files may be missing
    for command, volume, outdated in (("vaciar", "Disco A", False), ("escanear", "Otro", False),
                                      ("escanear", "Disco A", True)):
        finish_run(db, start_run(db, command, [volume]), "ok")
        assert card(client, folder_id)["outdated"] is outdated, (command, volume)
    project_backup.preview(db, folder_id, [])
    assert not card(client, folder_id)["outdated"]

    # A new photo in the project
    make_scene(120).save(folder / "IMG_NEW.jpg", quality=92)
    scan = client.post("/api/folders/scan", json={"path": str(folder), "recursive": True}).json()
    wait_for_task(client, scan["analysis_task_id"])
    assert card(client, folder_id)["outdated"]
    project_backup.preview(db, folder_id, [])
    now = card(client, folder_id)
    assert not now["outdated"] and now["coverage"]["none"] == 1 and not now["coverage"]["safe"]

    # And a discarded one taken back
    photo = db.query(Photo).filter_by(folder_id=folder_id, filename="IMG_9.jpg").one()
    assert client.post(f"/api/photos/restore/{photo.id}").status_code == 200
    assert card(client, folder_id)["outdated"]

    # A project no longer on the PC keeps what was known of it
    folder.rename(folder.with_name("Movil fuera"))
    result = project_backup.check_projects(db)
    assert any(e.startswith("Movil:") for e in result["errors"])
    assert card(client, folder_id)["coverage"] == now["coverage"]


def test_a_run_finished_in_the_same_clock_tick_as_the_check_is_part_of_it(client, db, project, monkeypatch):
    """The Windows clock moves in steps: a task and the check it ends with can have the same time"""
    _, folder_id, _, _ = project
    project_backup.send_project(db, folder_id, BOTH)
    now = utcnow() + timedelta(minutes=1)
    for module in (catalog_runs, project_backup):
        monkeypatch.setattr(module, 'utcnow', lambda: now)

    finish_run(db, start_run(db, "descartar", ["Disco A"]), "ok")
    project_backup.preview(db, folder_id, [])
    assert not card(client, folder_id)["outdated"]

    # Still running after the check: its disk may lose files
    run = start_run(db, "descartar", ["Disco A"])
    assert card(client, folder_id)["outdated"]
    now += timedelta(milliseconds=1)
    finish_run(db, run, "ok")
    assert card(client, folder_id)["outdated"]
    project_backup.preview(db, folder_id, [])
    assert not card(client, folder_id)["outdated"]
