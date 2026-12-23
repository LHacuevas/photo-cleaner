"""
Archive catalog: read-only scan of disks, resume, missing/unreadable files, and the
content comparison between two disks.
"""

import hashlib
import os
import subprocess
from pathlib import Path

import piexif
import pytest
from PIL import Image

import catalog as catalog_cli
from conftest import full_exif, make_checkerboard, make_scene
from database import Asset, Copy, FolderReview, VideoReduction, Volume, init_db
from utils import catalog
from utils.catalog import CatalogError, VolumeInfo
from utils.image_processing import ImageProcessor


@pytest.fixture(autouse=True)
def empty_catalog(db):
    init_db()
    db.query(VideoReduction).delete()
    db.query(FolderReview).delete()
    db.query(Copy).delete()
    db.query(Asset).delete()
    db.query(Volume).delete()
    db.commit()


@pytest.fixture
def disks(tmp_path, monkeypatch):
    """Fake disks A and B (and C, see `three_disks`): folders whose volume root is themselves, with their own serial"""
    roots = {}
    for name in ('A', 'B', 'C'):
        root = tmp_path / f"disk{name}"
        root.mkdir()
        roots[f"SERIAL-{name}"] = root

    def fake_volume_info(path, size=True):
        path = Path(path).resolve()
        for serial, root in roots.items():
            if path == root or root in path.parents:
                return VolumeInfo(root, serial, f"label-{serial}", 10**12)
        raise AssertionError(f"{path} is not on a fake disk")

    monkeypatch.setattr(catalog, 'volume_info', fake_volume_info)
    # Connected: disks A and B (the real drives of the PC are left out)
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [roots['SERIAL-A'], roots['SERIAL-B']])
    monkeypatch.setitem(catalog._connected, 'at', None)
    return roots['SERIAL-A'], roots['SERIAL-B']


@pytest.fixture
def three_disks(disks):
    disk_a, disk_b = disks
    return disk_a, disk_b, disk_a.parent / "diskC"


def exif_with_offset() -> bytes:
    exif = piexif.load(full_exif())
    exif["Exif"][piexif.ExifIFD.OffsetTimeOriginal] = b"+02:00"
    return piexif.dump(exif)


def fill_disk(root: Path, layout: str = "flat"):
    """Same content laid out in different folders depending on `layout`"""
    photos = root / ("2024/2024-05" if layout == "flat" else "Fotos/Viaje Roma")
    photos.mkdir(parents=True)
    make_scene(0).save(photos / "IMG_1.jpg", exif=exif_with_offset(), quality=92)
    make_checkerboard().save(photos / "IMG_2.jpg", quality=92)
    (photos / "VID_1.mp4").write_bytes(b"fake video" * 100)
    (photos / "notas.txt").write_text("hola")
    # System clutter that must be ignored
    (photos / "Thumbs.db").write_bytes(b"x")
    (root / "$RECYCLE.BIN").mkdir()
    (root / "$RECYCLE.BIN" / "borrada.jpg").write_bytes(b"x")
    return photos


def snapshot(root: Path) -> dict:
    result = {}
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            path = Path(dirpath) / name
            stat = path.stat()
            result[str(path)] = (stat.st_size, stat.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return result


def copies_of(db, volume_name):
    volume = db.query(Volume).filter_by(name=volume_name).one()
    return {c.rel_path: c for c in db.query(Copy).filter_by(volume_id=volume.id)}


def test_scan_catalogs_files_with_metadata_and_writes_nothing(db, disks):
    disk_a, _ = disks
    fill_disk(disk_a)
    before = snapshot(disk_a)

    result = catalog.scan(db, disk_a, name="Disco A")

    assert snapshot(disk_a) == before  # read-only
    assert result.files == 4 and result.new == 4 and result.errors == 0
    copies = copies_of(db, "Disco A")
    assert set(copies) == {"2024/2024-05/IMG_1.jpg", "2024/2024-05/IMG_2.jpg",
                           "2024/2024-05/VID_1.mp4", "2024/2024-05/notas.txt"}

    photo = copies["2024/2024-05/IMG_1.jpg"]
    assert photo.status == "ok" and photo.sha256 == hashlib.sha256((disk_a / photo.rel_path).read_bytes()).hexdigest()
    asset = photo.asset
    assert asset.kind == "photo" and asset.sha256 == photo.sha256
    assert asset.date_taken.isoformat() == "2024-05-01T10:00:00" and asset.date_offset == "+02:00"
    assert asset.gps_latitude == pytest.approx(41 + 23 / 60) and asset.camera_make == "TestCam"
    assert asset.phash and (asset.width, asset.height) == (600, 400)
    assert copies["2024/2024-05/VID_1.mp4"].asset.kind == "video"
    assert copies["2024/2024-05/notas.txt"].asset.kind == "other"


def test_scan_saves_an_upright_thumbnail_in_the_central_cache(db, disks):
    disk_a, _ = disks
    exif = piexif.load(full_exif())
    exif["0th"][piexif.ImageIFD.Orientation] = 6  # stored landscape, shown portrait
    make_scene(0).save(disk_a / "rotada.jpg", exif=piexif.dump(exif), quality=92)
    before = snapshot(disk_a)

    catalog.scan(db, disk_a, name="Disco A")

    assert snapshot(disk_a) == before  # the thumbnail goes to the PC cache, not to the disk
    asset = copies_of(db, "Disco A")["rotada.jpg"].asset
    thumb = catalog.thumb_path(asset.sha256)
    with Image.open(thumb) as img:
        assert img.size == (200, 300)  # upright, long side 300
    assert asset.phash and (asset.width, asset.height) == (400, 600)


requires_ffmpeg = pytest.mark.skipif(not ImageProcessor.check_ffmpeg(), reason="FFmpeg not available")


def make_video(path: Path, size: str = "640x360", seconds: int = 2):
    subprocess.run([ImageProcessor.get_ffmpeg_path(), '-nostdin', '-loglevel', 'error', '-f', 'lavfi',
                    '-i', f'testsrc=size={size}:rate=10:duration={seconds}', '-pix_fmt', 'yuv420p',
                    '-y', str(path)], check=True, capture_output=True)


@requires_ffmpeg
@pytest.mark.parametrize("seconds", [2, 0.5])  # shorter than the 1 s seek: falls back to the first frame
def test_scan_saves_a_video_thumbnail_in_the_central_cache(db, disks, seconds):
    disk_a, _ = disks
    make_video(disk_a / "clip.mp4", seconds=seconds)
    before = snapshot(disk_a)

    catalog.scan(db, disk_a, name="Disco A")

    assert snapshot(disk_a) == before
    copy = copies_of(db, "Disco A")["clip.mp4"]
    assert copy.error is None  # a video is never flagged as a damaged photo
    with Image.open(catalog.thumb_path(copy.sha256)) as img:
        assert img.size == (300, 168)  # long side 300, even height


def test_a_video_ffmpeg_cannot_read_has_no_thumbnail_and_is_not_flagged(db, disks):
    disk_a, _ = disks
    fill_disk(disk_a)  # its VID_1.mp4 is not a real video

    result = catalog.scan(db, disk_a, name="Disco A")

    video = copies_of(db, "Disco A")["2024/2024-05/VID_1.mp4"]
    assert video.status == "ok" and video.error is None and result.problems == []
    assert not catalog.thumb_path(video.sha256).exists()


@requires_ffmpeg
def test_thumbnail_of_a_video_catalogued_before_is_made_on_request(client, db, disks, monkeypatch):
    disk_a, _ = disks
    make_video(disk_a / "clip.mp4")
    with monkeypatch.context() as m:
        m.setattr(catalog, 'video_thumbnail', lambda path, sha: False)  # as before videos had one
        catalog.scan(db, disk_a, name="Disco A")
    sha = copies_of(db, "Disco A")["clip.mp4"].sha256
    catalog.thumb_path(sha).unlink(missing_ok=True)  # the same clip may have been catalogued by another test

    # Its disk unplugged: nothing to make it from
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [])
    monkeypatch.setitem(catalog._connected, 'at', None)
    assert client.get(f"/api/catalog/thumb/{sha}").status_code == 404

    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_a])
    monkeypatch.setitem(catalog._connected, 'at', None)
    response = client.get(f"/api/catalog/thumb/{sha}")
    assert response.status_code == 200 and response.headers["content-type"] == "image/jpeg"
    assert catalog.thumb_path(sha).exists()


