"""
Photos copied into a project's folder after its scan: they are counted, and added by scanning it again
the way it was scanned.
"""

import shutil

from conftest import make_scene, wait_for_task
from database import Folder, Photo
from utils import analysis


def new_photos(client, folder_id):
    return client.get(f"/api/folders/new-photos/{folder_id}").json()


def filenames(client, folder_id):
    return {p["filename"] for p in client.get(f"/api/photos/list/{folder_id}").json()["photos"]}


def test_new_photos_are_counted_and_added(client, scanned):
    folder, folder_id, ids = scanned
    client.post(f"/api/photos/favorite/{ids['a.jpg']}")
    client.post(f"/api/photos/delete/{ids['b.jpg']}")
    assert new_photos(client, folder_id) == {"available": True, "new_photos": 0}   # nor the discarded one

    make_scene(100).save(folder / "new.jpg")
    make_scene(120).save(folder / "NEW2.JPG")
    (folder / "video.mov").write_bytes(b"x")
    (folder / "album").mkdir()
    make_scene(140).save(folder / "album" / "inside.jpg")   # scanned without subfolders: not looked for
    assert new_photos(client, folder_id)["new_photos"] == 2
    assert filenames(client, folder_id) == {"a.jpg", "c.jpg", "d.png"}   # looking adds nothing

    result = client.post(f"/api/folders/rescan/{folder_id}").json()
    assert (result["folder_id"], result["new_photos"], result["removed_photos"]) == (folder_id, 2, 0)
    wait_for_task(client, result["analysis_task_id"])
    assert filenames(client, folder_id) == {"a.jpg", "c.jpg", "d.png", "new.jpg", "NEW2.JPG"}
    assert client.get(f"/api/photos/get/{ids['a.jpg']}").json()["is_favorite"]
    assert new_photos(client, folder_id)["new_photos"] == 0


def test_a_project_with_subfolders_is_scanned_again_with_them(client, db, photo_folder):
    # Scanned with subfolders when there was none yet: it is remembered
    scan = client.post("/api/folders/scan", json={"path": str(photo_folder), "recursive": True}).json()
    folder_id = scan["folder_id"]
    wait_for_task(client, scan["analysis_task_id"])
    (photo_folder / "101APPLE").mkdir()
    make_scene(100).save(photo_folder / "101APPLE" / "x.jpg")
    assert new_photos(client, folder_id)["new_photos"] == 1
    result = client.post(f"/api/folders/rescan/{folder_id}").json()
    wait_for_task(client, result["analysis_task_id"])
    assert "101APPLE/x.jpg" in filenames(client, folder_id)

    # Also once it is scanned without them, or if it is a project from before it was kept
    client.post("/api/folders/scan", json={"path": str(photo_folder)})
    make_scene(120).save(photo_folder / "101APPLE" / "y.jpg")
    assert new_photos(client, folder_id)["new_photos"] == 1
    db.query(Folder).filter_by(id=folder_id).update({"recursive": None})
    db.commit()
    assert new_photos(client, folder_id)["new_photos"] == 1


def test_a_project_not_on_the_pc(client, scanned):
    folder, folder_id, ids = scanned
    folder.rename(folder.with_name("fuera"))
    assert new_photos(client, folder_id) == {"available": False, "new_photos": 0}
    assert client.post(f"/api/folders/rescan/{folder_id}").status_code == 400
    assert filenames(client, folder_id) == set(ids)   # it forgets nothing
    assert client.get("/api/folders/new-photos/999999").status_code == 404
    assert client.post("/api/folders/rescan/999999").status_code == 404


def test_photos_added_while_the_folder_is_analyzed_are_analyzed_too(client, db, scanned, monkeypatch):
    folder, folder_id, _ = scanned
    (folder / "broken.jpg").write_bytes(b"not a photo")
    make_scene(100).save(folder / "first.jpg")
    analyze, reads = analysis._analyze_file, []

    def slow(path):
        reads.append(path.name)
        if path.name == "first.jpg":
            # Another batch arrives and is scanned before this analysis ends
            shutil.copy2(folder / "c.jpg", folder / "second.jpg")
            db.add(Photo(filename="second.jpg", filepath=str(folder / "second.jpg"), folder_id=folder_id, size=1))
            db.commit()
        return analyze(path)

    monkeypatch.setattr(analysis, "_analyze_file", slow)
    result = client.post(f"/api/folders/rescan/{folder_id}").json()
    task = wait_for_task(client, result["analysis_task_id"])
    assert task["status"] == "completed", task
    assert task["result"] == {"total": 3, "analyzed": 2, "errors": 1}
    assert sorted(reads) == ["broken.jpg", "first.jpg", "second.jpg"]   # the damaged one, only once
    db.expire_all()
    assert db.query(Photo).filter_by(folder_id=folder_id, filename="second.jpg").one().phash
