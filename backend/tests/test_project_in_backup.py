"""
Taking out of a project what the backup disks already have: only what is there whole, without losing
anything, and without it passing for a discarded photo that the disks should lose too.
"""

import pytest

from conftest import make_scene, wait_for_task
from database import Asset, Photo, VideoReduction
from test_catalog import _copy_file, disks, empty_catalog  # noqa: F401 (fixtures)
from test_live_photo import ID_1, ID_2, save_still, save_video
from test_project_backup import BOTH, project, sha  # noqa: F401 (fixture)
from utils import catalog, project_backup, project_in_backup
from utils.catalog import CatalogError
from utils.photo_reduce import set_discarded


def found(db, folder_id):
    db.expire_all()
    return {item['path']: item for item in project_in_backup.find(db, folder_id)['items']}


def run(client, path, **body):
    response = client.post(f"/api/catalog/project/in-backup{path}", json=body)
    assert response.status_code == 200, response.text
    return wait_for_task(client, response.json()["task_id"])


def test_each_file_on_the_disks_is_shown_with_its_copies(client, db, project):  # noqa: F811
    folder, folder_id, disk_a, _ = project
    result = run(client, "", folder_id=folder_id)["result"]
    assert [item['path'] for item in result['items']] == ['IMG_2.jpg']
    item = result['items'][0]
    assert item['disks'] == 1 and item['photo_id'] and not item['live']
    assert item['copies'] == [{'disk': 'Disco A', 'path': 'Fotos/Viejas/otra.jpg', 'connected': True,
                               'size': (folder / 'IMG_2.jpg').stat().st_size, 'sha256': sha(folder / 'IMG_2.jpg'),
                               'reduced': False}]
    assert result['removed'] == {'files': 0, 'bytes': 0} and result['left_out'] == {}

    (disk_a / "Fotos" / "Viejas" / "otra.jpg").unlink()   # deleted by hand: the catalog still has it
    assert found(db, folder_id) == {}


def test_taken_out_it_is_not_sent_nor_offered_to_be_discarded_on_the_disks(client, db, project):  # noqa: F811
    folder, folder_id, disk_a, disk_b = project
    # The project's place on the disk is the folder of that copy: a discarded photo there would be offered
    project_backup.send_project(db, folder_id, [("Disco A", "Movil"), ("Disco B", "Movil")])
    before = {path: path.read_bytes() for disk in (disk_a, disk_b) for path in disk.rglob('*') if path.is_file()}

    everything = found(db, folder_id)
    assert set(everything) == {'IMG_1.jpg', 'IMG_2.jpg', 'dia2/IMG_3.jpg', 'dia2/copy.jpg', 'video.mp4'}
    assert {item['disks'] for item in everything.values()} == {2}
    result = run(client, "/remove", folder_id=folder_id, paths=['IMG_2.jpg', 'dia2/IMG_3.jpg', 'video.mp4'])["result"]
    assert result['moved'] == ['IMG_2.jpg', 'dia2/IMG_3.jpg', 'video.mp4'] and result['error_count'] == 0
    assert result['removed']['files'] == 3
    trash = folder / "cancellate"
    assert (trash / "IMG_2.jpg").is_file() and (trash / "dia2" / "IMG_3.jpg").is_file()
    assert (trash / "_ya_en_backup" / "video.mp4").is_file() and not (folder / "video.mp4").exists()
    assert set(found(db, folder_id)) == {'IMG_1.jpg', 'dia2/copy.jpg'}

    discards = project_backup.preview(db, folder_id, BOTH)['discards']
    assert discards['on_disks'] == 0 and discards['discarded'] == 1   # only IMG_9, discarded before sending
    with pytest.raises(CatalogError):
        project_backup.discard_on_disks(db, folder_id, ["Disco A"])
    assert {path: path.read_bytes() for path in before} == before

    result = run(client, "/restore", folder_id=folder_id)["result"]
    assert len(result['moved']) == 3 and result['removed'] == {'files': 0, 'bytes': 0}
    assert (folder / "IMG_2.jpg").is_file() and (folder / "dia2" / "IMG_3.jpg").is_file() and (folder / "video.mp4").is_file()
    db.expire_all()
    assert db.query(Photo).filter(Photo.in_backup.is_(True)).count() == 0

    # Discarded by hand afterwards, it is a discarded photo like any other
    photo = db.query(Photo).filter_by(folder_id=folder_id, filename='IMG_2.jpg').one()
    client.post(f"/api/photos/delete/{photo.id}")
    db.expire_all()
    assert project_backup.preview(db, folder_id, [])['discards']['elsewhere'] == 1   # also in Fotos/Viejas


def test_a_discarded_photo_identical_to_one_taken_out_is_left_on_the_disks(client, db, project):  # noqa: F811
    folder, folder_id, *_ = project
    _copy_file(folder / "dia2" / "IMG_3.jpg", folder / "IMG_3b.jpg")
    scan = client.post("/api/folders/scan", json={"path": str(folder), "recursive": True}).json()
    wait_for_task(client, scan["analysis_task_id"])
    project_backup.send_project(db, folder_id, [("Disco A", "Movil")])
    project_in_backup.remove(db, folder_id, ['dia2/IMG_3.jpg'])
    client.post(f"/api/photos/delete/{db.query(Photo).filter_by(folder_id=folder_id, filename='IMG_3b.jpg').one().id}")
    db.expire_all()
    discards = project_backup.preview(db, folder_id, [])['discards']
    assert discards['on_disks'] == 0 and discards['kept'] == 1