def test_rescan_rebuilds_missing_thumbnails(db, disks, monkeypatch):
    disk_a, _ = disks
    fill_disk(disk_a)
    catalog.scan(db, disk_a, name="Disco A")
    photo = copies_of(db, "Disco A")["2024/2024-05/IMG_1.jpg"]
    thumb = catalog.thumb_path(photo.sha256)
    thumb.unlink()

    hashed = []
    real_sha = catalog.sha256_file
    monkeypatch.setattr(catalog, 'sha256_file', lambda p: hashed.append(p.name) or real_sha(p))
    result = catalog.scan(db, disk_a)

    assert hashed == ["IMG_1.jpg"] and thumb.exists()
    assert (result.unchanged, result.new, result.changed) == (3, 0, 0)


def test_app_derived_folders_are_skipped_only_beside_working_folders(db, disks):
    disk_a, _ = disks
    worked = disk_a / "Movil"
    for sub in ("thumbs", "web", "preferite", "cancellate/thumbs", "cancellate/web"):
        (worked / sub).mkdir(parents=True)
    make_scene(0).save(worked / "a.jpg", quality=92)
    (worked / "preferite" / "a.jpg").write_bytes((worked / "a.jpg").read_bytes())
    make_scene(3).save(worked / "cancellate" / "b.jpg", quality=92)
    for sub in ("thumbs", "web", "cancellate/thumbs", "cancellate/web"):
        make_scene(1).save(worked / sub / "derived.jpg", quality=50)
    (disk_a / "Viejo" / "web").mkdir(parents=True)  # a user's own folder that happens to be called "web"
    make_checkerboard().save(disk_a / "Viejo" / "web" / "c.jpg", quality=92)

    catalog.scan(db, disk_a, name="Disco A")

    assert set(copies_of(db, "Disco A")) == {
        "Movil/a.jpg", "Movil/preferite/a.jpg", "Movil/cancellate/b.jpg", "Viejo/web/c.jpg"}


def test_new_disk_needs_a_unique_name(db, disks):
    disk_a, disk_b = disks
    with pytest.raises(CatalogError, match="no está registrado"):
        catalog.scan(db, disk_a)
    catalog.scan(db, disk_a, name="Disco A")
    with pytest.raises(CatalogError, match="Ya hay otro disco"):
        catalog.scan(db, disk_b, name="Disco A")
    # Once registered, the disk is recognised by its serial without a name
    assert catalog.scan(db, disk_a).volume == "Disco A"


def test_rescan_reads_only_new_or_changed_files_and_marks_missing(db, disks, monkeypatch):
    disk_a, _ = disks
    photos = fill_disk(disk_a)
    catalog.scan(db, disk_a, name="Disco A")
    old_sha = copies_of(db, "Disco A")["2024/2024-05/IMG_2.jpg"].sha256

    hashed = []
    real_sha = catalog.sha256_file
    monkeypatch.setattr(catalog, 'sha256_file', lambda p: hashed.append(p.name) or real_sha(p))

    (photos / "notas.txt").unlink()
    make_scene(5).save(photos / "IMG_3.jpg", quality=90)
    make_scene(9).save(photos / "IMG_2.jpg", quality=90)  # same path, new content
    os.utime(photos / "IMG_2.jpg", ns=(1, 1))

    result = catalog.scan(db, disk_a)

    assert sorted(hashed) == ["IMG_2.jpg", "IMG_3.jpg"]
    assert (result.unchanged, result.new, result.changed, result.missing) == (2, 1, 1, 1)
    copies = copies_of(db, "Disco A")
    assert copies["2024/2024-05/notas.txt"].status == "falta"  # never forgotten
    assert copies["2024/2024-05/IMG_2.jpg"].sha256 != old_sha
    assert db.query(Asset).filter_by(sha256=old_sha).count() == 1  # the old content stays catalogued


def test_folders_moved_into_another_folder_are_recognised_without_reading_them(db, disks, monkeypatch):
    disk_a, _ = disks
    fill_disk(disk_a)  # 2024/2024-05/...
    catalog.scan(db, disk_a, name="Disco A")
    before = copies_of(db, "Disco A")
    ids = {rel: c.id for rel, c in before.items()}

    (disk_a / "Fotos").mkdir()
    os.replace(disk_a / "2024", disk_a / "Fotos" / "2024")  # a move keeps the modification times
    make_scene(7).save(disk_a / "Fotos" / "nueva.jpg", quality=90)

    hashed = []
    real_sha = catalog.sha256_file
    monkeypatch.setattr(catalog, 'sha256_file', lambda p: hashed.append(p.name) or real_sha(p))
    result = catalog.scan(db, disk_a / "Fotos")

    assert hashed == ["nueva.jpg"]
    assert (result.moved, result.unchanged, result.new, result.missing) == (4, 4, 1, 0)
    after = copies_of(db, "Disco A")
    assert set(after) == {f"Fotos/{rel}" for rel in before} | {"Fotos/nueva.jpg"}  # no stale rows left behind
    assert all(after[f"Fotos/{rel}"].id == copy_id for rel, copy_id in ids.items())  # same rows, same hashes
    assert all(c.status == "ok" for c in after.values())


def test_a_copy_is_not_mistaken_for_a_move(db, disks, monkeypatch):
    disk_a, _ = disks
    photos = fill_disk(disk_a)
    catalog.scan(db, disk_a, name="Disco A")
    copy_dir = disk_a / "Copia"
    copy_dir.mkdir()
    (copy_dir / "IMG_1.jpg").write_bytes((photos / "IMG_1.jpg").read_bytes())
    stat = (photos / "IMG_1.jpg").stat()
    os.utime(copy_dir / "IMG_1.jpg", ns=(stat.st_atime_ns, stat.st_mtime_ns))  # same name, size and date

    hashed = []
    real_sha = catalog.sha256_file
    monkeypatch.setattr(catalog, 'sha256_file', lambda p: hashed.append(p.name) or real_sha(p))
    result = catalog.scan(db, copy_dir)

    assert hashed == ["IMG_1.jpg"] and result.moved == 0  # the original is still there: it is read
    copies = copies_of(db, "Disco A")
    assert copies["Copia/IMG_1.jpg"].asset_id == copies["2024/2024-05/IMG_1.jpg"].asset_id
    assert copies["2024/2024-05/IMG_1.jpg"].status == "ok"


