"""
Runtime configuration, read from environment variables or backend/.env
(see .env.example). Real environment variables take precedence over .env.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent

load_dotenv(BACKEND_DIR / ".env")

# Local only by default: the API reads any folder on disk. Use 0.0.0.0 to expose it on the LAN.
HOST = os.getenv("PHOTO_CLEANER_HOST", "127.0.0.1")
PORT = int(os.getenv("PHOTO_CLEANER_PORT", "8000"))

DATABASE_URL = os.getenv(
    "PHOTO_CLEANER_DATABASE_URL",
    f"sqlite:///{BACKEND_DIR / 'photo_cleaner.db'}"
)

# Comma-separated list of allowed frontend origins. Empty: any localhost/127.0.0.1 port.
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("PHOTO_CLEANER_CORS_ORIGINS", "").split(",")
    if origin.strip()
]
LOCALHOST_ORIGIN_REGEX = r"http://(localhost|127\.0\.0\.1)(:\d+)?"

# Host names the API answers to (comma-separated). Default: only this machine's loopback names
# while listening on loopback, which blocks DNS-rebinding attacks from websites; no check when
# exposed on the LAN (HOST=0.0.0.0), since the machine's own IP/name is then legitimate.
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
ALLOWED_HOSTS = {
    host.strip().lower()
    for host in os.getenv("PHOTO_CLEANER_ALLOWED_HOSTS", "").split(",")
    if host.strip()
} or (_LOOPBACK_HOSTS if HOST in ("127.0.0.1", "localhost", "::1") else None)

# Explicit FFmpeg executable; otherwise it is looked up on PATH and in common install folders
FFMPEG_PATH = os.getenv("PHOTO_CLEANER_FFMPEG") or None

# Archive catalog cache (thumbnails of every catalogued photo, by content hash). It is what lets
# the archive be browsed with the disks disconnected: a few GB per 100,000 photos.
CATALOG_CACHE_DIR = Path(os.getenv("PHOTO_CLEANER_CATALOG_CACHE") or BACKEND_DIR / "catalog_cache")
