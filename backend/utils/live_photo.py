"""
Live Photos of an iPhone: a still (IMG_0001.HEIC) and a few seconds of video beside it (IMG_0001.MOV).

The same name is not enough to pair them: a video on its own may share its name with a photo, and
the gallery does not show videos, so nobody would notice it was gone. The iPhone writes the same
identifier in both files: only then are they one Live Photo.
"""

import os
import re
from pathlib import Path
from typing import Optional

STILL_EXTENSIONS = ('.heic', '.heif', '.jpg', '.jpeg', '.dng')
VIDEO_SUFFIXES = ('.MOV', '.mov')

_IDENTIFIER_KEY = b'com.apple.quicktime.content.identifier'
_UUID = re.compile(rb'[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}', re.IGNORECASE)
_MAX_HEADER = 64 * 1024 ** 2   # a damaged file may declare any size


def _movie_header(video: Path) -> bytes:
    """The `moov` atom of a QuickTime file, where its metadata is (empty if it has none)"""
    with open(video, 'rb') as f:
        end, position = os.fstat(f.fileno()).st_size, 0
        while position + 8 <= end:
            f.seek(position)
            header = f.read(16)
            size, kind = int.from_bytes(header[:4], 'big'), header[4:8]
            if size == 1:      # the real size comes after, in 64 bits
                size = int.from_bytes(header[8:16], 'big')
            elif size == 0:    # up to the end of the file
                size = end - position
            if size < 8:
                break
            if kind == b'moov':
                f.seek(position)
                return f.read(min(size, _MAX_HEADER))
            position += size
    return b''


def _identifiers(video: Path) -> set:
    header = _movie_header(video)
    return set(_UUID.findall(header)) if _IDENTIFIER_KEY in header else set()


def _video_beside(photo: Path) -> Optional[Path]:
    for suffix in VIDEO_SUFFIXES:
        video = photo.with_suffix(suffix)
        if video.is_file():
            # Windows finds it whatever its case: keep the name it really has
            name = os.path.basename(os.path.realpath(video))
            return video.with_name(name) if name.lower() == video.name.lower() else video
    return None


def live_video(photo: Path) -> Optional[Path]:
    """The video of a Live Photo, given its still; None if it is not one (or it cannot be told)"""
    photo = Path(photo)
    if photo.suffix.lower() not in STILL_EXTENSIONS:
        return None
    try:
        video = _video_beside(photo)
        if video is None:
            return None
        identifiers = _identifiers(video)
        if not identifiers:
            return None
        content = photo.read_bytes()
    except OSError:
        return None
    return video if any(identifier in content for identifier in identifiers) else None


def has_other_still(photo: Path, video: Path) -> bool:
    """Whether another still beside it (the same photo also as JPEG) is of that Live Photo too"""
    photo = Path(photo)
    for suffix in STILL_EXTENSIONS:
        other = photo.with_suffix(suffix)
        if suffix != photo.suffix.lower() and other.is_file() and live_video(other) == video:
            return True
    return False