def test_scanning_a_subfolder_only_marks_missing_inside_it(db, disks):
    disk_a, _ = disks
    photos = fill_disk(disk_a)
    other = disk_a / "Otros"
    other.mkdir()
    (other / "doc.txt").write_text("x")
    catalog.scan(db, disk_a, name="Disco A")

    (other / "doc.txt").unlink()
    result = catalog.scan(db, photos)

    assert result.missing == 0
    assert copies_of(db, "Disco A")["Otros/doc.txt"].status == "ok"


def test_unreadable_file_is_flagged_and_keeps_what_was_known(db, disks, monkeypatch):
    disk_a, _ = disks
    photos = fill_disk(disk_a)
    catalog.scan(db, disk_a, name="Disco A")
    known_sha = copies_of(db, "Disco A")["2024/2024-05/IMG_1.jpg"].sha256

    real_sha = catalog.sha256_file

    def failing_sha(path):
        if path.name == "IMG_1.jpg":
            raise OSError(23, "Error de datos (comprobación de redundancia cíclica)")
        return real_sha(path)

    monkeypatch.setattr(catalog, 'sha256_file', failing_sha)
    os.utime(photos / "IMG_1.jpg", ns=(5, 5))  # changed mtime: it has to be read again
    result = catalog.scan(db, disk_a)

    assert result.errors == 1
    copy = copies_of(db, "Disco A")["2024/2024-05/IMG_1.jpg"]
    assert copy.status == "error" and "redundancia" in copy.error
    assert copy.sha256 == known_sha and copy.asset_id is not None


def test_damaged_image_is_catalogued_and_flagged(db, disks):
    disk_a, _ = disks
    (disk_a / "rota.jpg").write_bytes(b"\xff\xd8\xff\xe0 not really a jpeg")

    result = catalog.scan(db, disk_a, name="Disco A")

    assert result.damaged_images == 1 and result.damage_kinds == {catalog.TRUNCATED: 1}
    copy = copies_of(db, "Disco A")["rota.jpg"]
    assert copy.status == "ok" and copy.error.startswith(catalog.UNREADABLE_IMAGE) and copy.sha256
    assert "cortada" in copy.error
    assert result.problems == [("rota.jpg", copy.size, copy.error)]


def test_empty_and_zero_filled_files_are_told_apart_from_damaged_photos(db, disks, caplog):
    disk_a, _ = disks
    (disk_a / "IMG-20170830-WA0005.jpg").write_bytes(b"")
    (disk_a / "VID_1.mp4").write_bytes(b"")
    (disk_a / "ceros.jpg").write_bytes(bytes(5000))
    (disk_a / "texto.jpg").write_text("esto no es una foto")

    result = catalog.scan(db, disk_a, name="Disco A")

    assert result.empty == 2
    assert result.damaged_images == 2
    assert result.damage_kinds == {catalog.ZEROS: 1, catalog.UNKNOWN_FORMAT: 1}
    copies = copies_of(db, "Disco A")
    assert copies["IMG-20170830-WA0005.jpg"].error == catalog.EMPTY_FILE
    assert copies["VID_1.mp4"].error == catalog.EMPTY_FILE
    assert "ceros" in copies["ceros.jpg"].error
    assert len(result.problems) == 4
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]  # counted, not logged


def test_flagged_files_are_read_again_on_rescan(db, disks, monkeypatch):
    disk_a, _ = disks
    fill_disk(disk_a)
    (disk_a / "vacio.jpg").write_bytes(b"")
    catalog.scan(db, disk_a, name="Disco A")

    read = []
    real_analyze = catalog.analyze_file
    monkeypatch.setattr(catalog, 'analyze_file', lambda entry: read.append(entry.rel_path) or real_analyze(entry))
    result = catalog.scan(db, disk_a)

    assert read == ["vacio.jpg"] and result.empty == 1


def test_compare_points_to_the_good_copy_of_empty_or_damaged_files(db, disks):
    disk_a, disk_b = disks
    photos_a = fill_disk(disk_a)
    good = (photos_a / "IMG_1.jpg").read_bytes()
    (photos_a / "IMG_1.jpg").write_bytes(b"")                    # empty here, good at the same path on B
    (photos_a / "IMG-WA0005.jpg").write_bytes(b"")               # empty, good under another folder on B
    (photos_a / "IMG-WA0009.jpg").write_bytes(b"")               # empty on both
    (photos_a / "IMG_2.jpg").write_bytes(bytes(3000))            # zero-filled, nowhere good
    photos_b = disk_b / "2024/2024-05"
    photos_b.mkdir(parents=True)
    (photos_b / "IMG_1.jpg").write_bytes(good)
    (disk_b / "WhatsApp").mkdir()
    make_scene(3).save(disk_b / "WhatsApp" / "IMG-WA0005.jpg")
    (disk_b / "IMG-WA0009.jpg").write_bytes(b"")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    result = catalog.compare(db, "Disco A", "Disco B")

    assert (result.empty, result.damaged_images) == (4, 1)
    notes = {(r.situation, r.volume, r.rel_path): r.note for r in result.rows}
    assert "está bien, en la misma ruta" in notes[("vacío", "Disco A", "2024/2024-05/IMG_1.jpg")]
    assert "WhatsApp/IMG-WA0005.jpg" in notes[("vacío", "Disco A", "2024/2024-05/IMG-WA0005.jpg")]
    assert "no hay una copia buena" in notes[("vacío", "Disco A", "2024/2024-05/IMG-WA0009.jpg")]
    assert "no hay una copia buena" in notes[("vacío", "Disco B", "IMG-WA0009.jpg")]
    assert "ceros" in notes[("imagen_dañada", "Disco A", "2024/2024-05/IMG_2.jpg")]
    # The empty files do not make the empty content look like it is on both disks
    assert ("solo_en_B", "2024/2024-05/IMG_1.jpg") in {(r.situation, r.rel_path) for r in result.rows}
    assert result.common == 0  # the empty IMG-WA0009.jpg on both disks is not a shared content


def test_progress_line_shows_time_spent_and_problems(monkeypatch, capsys):
    clock = iter([0.0, 30.0, 40.0, 40.1, 100.0])
    monkeypatch.setattr(catalog_cli.time, 'monotonic', lambda: next(clock))
    line = catalog_cli.ProgressLine()
    result = catalog.ScanResult(volume="A", root="A:/", empty=3, damaged_images=1)

    line(0, 10, 0, 10_000_000, result)        # listing took 30 s
    line(1, 10, 1_000_000, 10_000_000, result)
    line(2, 10, 2_000_000, 10_000_000, result)  # too soon: not redrawn
    line(10, 10, 10_000_000, 10_000_000, result)

    out = capsys.readouterr().out
    assert "Listado en 30 s: 10 archivos por leer" in out
    assert "1/10 archivos · 1.0 MB de 10.0 MB · llevas 10 s · 100.0 KB/s · quedan ~1 min 30 s" in out
    assert "¡3 vacíos, 1 dañadas!" in out
    assert "2/10" not in out
    assert "10/10 archivos · 10.0 MB de 10.0 MB · llevas 1 min 10 s" in out


