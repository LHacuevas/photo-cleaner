"""
Archive catalog: read-only scan of disks, resume, missing/unreadable files, and the
content comparison between two disks.
"""

import hashlib
import os
from pathlib import Path

import piexif
import pytest
from PIL import Image

import catalog as catalog_cli
from conftest import full_exif, make_checkerboard, make_scene
from database import Asset, Copy, Volume, init_db
from utils import catalog
from utils.catalog import CatalogError, VolumeInfo


@pytest.fixture(autouse=True)
def empty_catalog(db):
    init_db()
    db.query(Copy).delete()
    db.query(Asset).delete()
    db.query(Volume).delete()
    db.commit()


@pytest.fixture
def disks(tmp_path, monkeypatch):
    """Two fake disks, A and B: folders whose volume root is themselves, with their own serial"""
    roots = {}
    for name in ('A', 'B'):
        root = tmp_path / f"disk{name}"
        root.mkdir()
        roots[f"SERIAL-{name}"] = root

    def fake_volume_info(path):
        path = Path(path).resolve()
        for serial, root in roots.items():
            if path == root or root in path.parents:
                return VolumeInfo(root, serial, f"label-{serial}", 10**12)
        raise AssertionError(f"{path} is not on a fake disk")

    monkeypatch.setattr(catalog, 'volume_info', fake_volume_info)
    return roots['SERIAL-A'], roots['SERIAL-B']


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

    assert result.damaged_images == 1
    copy = copies_of(db, "Disco A")["rota.jpg"]
    assert copy.status == "ok" and copy.error == catalog.UNREADABLE_IMAGE and copy.sha256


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