def test_nothing_moves_if_the_disks_do_not_have_it_any_more(db, project):  # noqa: F811
    folder, folder_id, disk_a, _ = project
    (disk_a / "Fotos" / "Viejas" / "otra.jpg").unlink()   # after the page was loaded
    result = project_in_backup.remove(db, folder_id, ['IMG_2.jpg', 'IMG_1.jpg', '../fuera.jpg'])
    assert result['moved'] == [] and result['error_count'] == 3
    assert (folder / "IMG_2.jpg").is_file() and (folder / "IMG_1.jpg").is_file()


def test_a_favorite_taken_out_is_a_favorite_of_the_archive(db, project):  # noqa: F811
    folder, folder_id, disk_a, _ = project
    _copy_file(folder / "IMG_1.jpg", disk_a / "Fotos" / "favorita.jpg")
    catalog.scan(db, disk_a, name="Disco A")
    content = sha(folder / "IMG_1.jpg")
    assert found(db, folder_id)['IMG_1.jpg']['favorite']
    project_in_backup.remove(db, folder_id, ['IMG_1.jpg'])
    db.expire_all()
    assert db.query(Asset).filter_by(sha256=content).one().favorite


def test_what_the_archive_is_going_to_discard_is_not_a_backup(db, project):  # noqa: F811
    folder, folder_id, *_ = project
    set_discarded(db, [db.query(Asset).filter_by(sha256=sha(folder / "IMG_2.jpg")).one().id], True)
    result = project_in_backup.find(db, folder_id)
    assert result['items'] == [] and result['left_out'] == {'discarded': 1}


def test_live_photos_only_whole_and_edits_with_their_photo(client, db, project):  # noqa: F811
    folder, folder_id, disk_a, _ = project
    save_still(folder / "L1.JPG", ID_1, shift=11)      # whole on the disk, with its edits
    save_video(folder / "L1.MOV", ID_1, b"one")
    (folder / "L1.AAE").write_bytes(b"edits one")
    save_still(folder / "L2.JPG", ID_2, shift=22)      # only the photo is on the disk
    save_video(folder / "L2.MOV", ID_2, b"two")
    make_scene(33).save(folder / "P3.jpg", quality=92)   # only its edits are on the disk
    (folder / "P3.AAE").write_bytes(b"edits three")
    for name in ("L1.JPG", "L1.MOV", "L1.AAE", "L2.JPG", "P3.AAE"):
        _copy_file(folder / name, disk_a / "Fotos" / "iPhone" / name)
    catalog.scan(db, disk_a, name="Disco A")
    scan = client.post("/api/folders/scan", json={"path": str(folder), "recursive": True}).json()
    wait_for_task(client, scan["analysis_task_id"])

    result = project_in_backup.find(db, folder_id)
    items = {item['path']: item for item in result['items']}
    assert set(items) == {'IMG_2.jpg', 'L1.JPG'}
    assert items['L1.JPG']['live'] and items['L1.JPG']['files'] == 3
    assert result['left_out'] == {'live': 1, 'edits': 1}

    assert project_in_backup.remove(db, folder_id, ['L1.JPG', 'L2.JPG'])['moved'] == ['L1.JPG']
    names = {path.name for path in folder.iterdir()}
    assert not {'L1.JPG', 'L1.MOV', 'L1.AAE'} & names and {'L2.JPG', 'L2.MOV', 'P3.jpg', 'P3.AAE'} <= names
    assert project_backup.preview(db, folder_id, [])['discards']['videos'] == 0
    project_in_backup.restore(db, folder_id, ['L1.JPG'])
    assert {'L1.JPG', 'L1.MOV', 'L1.AAE'} <= {path.name for path in folder.iterdir()}


def test_a_reduced_version_on_the_disks_is_told_apart(db, project):  # noqa: F811
    folder, folder_id, disk_a, _ = project
    original, reduced = folder / "IMG_2.jpg", disk_a / "Fotos" / "Viejas" / "otra.jpg"
    content = sha(original)
    make_scene(7).save(reduced, quality=40)
    db.add(VideoReduction(kind='photo', original_sha256=content, reduced_sha256=sha(reduced), status='accepted'))
    db.commit()
    try:
        catalog.scan(db, disk_a, name="Disco A")
        copy = found(db, folder_id)['IMG_2.jpg']['copies'][0]
        assert copy['reduced'] and copy['sha256'] == sha(reduced) and copy['size'] < original.stat().st_size
    finally:
        db.query(VideoReduction).delete()
        db.commit()


def test_project_files_are_served_only_from_the_project(client, project):  # noqa: F811
    folder, folder_id, *_ = project
    (folder.parent / "secret.txt").write_text("no")
    url = f"/api/catalog/project/{folder_id}/file"
    assert client.get(url, params={"path": "video.mp4"}).content == b"a video"
    assert client.get(url, params={"path": "../secret.txt"}).status_code == 404
    assert client.get(url, params={"path": str(folder.parent / "secret.txt")}).status_code == 404
    assert client.post("/api/catalog/project/in-backup/remove", json={"folder_id": folder_id, "paths": []}).status_code == 400