def test_same_content_in_different_folders_is_identical(db, disks):
    disk_a, disk_b = disks
    fill_disk(disk_a, "flat")
    photos_b = fill_disk(disk_b, "nested")
    for path in photos_b.iterdir():  # copy the exact bytes of A
        path.write_bytes((disk_a / "2024/2024-05" / path.name).read_bytes())
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    result = catalog.compare(db, "Disco A", "Disco B")

    assert result.identical and result.common == 4 and result.rows == []
    assert db.query(Asset).count() == 4  # one asset per content, two copies each


def test_compare_reports_differences(db, disks):
    disk_a, disk_b = disks
    photos_a = fill_disk(disk_a)
    photos_b = disk_b / "2024/2024-05"
    photos_b.mkdir(parents=True)
    (photos_b / "IMG_2.jpg").write_bytes((photos_a / "IMG_2.jpg").read_bytes())
    (photos_b / "IMG_2 (copia).jpg").write_bytes((photos_a / "IMG_2.jpg").read_bytes())
    # Same photo recompressed: different bytes, same picture and EXIF date
    make_scene(0).save(photos_b / "IMG_1.jpg", exif=exif_with_offset(), quality=70)
    (photos_b / "notas.txt").write_text("otro texto")
    (photos_b / "solo_b.mp4").write_bytes(b"only on B")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    result = catalog.compare(db, "Disco A", "Disco B")

    assert not result.identical
    assert result.common == 1 and result.duplicates_b == 1
    rows = {(r.situation, r.rel_path): r for r in result.rows}
    assert set(rows) == {
        ("solo_en_A", "2024/2024-05/IMG_1.jpg"), ("solo_en_A", "2024/2024-05/VID_1.mp4"),
        ("solo_en_A", "2024/2024-05/notas.txt"),
        ("solo_en_B", "2024/2024-05/IMG_1.jpg"), ("solo_en_B", "2024/2024-05/notas.txt"),
        ("solo_en_B", "2024/2024-05/solo_b.mp4"),
    }
    assert (result.only_a, result.only_b) == (3, 3)
    assert "misma ruta pero contenido distinto" in rows[("solo_en_A", "2024/2024-05/notas.txt")].note
    assert "misma foto" in rows[("solo_en_A", "2024/2024-05/IMG_1.jpg")].note


def test_compare_folders_of_each_disk(db, disks):
    disk_a, disk_b = disks
    fill_disk(disk_a, "flat")
    target = disk_b / "Backup" / "2024" / "2024-05"
    target.mkdir(parents=True)
    for path in (disk_a / "2024/2024-05").iterdir():
        if path.name != "Thumbs.db":
            (target / path.name).write_bytes(path.read_bytes())
    (disk_b / "Otra cosa.txt").write_text("fuera de la carpeta comparada")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    assert not catalog.compare(db, "Disco A", "Disco B").identical
    assert catalog.compare(db, "Disco A", "Disco B", prefix_b="Backup").identical


def test_status_counts_contents_on_a_single_disk(db, disks):
    disk_a, disk_b = disks
    photos_a = fill_disk(disk_a)
    (disk_b / "IMG_1.jpg").write_bytes((photos_a / "IMG_1.jpg").read_bytes())
    catalog.scan(db, disk_a, name="Disco A", role="backup")
    catalog.scan(db, disk_b, name="Disco B")

    report = catalog.status(db)

    assert [(v.name, v.role, v.files) for v in report.volumes] == [("Disco A", "backup", 4), ("Disco B", "archivo", 1)]
    assert report.assets_by_kind == {"photo": 2, "video": 1, "other": 1}
    assert report.single_volume == {"photo": 1, "video": 1, "other": 1}
    assert catalog.single_copy_files(db, "photo") == [("Disco A", "2024/2024-05/IMG_2.jpg")]


def test_cli_scan_compare_and_status(db, disks, tmp_path, monkeypatch, capsys):
    disk_a, disk_b = disks
    fill_disk(disk_a)
    (disk_b / "x.txt").write_text("x")
    monkeypatch.setattr(catalog_cli, 'REPORTS_DIR', tmp_path / "informes")
    monkeypatch.setattr(catalog_cli, 'usb_link', lambda root: None)

    assert catalog_cli.main(["escanear", str(disk_a), "--nombre", "Disco A"]) == 0
    assert catalog_cli.main(["escanear", str(disk_b)]) == 2  # unknown disk without a name
    assert catalog_cli.main(["escanear", str(disk_b), "--nombre", "Disco B"]) == 0
    assert catalog_cli.main(["comparar", "Disco A", "Disco B"]) == 1
    assert catalog_cli.main(["estado", "--una-copia"]) == 0

    (report,) = (tmp_path / "informes").glob("comparacion_*.csv")
    text = report.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].startswith("situación;disco;ruta")
    assert "solo en Disco A;Disco A;2024/2024-05/IMG_1.jpg;fotos" in text
    (single,) = (tmp_path / "informes").glob("una_sola_copia_*.csv")
    assert "Disco A;2024/2024-05/IMG_1.jpg" in single.read_text(encoding="utf-8-sig")
    assert "no está registrado" in capsys.readouterr().err


@pytest.fixture
def fake_powershell(monkeypatch):
    calls = []

    def install(stdout):
        def run(cmd, **kwargs):
            calls.append(cmd)
            return catalog.subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")
        monkeypatch.setattr(catalog.sys, 'platform', 'win32')
        monkeypatch.setattr(catalog.subprocess, 'run', run)
        return calls
    return install


@pytest.mark.parametrize("stdout, expected", [
    ("HS\n", "usb2"), ("SS\n", "usb3"), ("nousb\n", None), ("unknown\n", None), ("", None),
])
def test_usb_link_reads_the_root_hub_port_of_the_disk(fake_powershell, stdout, expected):
    calls = fake_powershell(stdout)

    assert catalog.usb_link(Path("d:/")) == expected
    assert "-DriveLetter 'D'" in calls[0][-1]


def test_usb_link_gives_up_quietly_when_powershell_fails(monkeypatch):
    def broken(*args, **kwargs):
        raise catalog.subprocess.TimeoutExpired("powershell", 30)
    monkeypatch.setattr(catalog.sys, 'platform', 'win32')
    monkeypatch.setattr(catalog.subprocess, 'run', broken)

    assert catalog.usb_link(Path("D:/")) is None


def test_cli_scan_warns_on_usb2_and_keeps_the_pc_awake(db, disks, tmp_path, monkeypatch, capsys):
    disk_a, _ = disks
    fill_disk(disk_a)
    monkeypatch.setattr(catalog_cli, 'REPORTS_DIR', tmp_path / "informes")
    monkeypatch.setattr(catalog_cli, 'usb_link', lambda root: 'usb2')
    awake = []

    @catalog_cli.contextmanager
    def fake_keep_awake(screen=False):
        awake.append(('on', screen))
        yield
        awake.append(('off', screen))
    monkeypatch.setattr(catalog_cli, 'keep_awake', fake_keep_awake)

    assert catalog_cli.main(["escanear", str(disk_a), "--nombre", "Disco A", "--pantalla-encendida"]) == 0

    assert "USB 2.0" in capsys.readouterr().out
    assert awake == [('on', True), ('off', True)]


