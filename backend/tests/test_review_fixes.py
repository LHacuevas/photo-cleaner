"""
Regressions from the 2026-11 review: never overwrite a photo on delete/restore, keep disk
and DB in sync when a move fails, and validate search/grouping inputs.
"""

import hashlib
import shutil

import pytest

import utils.photo_files as photo_files
from conftest import make_checkerboard, make_scene, make_thumb, wait_for_task


def sha256(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rescan(client, folder):
    response = client.post("/api/folders/scan", json={"path": str(folder)})
    assert response.status_code == 200, response.text
    if response.json()["analysis_task_id"]:
        wait_for_task(client, response.json()["analysis_task_id"])
    return response.json()


def test_delete_never_overwrites_a_deleted_photo_with_the_same_name(client, scanned):
    folder, folder_id, ids = scanned
    client.post(f"/api/photos/delete/{ids['c.jpg']}")
    first_hash = sha256(folder / "cancellate" / "c.jpg")

    # A new, different c.jpg arrives (camera counter reset) and is indexed
    make_scene(30).save(folder / "c.jpg", quality=92)
    rescan(client, folder)
    photos = client.get(f"/api/photos/list/{folder_id}").json()["photos"]
    new_id = next(p["id"] for p in photos if p["filename"] == "c.jpg")
    new_hash = sha256(folder / "c.jpg")

    response = client.post(f"/api/photos/delete/{new_id}")

    assert response.status_code == 409
    assert sha256(folder / "cancellate" / "c.jpg") == first_hash
    assert sha256(folder / "c.jpg") == new_hash
    assert client.get(f"/api/photos/get/{new_id}").json()["is_deleted"] is False


def test_restore_never_overwrites_a_photo_with_the_same_name(client, scanned):
    folder, folder_id, ids = scanned
    client.post(f"/api/photos/delete/{ids['c.jpg']}")
    make_scene(30).save(folder / "c.jpg", quality=92)
    new_hash = sha256(folder / "c.jpg")

    response = client.post(f"/api/photos/restore/{ids['c.jpg']}")

    assert response.status_code == 409
    assert sha256(folder / "c.jpg") == new_hash
    assert (folder / "cancellate" / "c.jpg").exists()
    assert client.get(f"/api/photos/get/{ids['c.jpg']}").json()["is_deleted"] is True


def test_failed_move_is_undone(client, scanned, monkeypatch):
    folder, _, ids = scanned
    make_thumb(folder, "a.jpg")
    real_move = photo_files._move_file

    def move_failing_on_thumbs(source, destination):
        if "thumbs" in str(source):
            raise PermissionError("file in use")
        return real_move(source, destination)

    monkeypatch.setattr(photo_files, "_move_file", move_failing_on_thumbs)
    response = client.post(f"/api/photos/delete/{ids['a.jpg']}")

    assert response.status_code == 500
    assert (folder / "a.jpg").exists()
    assert not (folder / "cancellate" / "a.jpg").exists()
    assert client.get(f"/api/photos/get/{ids['a.jpg']}").json()["is_deleted"] is False


def test_rescan_repairs_a_photo_found_in_the_other_location(client, scanned):
    folder, _, ids = scanned
    # As if a delete had moved the file but never reached the database
    (folder / "cancellate").mkdir(exist_ok=True)
    shutil.move(folder / "c.jpg", folder / "cancellate" / "c.jpg")

    result = rescan(client, folder)

    assert result["removed_photos"] == 0
    photo = client.get(f"/api/photos/get/{ids['c.jpg']}").json()
    assert photo["is_deleted"] is True
    assert photo["filepath"] == str(folder / "cancellate" / "c.jpg")


def test_recursive_scan_skips_working_folders_regardless_of_case(client, tmp_path):
    folder = tmp_path / "mixed"
    (folder / "Web").mkdir(parents=True)
    (folder / "trip").mkdir()
    make_checkerboard().save(folder / "Web" / "x.jpg")
    make_checkerboard().save(folder / "trip" / "y.jpg")

    response = client.post("/api/folders/scan", json={"path": str(folder), "recursive": True})
    folder_id = response.json()["folder_id"]
    wait_for_task(client, response.json()["analysis_task_id"])

    filenames = [p["filename"] for p in client.get(f"/api/photos/list/{folder_id}").json()["photos"]]
    assert filenames == ["trip/y.jpg"]


def test_rotate_clears_pending_similar_groups(client, scanned):
    _, folder_id, ids = scanned
    client.post(f"/api/similar/group/{folder_id}")
    assert client.get(f"/api/similar/groups/{folder_id}").json()["total_groups"] > 0

    client.post(f"/api/photos/rotate/{ids['a.jpg']}", params={"degrees": 90})

    assert client.get(f"/api/similar/groups/{folder_id}").json()["total_groups"] == 0


@pytest.mark.parametrize("threshold", [-1, 65])
def test_group_threshold_is_validated(client, scanned, threshold):
    _, folder_id, _ = scanned
    response = client.post(f"/api/similar/group/{folder_id}", params={"threshold": threshold})
    assert response.status_code == 422


def test_search_rejects_invalid_dates(client, scanned):
    _, folder_id, _ = scanned
    response = client.post("/api/metadata/search", json={"folder_id": folder_id, "date_from": "2024/01/01"})
    assert response.status_code == 400


def test_search_compact_date_includes_the_whole_day(client, scanned):
    _, folder_id, ids = scanned
    # a.jpg was taken 2024-05-01 10:00
    response = client.post("/api/metadata/search", json={"folder_id": folder_id, "date_to": "20240501"})
    assert response.status_code == 200, response.text
    assert ids["a.jpg"] in [p["id"] for p in response.json()["photos"]]


def test_writes_from_other_websites_are_rejected(client, scanned):
    folder, _, ids = scanned

    response = client.post(f"/api/photos/delete/{ids['a.jpg']}", headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert (folder / "a.jpg").exists()


def test_writes_from_the_local_frontend_are_allowed(client, scanned):
    _, _, ids = scanned
    response = client.post(f"/api/photos/favorite/{ids['a.jpg']}", headers={"Origin": "http://localhost:3000"})
    assert response.status_code == 200


def test_unknown_host_is_rejected(client):
    # DNS rebinding: a website's own domain resolved to 127.0.0.1
    response = client.get("/api/folders/list", headers={"Host": "evil.example"})
    assert response.status_code == 403


def test_unhandled_error_keeps_cors_headers(client, monkeypatch):
    def boom():
        raise RuntimeError("boom")

    monkeypatch.setattr("main.ImageProcessor.check_ffmpeg", boom)
    response = client.get("/api/health", headers={"Origin": "http://localhost:3000"})

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_unexpected_place_search_response_is_a_502(client, monkeypatch):
    import io
    import api.geo as geo

    geo._search_places.cache_clear()
    monkeypatch.setattr(geo.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b'{"error": "rate limited"}'))
    response = client.get("/api/geo/search", params={"q": "Barcelona"})

    assert response.status_code == 502
