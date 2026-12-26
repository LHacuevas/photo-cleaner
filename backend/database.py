"""
Database models and initialization
SQLite database for storing photo metadata, hashes, and relationships
"""

from sqlalchemy import (
    create_engine, event, inspect, BigInteger, Column, Integer, String, Float, DateTime, Boolean, ForeignKey,
    Text, UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, sessionmaker, relationship
from datetime import datetime, timezone
import math

from alembic import command
from alembic.config import Config

from config import BACKEND_DIR, DATABASE_URL

Base = declarative_base()


def utcnow() -> datetime:
    """Current UTC time as a naive datetime (the format stored in the DB)"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Photo(Base):
    """Main photo model"""
    __tablename__ = "photos"
    
    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String, nullable=False, index=True)
    filepath = Column(String, nullable=False, unique=True)
    folder_id = Column(Integer, ForeignKey("folders.id"))
    
    # File info
    size = Column(Integer)  # bytes
    width = Column(Integer)
    height = Column(Integer)
    format = Column(String)  # JPEG, PNG, etc.
    
    # Status
    is_favorite = Column(Boolean, default=False, index=True)
    is_deleted = Column(Boolean, default=False, index=True)
    # Deleted only because the backup disks already have it (utils/project_in_backup.py): it is not unwanted,
    # so it must never be offered to be discarded on the disks too
    in_backup = Column(Boolean, nullable=False, default=False, server_default="0")
    
    # Hashes for duplicate detection
    phash = Column(String, index=True)  # Perceptual hash
    dhash = Column(String, index=True)  # Difference hash
    
    # EXIF metadata
    date_taken = Column(DateTime, index=True)
    camera_make = Column(String)
    camera_model = Column(String)
    lens_model = Column(String)
    
    # Photo settings
    iso = Column(Integer)
    aperture = Column(Float)
    shutter_speed = Column(String)
    focal_length = Column(Float)
    
    # GPS
    gps_latitude = Column(Float)
    gps_longitude = Column(Float)
    gps_altitude = Column(Float)
    
    # Processing
    has_thumb = Column(Boolean, default=False)
    has_web = Column(Boolean, default=False)
    
    # Timestamps
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    
    # Relationships
    folder = relationship("Folder", back_populates="photos")
    similar_groups = relationship("SimilarGroup", secondary="photo_similar_groups", back_populates="photos")


class Folder(Base):
    """Folder/project model"""
    __tablename__ = "folders"
    
    id = Column(Integer, primary_key=True, index=True)
    path = Column(String, nullable=False, unique=True)
    name = Column(String, nullable=False)
    
    # Stats
    total_photos = Column(Integer, default=0)
    favorites_count = Column(Integer, default=0)
    deleted_count = Column(Integer, default=0)
    
    # Timestamps
    created_at = Column(DateTime, default=utcnow)
    last_scanned = Column(DateTime)
    recursive = Column(Boolean)  # scanned with its subfolders (NULL: scanned before this was kept)
    # Taken off the list by the user. Its photos keep their marks: scanning the folder again brings it back
    hidden = Column(Boolean, nullable=False, default=False, server_default="0")

    # Last comparison with the backup disks (JSON, see utils/project_backup.py): the colour of its card
    backup_check = Column(Text)
    backup_checked_at = Column(DateTime)
    
    # Relationships
    photos = relationship("Photo", back_populates="folder")


class SimilarGroup(Base):
    """Group of similar photos (duplicates/bursts)"""
    __tablename__ = "similar_groups"
    
    id = Column(Integer, primary_key=True, index=True)
    folder_id = Column(Integer, ForeignKey("folders.id"))
    
    # Group info
    similarity_score = Column(Float)  # Average similarity in group
    group_type = Column(String)  # 'duplicate', 'burst', 'similar'; 'scene': taken one after another
    
    # Status
    is_reviewed = Column(Boolean, default=False)
    selected_photo_id = Column(Integer)  # The "keeper" photo
    
    created_at = Column(DateTime, default=utcnow)
    
    # Relationships
    photos = relationship("Photo", secondary="photo_similar_groups", back_populates="similar_groups")


class PhotoSimilarGroup(Base):
    """Association table for many-to-many relationship"""
    __tablename__ = "photo_similar_groups"

    photo_id = Column(Integer, ForeignKey("photos.id"), primary_key=True)
    group_id = Column(Integer, ForeignKey("similar_groups.id"), primary_key=True)


# --- Archive catalog: where every photo lives (see docs/IMPROVEMENT_PLAN.md, Fase 6) ---

class Volume(Base):
    """A disk (PC drive, backup disk, old archive disk), identified by its Windows volume serial"""
    __tablename__ = "volumes"

    id = Column(Integer, primary_key=True)
    serial = Column(String, nullable=False, unique=True)
    name = Column(String, nullable=False, unique=True)  # chosen by the user: "WD 4TB azul"
    label = Column(String)  # file system label, as last seen
    role = Column(String, nullable=False, default="archivo")  # trabajo | backup | archivo
    total_bytes = Column(BigInteger)
    created_at = Column(DateTime, default=utcnow)
    last_seen = Column(DateTime)
    last_scanned = Column(DateTime)

    copies = relationship("Copy", back_populates="volume")


class Asset(Base):
    """A photo/video/file as content: one row however many copies exist"""
    __tablename__ = "assets"

    id = Column(Integer, primary_key=True)
    uuid = Column(String, nullable=False, unique=True)
    sha256 = Column(String, nullable=False, unique=True)  # of the original content
    size = Column(BigInteger)
    kind = Column(String, nullable=False, index=True)  # photo | video | other
    format = Column(String)
    width = Column(Integer)
    height = Column(Integer)

    date_taken = Column(DateTime, index=True)  # local time at the place it was taken
    date_offset = Column(String)  # EXIF OffsetTimeOriginal, "+01:00"
    camera_make = Column(String)
    camera_model = Column(String)
    lens_model = Column(String)
    gps_latitude = Column(Float)
    gps_longitude = Column(Float)
    gps_altitude = Column(Float)
    phash = Column(String, index=True)
    dhash = Column(String)

    # The user's marks: on the content, so they hold for every copy on every disk
    favorite = Column(Boolean, nullable=False, default=False, server_default="0", index=True)
    favorite_at = Column(DateTime)
    favorites_reviewed_at = Column(DateTime)  # looked at in search of favorites (its folder was marked)
    # Not wanted: moved to `_papelera/` on every disk when the changes are applied
    discarded = Column(Boolean, nullable=False, default=False, server_default="0", index=True)
    discarded_at = Column(DateTime)

    created_at = Column(DateTime, default=utcnow)

    copies = relationship("Copy", back_populates="asset")


class Copy(Base):
    """One file on one volume. Unreadable files have status 'error' and no asset."""
    __tablename__ = "copies"
    __table_args__ = (UniqueConstraint("volume_id", "rel_path"),)

    id = Column(Integer, primary_key=True)
    volume_id = Column(Integer, ForeignKey("volumes.id"), nullable=False)
    asset_id = Column(Integer, ForeignKey("assets.id"), index=True)
    rel_path = Column(String, nullable=False)  # relative to the volume root, "/" separators
    variant = Column(String, nullable=False, default="original")  # original | reducida
    size = Column(BigInteger)
    mtime_ns = Column(BigInteger)
    sha256 = Column(String, index=True)  # of this file (differs from the asset's for reduced copies)
    status = Column(String, nullable=False, default="ok", index=True)  # ok | falta | error
    error = Column(String)
    first_seen = Column(DateTime, default=utcnow)
    last_seen = Column(DateTime)
    verified_at = Column(DateTime)  # last time its content was hashed

    volume = relationship("Volume", back_populates="copies")
    asset = relationship("Asset", back_populates="copies")


class FolderReview(Base):
    """
    The user checked a folder of a disk by hand. `files` and `bytes` are the folder's own
    files (not its subfolders) at that moment: if they change, the review is out of date.
    """
    __tablename__ = "folder_reviews"
    __table_args__ = (UniqueConstraint("volume_id", "rel_path"),)

    id = Column(Integer, primary_key=True)
    volume_id = Column(Integer, ForeignKey("volumes.id"), nullable=False)
    rel_path = Column(String, nullable=False)  # folder relative to the volume root, "/" separators, "" = root
    files = Column(Integer, nullable=False)
    bytes = Column(BigInteger, nullable=False)
    reviewed_at = Column(DateTime, default=utcnow)


class CatalogRun(Base):
    """
    One run of catalog.py (escanear, comparar, cobertura) or of a copy or rename started from
    the web (copiar, renombrar; volumes = [source, targets...]). Disk names are kept as text, as
    they were at the time: the history must survive a renamed or forgotten disk.
    """
    __tablename__ = "catalog_runs"

    id = Column(Integer, primary_key=True)
    command = Column(String, nullable=False)  # escanear | comparar | cobertura (CLI) | copiar | renombrar (web)
    started_at = Column(DateTime, nullable=False, index=True)
    finished_at = Column(DateTime)  # None: still running, or its console was closed
    outcome = Column(String, nullable=False)  # en curso | ok | con avisos | interrumpido | error
    volumes = Column(Text)  # JSON list of disk names
    target = Column(String)  # scanned path, or the folders compared
    summary = Column(Text)  # JSON: the run's numbers
    report = Column(String)  # CSV written, if any
    error = Column(Text)


class VideoReduction(Base):
    """
    A smaller (H.265) version of a catalogued video, made on the PC and offered to the user, who
    keeps one of the two. Once accepted, the reduced file replaces the original on every disk
    (the original goes to `_originales_reemplazados/`), registered as the 'reducida' variant of
    the same asset: comparisons and coverage take both for the same video.
    Photos minimized from the folder viewer (the non-favorites, JPEG at most 3000 px) are kept here
    too, with kind 'photo': they are applied on the disks the same way. And what could be rescued of
    damaged photos, with kind 'rescue' (`codec` = method, `duration` = share of the picture that is sharp;
    the damaged file goes to `_dañados/`). See utils/photo_rescue.py.
    """
    __tablename__ = "video_reductions"

    kind = Column(String, nullable=False, default="video", server_default="video")  # video | photo | rescue
    id = Column(Integer, primary_key=True)
    original_sha256 = Column(String, nullable=False, unique=True)
    reduced_sha256 = Column(String, index=True)
    status = Column(String, nullable=False, index=True)  # pending | accepted | rejected | not_worth | failed
    volume = Column(String)  # where the original was read from (a disk name, as text)
    folder_id = Column(Integer)  # or the project of the PC (rel_path is then inside it): see utils/project_videos.py
    rel_path = Column(String)
    original_size = Column(BigInteger)
    reduced_size = Column(BigInteger)
    duration = Column(Float)
    width = Column(Integer)
    height = Column(Integer)
    codec = Column(String)
    encoder = Column(String)  # hevc_qsv | libx265
    error = Column(Text)
    created_at = Column(DateTime, default=utcnow)
    decided_at = Column(DateTime)


# Database setup
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _configure_sqlite(dbapi_connection, connection_record):
    # WAL lets readers (gallery) work while background tasks write; busy_timeout waits instead of failing on locks
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()
    dbapi_connection.create_function("distance_km", 4, distance_km, deterministic=True)


EARTH_RADIUS_KM = 6371.0


def distance_km(lat1, lon1, lat2, lon2):
    """Great-circle (haversine) distance in km; also available in SQL as distance_km()"""
    if None in (lat1, lon1, lat2, lon2):
        return None
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


SessionLocal = sessionmaker(autoflush=False, bind=engine)

# Revision matching the schema that existed before migrations were introduced
BASELINE_REVISION = "0001"


def _alembic_config() -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return config


def init_db():
    """Bring the database schema up to date by running Alembic migrations"""
    config = _alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        tables = inspect(connection).get_table_names()
        if "photos" in tables and "alembic_version" not in tables:
            # Database created with create_all() before migrations existed
            command.stamp(config, BASELINE_REVISION)
        command.upgrade(config, "head")


def get_db():
    """Dependency to get database session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