# --- cobertura ---

def _copy_file(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source.read_bytes())


def test_coverage_counts_on_how_many_disks_each_content_is(db, three_disks):
    disk_a, disk_b, disk_c = three_disks
    photos_a = fill_disk(disk_a)  # IMG_1, IMG_2, VID_1.mp4, notas.txt
    for name in ("IMG_1.jpg", "IMG_2.jpg"):
        _copy_file(photos_a / name, disk_b / "Otra carpeta" / name)
    _copy_file(photos_a / "IMG_1.jpg", disk_c / "X" / "IMG_1.jpg")
    (disk_c / "X" / "IMG_2.jpg").write_bytes(bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b" not a photo any more")  # damaged
    (disk_c / "X" / "VID_1.mp4").write_bytes(b"")  # a copy that never finished
    for disk, name in ((disk_a, "Disco A"), (disk_b, "Disco B"), (disk_c, "Disco C")):
        catalog.scan(db, disk, name=name)

    result = catalog.coverage(db)

    assert result.volumes == ["Disco A", "Disco B", "Disco C"]
    assert result.total == 3  # IMG_1, IMG_2, VID_1: notas.txt is not a photo or video
    assert {n: c for n, (c, _) in result.by_count.items()} == {3: 1, 2: 1, 1: 1}
    assert {name: c for name, (c, _) in result.missing.items()} == {"Disco A": 0, "Disco B": 1, "Disco C": 2}
    assert not result.complete

    rows = {row.places["Disco A"]: row for row in result.rows}
    assert set(rows) == {"2024/2024-05/IMG_2.jpg", "2024/2024-05/VID_1.mp4"}
    assert rows["2024/2024-05/IMG_2.jpg"].places == {
        "Disco A": "2024/2024-05/IMG_2.jpg", "Disco B": "Otra carpeta/IMG_2.jpg", "Disco C": ""}
    assert rows["2024/2024-05/VID_1.mp4"].readable_on == 1

    # The damaged photo and the empty video are not contents to copy: they are listed to recover
    assert result.flagged == {"Disco A": 0, "Disco B": 0, "Disco C": 2}
    flagged = {f.rel_path: f for f in result.flagged_files}
    assert flagged["X/IMG_2.jpg"].problem == "dañada"
    assert "2024/2024-05/IMG_2.jpg" in flagged["X/IMG_2.jpg"].note and "y 1 más" in flagged["X/IMG_2.jpg"].note
    assert flagged["X/VID_1.mp4"].problem == "vacío" and "Disco A" in flagged["X/VID_1.mp4"].note

    assert catalog.coverage(db, kinds=None).total == 4  # --todos


def test_coverage_counts_unreadable_and_gone_copies_as_missing(db, disks):
    disk_a, disk_b = disks
    photos_a = fill_disk(disk_a)
    for name in ("IMG_1.jpg", "IMG_2.jpg", "VID_1.mp4"):
        _copy_file(photos_a / name, disk_b / name)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")
    copies = copies_of(db, "Disco B")
    copies["IMG_1.jpg"].status = "error"
    copies["IMG_2.jpg"].status = "falta"
    db.commit()

    result = catalog.coverage(db)

    assert result.missing["Disco B"][0] == 2 and result.missing["Disco A"][0] == 0
    assert (result.unreadable["Disco B"], result.gone["Disco B"]) == (1, 1)
    places = sorted(row.places["Disco B"] for row in result.rows)
    assert places == ["falta: IMG_2.jpg", "ilegible: IMG_1.jpg"]


def test_coverage_recognises_a_recompressed_version_on_another_disk(db, disks):
    disk_a, disk_b = disks
    fill_disk(disk_a)
    make_scene(0).save(disk_b / "IMG_1.jpg", exif=exif_with_offset(), quality=70)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    result = catalog.coverage(db)

    row = next(r for r in result.rows if r.places["Disco A"] == "2024/2024-05/IMG_1.jpg")
    assert "en Disco B hay una versión de la misma foto: IMG_1.jpg" in row.note


def test_coverage_leaves_out_the_pc_and_checks_the_disk_names(db, three_disks):
    disk_a, disk_b, disk_c = three_disks
    fill_disk(disk_a)
    _copy_file(disk_a / "2024/2024-05/IMG_1.jpg", disk_c / "IMG_1.jpg")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="PC", role="trabajo")
    catalog.scan(db, disk_c, name="Disco C")

    assert catalog.coverage(db).volumes == ["Disco A", "Disco C"]
    assert catalog.coverage(db).unfinished == []
    db.query(Volume).filter_by(name="Disco C").one().last_scanned = None  # scan interrupted
    db.commit()
    assert catalog.coverage(db).unfinished == ["Disco C"]
    assert catalog.coverage(db, ["Disco A", "PC"]).volumes == ["Disco A", "PC"]  # unless asked for
    with pytest.raises(CatalogError, match="repetidos"):
        catalog.coverage(db, ["Disco A", "Disco A"])
    with pytest.raises(CatalogError, match="ningún disco llamado"):
        catalog.coverage(db, ["Disco A", "Disco Z"])


def test_cli_coverage_writes_one_column_per_disk(db, three_disks, tmp_path, monkeypatch, capsys):
    disk_a, disk_b, disk_c = three_disks
    photos_a = fill_disk(disk_a)
    for disk in (disk_b, disk_c):
        _copy_file(photos_a / "IMG_1.jpg", disk / "IMG_1.jpg")
    (disk_c / "IMG_2.jpg").write_bytes(bytes([0xFF, 0xD8]) + b" broken")
    monkeypatch.setattr(catalog_cli, 'REPORTS_DIR', tmp_path / "informes")
    for disk, name in ((disk_a, "Disco A"), (disk_b, "Disco B"), (disk_c, "Disco C")):
        assert catalog_cli.main(["escanear", str(disk), "--nombre", name]) in (0, 1)
    capsys.readouterr()

    assert catalog_cli.main(["cobertura"]) == 1

    out = capsys.readouterr().out
    assert "en los 3 discos" in out and "una sola copia" in out
    (report,) = (tmp_path / "informes").glob("cobertura_*.csv")
    lines = report.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == "situación;tipo;fecha de la foto;tamaño (bytes);Disco A;Disco B;Disco C;nota"
    assert any(line.startswith("en 1 de 3 discos;fotos;") and ";2024/2024-05/IMG_2.jpg;;;" in line
               for line in lines)
    assert any(line.startswith("dañada: recuperar;") and ';;IMG_2.jpg;"en Disco A' in line for line in lines)

    # Two disks with the same photos and videos: complete
    assert catalog_cli.main(["cobertura", "Disco A", "Disco A"]) == 2
    _copy_file(photos_a / "IMG_2.jpg", disk_b / "IMG_2.jpg")
    _copy_file(photos_a / "VID_1.mp4", disk_b / "VID_1.mp4")
    catalog_cli.main(["escanear", str(disk_b)])
    capsys.readouterr()
    assert catalog_cli.main(["cobertura", "Disco A", "Disco B"]) == 0
    assert "Todo está en los dos discos" in capsys.readouterr().out


