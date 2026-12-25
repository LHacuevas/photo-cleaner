"""
Taking a project off the list: nothing is deleted, and scanning its folder again brings it back as it was.
"""

from conftest import make_scene, wait_for_task
from utils.project_backup import check_projects, read_project


def listed(client):
    return {f["id"]: f for f in client.get("/api/folders/list").json()}


def scan(client, path, recursive=False):
    result = client.post("/api/folders/scan", json={"path": str(path), "recursive": recursive}).json()
    if result["analysis_task_id"]:
        wait_for_task(client, result["analysis_task_id"])
    return result


def files_of(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_hidden_project_comes_back_with_its_marks(client, scanned):
    folder, folder_id, ids = scanned
    client.post(f"/api/photos/favorite/{ids['a.jpg']}")
    client.post(f"/api/photos/delete/{ids['b.jpg']}")
    before, files = listed(client)[folder_id], files_of(folder)

    assert client.post(f"/api/folders/hide/{folder_id}").status_code == 200
    assert folder_id not in listed(client)
    assert files_of(folder) == files

    assert scan(client, folder)["folder_id"] == folder_id
    after = listed(client)[folder_id]
    assert (after["favorites_count"], after["deleted_count"], after["total_photos"]) == (1, 1, 3)
    assert after["favorites_count"] == before["favorites_count"]


def test_hiding_an_unknown_project_is_a_404(client):
    assert client.post("/api/folders/hide/999999").status_code == 404


def test_hidden_projects_are_not_checked(client, db, scanned):
    _, folder_id, _ = scanned
    listed_before = check_projects(db)
    client.post(f"/api/folders/hide/{folder_id}")
    db.expire_all()
    listed_after = check_projects(db)
    assert (listed_before["checked"] + len(listed_before["errors"])
            - listed_after["checked"] - len(listed_after["errors"])) == 1


def test_files_of_a_hidden_project_go_with_the_one_that_contains_it(client, db, tmp_path):
    parent, child = tmp_path / "trip", tmp_path / "trip" / "day1"
    child.mkdir(parents=True)
    make_scene(0).save(parent / "a.jpg")
    make_scene(60).save(child / "b.jpg")
    child_id = scan(client, child)["folder_id"]
    parent_id = scan(client, parent, recursive=True)["folder_id"]

    def sent():
        db.expire_all()
        project = read_project(db, parent_id)
        size = client.get(f"/api/folders/sizes/{parent_id}").json()["total"]
        return {f.relative for f in project.files}, project.other_projects, size

    files, others, size = sent()
    assert (files, others) == ({"a.jpg"}, ["day1"])
    client.post(f"/api/folders/hide/{child_id}")
    files, others, size_with_child = sent()
    assert (files, others) == ({"a.jpg", "day1/b.jpg"}, [])
    assert size_with_child > size
