import os
import shutil

import piexif
import pytest
from PIL import Image

import backup
from utils.image_processing import ImageProcessor

requires_ffmpeg = pytest.mark.skipif(not ImageProcessor.check_ffmpeg(), reason="FFmpeg not available")

# Test photos are 600x400: a 300 px long side makes the light mode reduce them
SMALL_SIDE = "300"


def _copied_folder(destination):
    """The only folder in the backup (named after the source, plus its id if names collide)"""
    (folder,) = destination.iterdir()
    return folder


def _favorite(client, photo_id):
    assert client.post(f"/api/photos/favorite/{photo_id}").json()["is_favorite"] is True


def _long_side(path):
    with Image.open(path) as img:
        return max(img.size)


@requires_ffmpeg
def test_light_mode_reduces_all_but_favorites(client, scanned, tmp_path):
    folder, folder_id, ids = scanned
    _favorite(client, ids["b.jpg"])
    (folder / "video.mp4").write_bytes(b"video")
    destination = tmp_path / "backup"

    assert backup.main([str(destination), "--modo", "ligero", "--lado", SMALL_SIDE, "--carpetas", str(folder_id)]) == 0

    copy = _copied_folder(destination)
    assert _long_side(copy / "a.jpg") == 300
    assert _long_side(copy / "c.jpg") == 300
    # Flat-color PNG: its reduction is bigger than the original, so the original is kept
    assert (copy / "d.png").read_bytes() == (folder / "d.png").read_bytes()
    assert (copy / "b.jpg").read_bytes() == (folder / "b.jpg").read_bytes()  # favorite: original
    assert (copy / "video.mp4").read_bytes() == b"video"  # not indexed, still copied
    assert not any(name in os.listdir(copy) for name in ("web", "thumbs", "preferite", "cancellate"))
    # The reduced copy keeps the original's EXIF and file dates
    assert piexif.load(str(copy / "a.jpg"))["Exif"][piexif.ExifIFD.DateTimeOriginal] == b"2024:05:01 10:00:00"
    assert abs((copy / "a.jpg").stat().st_mtime - (folder / "a.jpg").stat().st_mtime) < 2


def test_light_mode_keeps_photos_smaller_than_the_side(scanned, tmp_path):
    folder, folder_id, _ = scanned
    destination = tmp_path / "backup"

    assert backup.main([str(destination), "--modo", "ligero", "--carpetas", str(folder_id)]) == 0

    copy = _copied_folder(destination)
    for name in ("a.jpg", "b.jpg", "c.jpg", "d.png"):
        assert (copy / name).read_bytes() == (folder / name).read_bytes()


def test_complete_mode_copies_originals_and_skips_deleted(client, scanned, tmp_path):
    folder, folder_id, ids = scanned
    assert client.post(f"/api/photos/delete/{ids['c.jpg']}").status_code == 200
    destination = tmp_path / "backup"

    assert backup.main([str(destination), "--modo", "completo", "--carpetas", str(folder_id)]) == 0

    copy = _copied_folder(destination)
    assert sorted(os.listdir(copy)) == ["a.jpg", "b.jpg", "d.png"]
    assert (copy / "b.jpg").read_bytes() == (folder / "b.jpg").read_bytes()


@requires_ffmpeg
def test_rerun_skips_what_is_up_to_date_and_redoes_the_rest(scanned, tmp_path, capsys):
    folder, folder_id, _ = scanned
    destination = tmp_path / "backup"
    args = [str(destination), "--carpetas", str(folder_id), "--modo"]

    assert backup.main(args + ["ligero", "--lado", SMALL_SIDE]) == 0
    capsys.readouterr()
    assert backup.main(args + ["ligero", "--lado", SMALL_SIDE]) == 0
    assert "Todo está al día" in capsys.readouterr().out

    # Another side: the reduced copies are made again
    assert backup.main(args + ["ligero", "--lado", "400"]) == 0
    assert _long_side(_copied_folder(destination) / "a.jpg") == 400

    # Complete mode: the originals replace them
    assert backup.main(args + ["completo"]) == 0
    assert (_copied_folder(destination) / "a.jpg").read_bytes() == (folder / "a.jpg").read_bytes()


def test_simulate_copies_nothing(scanned, tmp_path):
    _, folder_id, _ = scanned
    destination = tmp_path / "backup"
    assert backup.main([str(destination), "--modo", "completo", "--simular", "--carpetas", str(folder_id)]) == 0
    assert not destination.exists()


def test_destination_inside_an_indexed_folder_is_refused(scanned):
    folder, folder_id, _ = scanned
    assert backup.main([str(folder / "backup"), "--modo", "completo", "--carpetas", str(folder_id)]) == 1
    assert not (folder / "backup").exists()


@requires_ffmpeg
def test_compare_estimates_the_light_mode(scanned, capsys):
    _, folder_id, _ = scanned
    assert backup.main(["--lado", SMALL_SIDE, "--carpetas", str(folder_id)]) == 0
    out = capsys.readouterr().out
    assert "completo:" in out
    assert "ligero 300 px:" in out and "(4 fotos reducidas)" in out


def test_missing_folder_is_reported(scanned, tmp_path, capsys):
    folder, folder_id, _ = scanned
    moved = tmp_path / "moved"
    shutil.move(folder, moved)
    try:
        assert backup.main(["--carpetas", str(folder_id)]) == 0
        assert "no existe en el disco" in capsys.readouterr().out
    finally:
        shutil.move(moved, folder)