# --- Folders: space, copies and review ---

def fill_trip(root: Path) -> Path:
    """Fotos/Roma (two photos, a video and a note) and Fotos/Roma/dia2 (one photo)"""
    trip = root / "Fotos" / "Roma"
    (trip / "dia2").mkdir(parents=True)
    make_scene(0).save(trip / "IMG_1.jpg", quality=92)
    make_checkerboard().save(trip / "IMG_2.jpg", quality=92)
    (trip / "VID_1.mp4").write_bytes(b"fake video" * 100)
    (trip / "notas.txt").write_text("hola")
    make_scene(40).save(trip / "dia2" / "IMG_3.jpg", quality=92)
    return trip


def folders_by_path(db, volume="Disco A"):
    return {node.path: node for node in catalog.folder_tree(db, volume).folders}


def size_of(*paths: Path) -> int:
    return sum(p.stat().st_size for p in paths)


def test_folder_tree_adds_up_space_photos_and_copies(db, disks):
    disk_a, disk_b = disks
    trip = fill_trip(disk_a)
    _copy_file(trip / "IMG_1.jpg", disk_b / "Otra" / "IMG_1.jpg")
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    tree = catalog.folder_tree(db, "Disco A")
    assert [n.path for n in tree.folders] == ["", "Fotos", "Fotos/Roma", "Fotos/Roma/dia2"]
    assert tree.backups == ["Disco A", "Disco B"]
    folders = {n.path: n for n in tree.folders}

    roma, dia2, root = folders["Fotos/Roma"], folders["Fotos/Roma/dia2"], folders[""]
    assert root.name == "Disco A" and roma.parent == "Fotos" and roma.children == ["Fotos/Roma/dia2"]
    assert (roma.own_files, roma.files, roma.photos, roma.videos) == (4, 5, 3, 1)
    assert roma.own_bytes == size_of(*(p for p in trip.iterdir() if p.is_file()))
    assert roma.photo_bytes == size_of(trip / "IMG_1.jpg", trip / "IMG_2.jpg", trip / "dia2" / "IMG_3.jpg")
    assert dia2.photos == 1 and root.bytes == roma.bytes and root.own_files == 0
    # copies[n] = photos and videos readable on n backup disks: IMG_1 is on both
    assert roma.copies == [0, 3, 1] and dia2.copies == [0, 1, 0] and root.copies == roma.copies

    assert folders_by_path(db, "Disco B")["Otra"].copies == [0, 0, 1]


def test_folder_tree_flags_problem_and_gone_files(db, disks):
    disk_a, _ = disks
    trip = fill_trip(disk_a)
    (trip / "rota.jpg").write_bytes(bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b" not a photo")
    (trip / "vacia.jpg").write_bytes(b"")
    catalog.scan(db, disk_a, name="Disco A")
    (trip / "IMG_2.jpg").unlink()
    catalog.scan(db, disk_a)

    roma = folders_by_path(db)["Fotos/Roma"]
    assert (roma.problems, roma.gone) == (2, 1)
    assert roma.photos == 2  # IMG_1 and IMG_3: the damaged and empty ones are not counted as photos


def test_a_folder_is_reviewed_only_when_all_its_subfolders_are(db, disks):
    disk_a, _ = disks
    fill_trip(disk_a)
    catalog.scan(db, disk_a, name="Disco A")

    folders = folders_by_path(db)
    assert folders["Fotos/Roma"].review == "pending" and folders["Fotos"].review == "none"
    assert not any(n.reviewed for n in folders.values())
    assert folders[""].folders_to_review == 2 and folders[""].folders_reviewed == 0

    assert catalog.set_folder_review(db, "Disco A", "Fotos/Roma", True) == 1
    folders = folders_by_path(db)
    assert folders["Fotos/Roma"].review == "ok" and not folders["Fotos/Roma"].reviewed  # dia2 is still pending
    assert folders[""].folders_reviewed == 1 and folders[""].reviewed_bytes == folders["Fotos/Roma"].own_bytes

    catalog.set_folder_review(db, "Disco A", "Fotos\\Roma\\dia2\\", True)
    folders = folders_by_path(db)
    assert all(n.reviewed for n in folders.values())  # "Fotos" and the root have no files of their own
    assert folders[""].reviewed_bytes == folders[""].bytes

    catalog.set_folder_review(db, "Disco A", "Fotos/Roma/dia2", False)
    folders = folders_by_path(db)
    assert folders["Fotos/Roma/dia2"].review == "pending"
    assert not folders["Fotos/Roma"].reviewed and not folders[""].reviewed


def test_a_review_goes_out_of_date_when_the_folder_changes(db, disks):
    disk_a, _ = disks
    trip = fill_trip(disk_a)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.set_folder_review(db, "Disco A", "", True, recursive=True)
    assert folders_by_path(db)[""].reviewed

    make_scene(80).save(trip / "IMG_4.jpg", quality=92)
    catalog.scan(db, disk_a)

    folders = folders_by_path(db)
    assert folders["Fotos/Roma"].review == "changed" and folders["Fotos/Roma"].reviewed_at is not None
    assert folders["Fotos/Roma/dia2"].reviewed and not folders["Fotos"].reviewed

    # Reviewing it again takes in what it holds now
    assert catalog.set_folder_review(db, "Disco A", "Fotos/Roma", True) == 1
    assert folders_by_path(db)[""].reviewed


def test_recursive_review_marks_and_clears_everything_inside(db, disks):
    disk_a, _ = disks
    fill_trip(disk_a)
    (disk_a / "Otros").mkdir()
    (disk_a / "Otros" / "a.txt").write_text("x")
    catalog.scan(db, disk_a, name="Disco A")

    with pytest.raises(CatalogError, match="no tiene archivos propios"):
        catalog.set_folder_review(db, "Disco A", "Fotos", True)

    assert catalog.set_folder_review(db, "Disco A", "Fotos", True, recursive=True) == 2
    assert catalog.set_folder_review(db, "Disco A", "Fotos", True, recursive=True) == 0  # nothing new
    folders = folders_by_path(db)
    assert folders["Fotos"].reviewed and not folders["Otros"].reviewed and not folders[""].reviewed

    assert catalog.set_folder_review(db, "Disco A", "Fotos/Roma", False, recursive=True) == 2
    assert db.query(FolderReview).count() == 0

    with pytest.raises(CatalogError, match="No hay ningún disco"):
        catalog.set_folder_review(db, "Disco Z", "", True)


