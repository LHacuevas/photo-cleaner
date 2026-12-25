"""
Background tasks run at the same time and share the database: none may keep it locked while it reads photos.
"""

import sqlite3
import threading
import time

import pytest

from api import photos as photos_api
from conftest import make_scene
from database import Folder, Photo, engine
from test_catalog import disks, empty_catalog  # noqa: F401 (fixtures)
from utils import analysis, catalog
from utils.image_processing import ImageProcessor


@pytest.fixture
def folder(client, db, tmp_path):
    folder = Folder(path=str(tmp_path), name="locks")
    db.add(folder)
    db.commit()
    for i in range(6):
        make_scene(i * 20).save(tmp_path / f"{i}.jpg")
        db.add(Photo(filename=f"{i}.jpg", filepath=str(tmp_path / f"{i}.jpg"), folder_id=folder.id))
    db.commit()
    return folder


class Writer:
    """Reads 0.jpg to 5.jpg, each once the results of the ones before were handled, trying to write meanwhile"""
    is_cancelled = False

    def __init__(self, read):
        self.read, self.locked = read, []
        self.handled = [threading.Event() for _ in range(7)]
        self.handled[0].set()

    def set_progress(self, done, total):
        self.handled[done].set()

    def __call__(self, file):
        path = getattr(file, "path", file)
        assert self.handled[int(path.stem)].wait(60)
        other = sqlite3.connect(engine.url.database, timeout=0.05)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        except sqlite3.OperationalError as e:
            self.locked.append(f"{path.name}: {e}")
        finally:
            other.close()
        return self.read(file)


def test_the_analysis_does_not_lock_the_database_while_it_reads_photos(folder, db, monkeypatch):
    writer = Writer(analysis._analyze_file)
    monkeypatch.setattr(analysis, "ANALYSIS_WORKERS", 6)
    monkeypatch.setattr(analysis, "_analyze_file", writer)
    assert analysis.analyze_folder(folder.id, writer) == {"total": 6, "analyzed": 6, "errors": 0}
    assert writer.locked == []
    db.expire_all()
    assert all(p.phash and p.width == 600 for p in db.query(Photo).filter(Photo.folder_id == folder.id))


@pytest.mark.parametrize("seconds", [5, 0])   # saved at the end, and after every file
def test_the_scan_of_a_disk_does_not_lock_the_database_while_it_reads_files(db, disks, monkeypatch, seconds):  # noqa: F811
    for i in range(6):
        make_scene(i * 20).save(disks[0] / f"{i}.jpg")
    writer = Writer(catalog.analyze_file)
    monkeypatch.setattr(catalog, "COMMIT_SECONDS", seconds)
    monkeypatch.setattr(catalog, "analyze_file", writer)
    result = catalog.scan(db, disks[0], name="Disco A", workers=6,
                          progress=lambda done, *_: writer.set_progress(done, 6))
    assert writer.locked == []
    assert (result.files, result.new, result.new_assets) == (6, 6, 6)


def test_a_failed_generation_stops_at_once(folder, db, monkeypatch):
    # It used to make all the other thumbnails before telling that it had failed
    made, lock = [], threading.Lock()

    def generate(source, target):
        time.sleep(0.05)
        with lock:
            made.append(source.name)
        return True

    class Task:
        is_cancelled = False

        def set_progress(self, done, total):
            raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(photos_api, "GENERATION_WORKERS", 1)
    monkeypatch.setattr(ImageProcessor, "generate_thumbnail", generate)
    with pytest.raises(sqlite3.OperationalError):
        photos_api._generate_variants(db, folder.id, "thumb", task=Task())
    assert len(made) <= 3