def test_catalog_api_lists_folders_and_saves_reviews(client, db, disks):
    disk_a, _ = disks
    fill_trip(disk_a)
    catalog.scan(db, disk_a, name="Disco A")

    volumes = client.get("/api/catalog/volumes").json()
    assert [(v["name"], v["files"]) for v in volumes] == [("Disco A", 5)]

    response = client.get("/api/catalog/folders", params={"volume": "Disco A"})
    assert response.status_code == 200
    data = response.json()
    assert data["backups"] == ["Disco A"]
    assert [f["path"] for f in data["folders"]] == ["", "Fotos", "Fotos/Roma", "Fotos/Roma/dia2"]
    assert data["folders"][2]["review"] == "pending" and data["folders"][2]["copies"] == [0, 4]

    response = client.post("/api/catalog/folders/review",
                           json={"volume": "Disco A", "path": "Fotos", "recursive": True})
    assert response.status_code == 200 and response.json() == {"changed": 2}
    folders = client.get("/api/catalog/folders", params={"volume": "Disco A"}).json()["folders"]
    assert all(f["reviewed"] for f in folders)

    assert client.get("/api/catalog/folders", params={"volume": "Disco Z"}).status_code == 404
    response = client.post("/api/catalog/folders/review", json={"volume": "Disco A", "path": "Fotos"})
    assert response.status_code == 400 and "no tiene archivos propios" in response.json()["detail"]


# --- Comparison folder by folder ---

def two_layouts(disk_a: Path, disk_b: Path):
    """
    A: Fotos/Roma (IMG_1, IMG_2, VID_1, notas) + Fotos/Roma/dia2 (IMG_3) + Fotos/Solo A (IMG_5) + an empty file
    B: Todas/Viaje Roma (IMG_1, IMG_2, VID_1, notas) + Todas/Viaje Roma/dia2 (IMG_3) + a good copy of the empty file
    """
    trip = fill_trip(disk_a)
    only = disk_a / "Fotos" / "Solo A"
    only.mkdir()
    make_scene(120).save(only / "IMG_5.jpg", quality=92)
    (trip / "IMG_6.jpg").write_bytes(b"")
    for source in trip.rglob("*"):
        if source.is_file() and source.name != "IMG_6.jpg":
            _copy_file(source, disk_b / "Todas" / "Viaje Roma" / source.relative_to(trip))
    make_scene(160).save(disk_b / "Todas" / "Viaje Roma" / "IMG_6.jpg", quality=92)
    return trip


def test_folder_comparison_pairs_folders_and_finds_what_is_missing(db, disks):
    disk_a, disk_b = disks
    two_layouts(disk_a, disk_b)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    result = catalog.folder_comparison(db, "Disco A", "Disco B")
    folders = {f.path: f for f in result.folders}
    root, roma = folders[""], folders["Fotos/Roma"]
    # IMG_6 is empty: no size to tell it is the same photo, so the hint does not count it (Repair finds it)
    assert (root.files, root.both, root.only, root.empty, root.recoverable) == (7, 5, 1, 1, 0)
    assert roma.partner == "Todas/Viaje Roma" and roma.partner_files == 5  # dia2 included
    assert folders["Fotos/Roma/dia2"].partner == "Todas/Viaje Roma/dia2"
    assert folders["Fotos"].partner == "Todas/Viaje Roma"  # its own subfolders meet there
    only = folders["Fotos/Solo A"]
    assert (only.only, only.both, only.partner) == (1, 0, None)
    assert (only.own_only, folders["Fotos"].own_only, folders["Fotos"].only) == (1, 0, 1)   # in itself / below

    files = {f.rel_path: f for f in result.files["Fotos/Roma"]}
    assert files["Fotos/Roma/IMG_1.jpg"].other_path == "Todas/Viaje Roma/IMG_1.jpg"
    assert files["Fotos/Roma/IMG_6.jpg"].situation == "empty"
    assert "Todas/Viaje Roma/IMG_6.jpg" in files["Fotos/Roma/IMG_6.jpg"].note

    # The other way round: B has nothing of its own, but a good IMG_6
    back = {f.path: f for f in catalog.folder_comparison(db, "Disco B", "Disco A").folders}
    assert back[""].only == 1 and back["Todas"].partner == "Fotos/Roma"

    with pytest.raises(CatalogError, match="consigo mismo"):
        catalog.folder_comparison(db, "Disco A", "Disco A")


def test_folder_comparison_counts_duplicates_and_versions(db, disks):
    disk_a, disk_b = disks
    (disk_a / "X").mkdir()
    make_scene(0).save(disk_a / "X" / "IMG_1.jpg", exif=exif_with_offset(), quality=92)
    _copy_file(disk_a / "X" / "IMG_1.jpg", disk_a / "X" / "copia.jpg")
    make_scene(0).save(disk_b / "IMG_1.jpg", exif=exif_with_offset(), quality=60)  # same photo, recompressed
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    result = catalog.folder_comparison(db, "Disco A", "Disco B")
    folder = {f.path: f for f in result.folders}["X"]
    assert (folder.only, folder.duplicates, folder.versions) == (2, 1, 2)
    photo = result.files["X"][0]
    assert photo.other_path == "IMG_1.jpg" and "versión de la misma foto (más pequeña:" in photo.note


def test_compare_cli_says_where_the_differences_are(db, disks, tmp_path, capsys):
    disk_a, disk_b = disks
    two_layouts(disk_a, disk_b)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    assert catalog_cli.main(["comparar", "Disco A", "Disco B", "--informe", str(tmp_path / "c.csv")]) == 1
    out = capsys.readouterr().out
    assert "Fotos  ->  Todas" in out
    assert "Lo que solo tiene «Disco A»: 1 archivos" in out
    assert "Fotos/Solo A   <- no está en el otro disco" in out


def test_compare_api_lists_folders_and_their_files(client, db, disks):
    disk_a, disk_b = disks
    two_layouts(disk_a, disk_b)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    data = client.get("/api/catalog/compare", params={"a": "Disco A", "b": "Disco B"}).json()
    assert data["a"] == "Disco A" and data["folders"][0]["only"] == 1

    files = client.get("/api/catalog/compare/files",
                       params={"a": "Disco A", "b": "Disco B", "path": "Fotos/Roma"}).json()
    assert [(f["rel_path"], f["situation"]) for f in files] == [("Fotos/Roma/IMG_6.jpg", "empty")]
    everything = client.get("/api/catalog/compare/files",
                            params={"a": "Disco A", "b": "Disco B", "path": "Fotos/Roma", "everything": True}).json()
    assert len(everything) == 5

    assert client.get("/api/catalog/compare", params={"a": "Disco A", "b": "Disco Z"}).status_code == 400


def test_compare_can_count_only_one_kind_of_file_and_sizes_the_problems(client, db, disks):
    disk_a, disk_b = disks
    photos = fill_disk(disk_a)                  # 2 photos, a video and a text file; nothing on B
    (photos / "vacia.jpg").write_bytes(b"")     # empty: no size
    (photos / "rota.jpg").write_bytes(bytes(3000))  # zero-filled: does not open
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    def root(kind=None):
        params = {"a": "Disco A", "b": "Disco B", **({"kind": kind} if kind else {})}
        return client.get("/api/catalog/compare", params=params).json()["folders"][0]

    everything = root()
    assert (everything["files"], everything["only"], everything["empty"], everything["damaged"]) == (6, 4, 1, 1)
    assert everything["problem_bytes"] == 3000
    photo, video, other = root("photo"), root("video"), root("other")
    assert (photo["files"], photo["only"], photo["empty"] + photo["damaged"]) == (4, 2, 2)
    assert (video["files"], video["only"], video["only_bytes"]) == (1, 1, 1000)
    assert (other["files"], other["only"]) == (1, 1)

    files = client.get("/api/catalog/compare/files", params={
        "a": "Disco A", "b": "Disco B", "path": "", "recursive": True, "kind": "video"}).json()
    assert [f["rel_path"] for f in files] == ["2024/2024-05/VID_1.mp4"]
    assert client.get("/api/catalog/compare", params={"a": "Disco A", "b": "Disco B", "kind": "x"}).status_code == 400


def test_photos_are_seen_from_the_thumbnail_cache_and_from_connected_disks(client, db, disks, monkeypatch):
    disk_a, disk_b = disks
    two_layouts(disk_a, disk_b)
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    volumes = {v["name"]: v for v in client.get("/api/catalog/volumes").json()}
    assert volumes["Disco A"]["connected"] and volumes["Disco A"]["root"] == str(disk_a)

    files = client.get("/api/catalog/compare/files", params={
        "a": "Disco A", "b": "Disco B", "path": "Fotos/Roma", "everything": True}).json()
    photo = next(f for f in files if f["rel_path"].endswith("IMG_1.jpg"))
    assert photo["other_sha256"] == photo["sha256"] and photo["other_path"] == "Todas/Viaje Roma/IMG_1.jpg"

    thumb = client.get(f"/api/catalog/thumb/{photo['sha256']}")
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"
    assert client.get("/api/catalog/thumb/not-a-hash").status_code == 400

    original = client.get("/api/catalog/original", params={"volume": "Disco A", "path": photo["rel_path"]})
    assert original.status_code == 200 and original.content == (disk_a / photo["rel_path"]).read_bytes()
    outside = client.get("/api/catalog/original", params={"volume": "Disco A", "path": "../diskB/IMG_1.jpg"})
    assert outside.status_code == 404

    # Disk A unplugged: the thumbnail is still there, the full photo is not
    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_b])
    monkeypatch.setitem(catalog._connected, 'at', None)
    original = client.get("/api/catalog/original", params={"volume": "Disco A", "path": photo["rel_path"]})
    assert original.status_code == 404 and "no está conectado" in original.json()["detail"]
    assert client.get(f"/api/catalog/thumb/{photo['sha256']}").status_code == 200
    assert not {v["name"]: v for v in client.get("/api/catalog/volumes").json()}["Disco A"]["connected"]


def test_a_recompressed_copy_with_the_same_name_is_a_version_but_a_burst_is_not():
    from datetime import datetime
    from utils.catalog import _classify, _Row

    taken = datetime(2022, 9, 3, 18, 29, 14)
    original = _Row("Fotos/Serbia/IMG_1.jpg", "ok", 3_500_000, None, "a" * 64, "photo", "f0f0f0f0f0f0f0f0", taken)
    burst = _Row("Fotos/Serbia/IMG_1_BURST2.jpg", "ok", 3_400_000, None, "c" * 64, "photo", "f0f0f0f0f0f0f0f1", taken)
    small = _Row("Todas/Serbia/IMG_1.jpg", "ok", 800_000, None, "b" * 64, "photo", "f0f0f0f0f0f0f0f3", taken)

    files = {f.rel_path: f for f in _classify([original, burst], [small], "B")}
    version = files["Fotos/Serbia/IMG_1.jpg"]
    assert version.other_path == "Todas/Serbia/IMG_1.jpg" and version.other_size == 800_000
    assert "más pequeña" in version.note
    assert files["Fotos/Serbia/IMG_1_BURST2.jpg"].other_path == ""   # same second, another name: another photo

    far = _Row("Todas/Serbia/IMG_1.jpg", "ok", 800_000, None, "d" * 64, "photo", "0f0f0f0f0f0f0f0f", taken)
    assert _classify([original], [far], "B")[0].other_path == ""      # same name, another picture


def test_android_marker_files_are_not_problems_nor_differences(db, disks):
    disk_a, disk_b = disks
    trip = fill_trip(disk_a)
    (trip / ".nomedia").write_bytes(b"")
    (trip / "dia2" / ".nomedia").write_bytes(b"")
    for source in trip.rglob("*"):
        if source.is_file() and source.name != ".nomedia":
            _copy_file(source, disk_b / "Roma" / source.relative_to(trip))
    result = catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    assert result.empty == 0 and result.problems == []
    roma = folders_by_path(db)["Fotos/Roma"]
    assert roma.problems == 0 and roma.photos == 3 and roma.copies[0] == 0   # not photos without a copy either
    folders = {f.path: f for f in catalog.folder_comparison(db, "Disco A", "Disco B").folders}
    assert folders[""].empty == 0 and folders[""].only == 0 and folders[""].both == 5
    assert catalog.compare(db, "Disco A", "Disco B").identical
    assert catalog.status(db).volumes[0].flagged == 0


def test_compare_files_can_include_subfolders(client, db, disks):
    disk_a, disk_b = disks
    two_layouts(disk_a, disk_b)
    make_scene(90).save(disk_a / "Fotos" / "Roma" / "dia2" / "IMG_9.jpg", quality=92)   # only on A, in a subfolder
    catalog.scan(db, disk_a, name="Disco A")
    catalog.scan(db, disk_b, name="Disco B")

    params = {"a": "Disco A", "b": "Disco B", "path": "Fotos"}
    assert client.get("/api/catalog/compare/files", params=params).json() == []   # "Fotos" has no files of its own
    files = client.get("/api/catalog/compare/files", params={**params, "recursive": True}).json()
    assert [f["rel_path"] for f in files] == [
        "Fotos/Roma/IMG_6.jpg", "Fotos/Roma/dia2/IMG_9.jpg", "Fotos/Solo A/IMG_5.jpg"]   # a folder, then its subfolders


def test_open_shows_a_folder_or_a_file_in_explorer(client, db, disks, monkeypatch):
    disk_a, disk_b = disks
    fill_trip(disk_a)
    catalog.scan(db, disk_a, name="Disco A")
    launched = []
    monkeypatch.setattr(catalog.subprocess, 'Popen', lambda args: launched.append(args))
    monkeypatch.setattr(catalog.sys, 'platform', 'win32')

    def open_(path, volume="Disco A"):
        return client.post("/api/catalog/open", json={"volume": volume, "path": path})

    assert open_("Fotos/Roma").json()["opened"] == str(disk_a / "Fotos" / "Roma")
    assert launched[-1] == ['explorer', str(disk_a / "Fotos" / "Roma")]
    open_("Fotos/Roma/IMG_1.jpg")
    assert launched[-1] == ['explorer', '/select,', str(disk_a / 'Fotos' / 'Roma' / 'IMG_1.jpg')]
    # A folder this disk does not have yet: its nearest parent that exists
    assert open_("Fotos/Nueva/Sub").json()["opened"] == str(disk_a / "Fotos")
    assert open_("../diskB").status_code == 400

    monkeypatch.setattr(catalog, '_drive_roots', lambda: [disk_b])
    monkeypatch.setitem(catalog._connected, 'at', None)
    response = open_("Fotos/Roma")
    assert response.status_code == 400 and "no está conectado" in response.json()["detail"]
