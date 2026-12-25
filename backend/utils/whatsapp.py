"""
Photos sent or received through WhatsApp: it compresses them and removes their EXIF data, so they
need no web version, and next to the original they are the copy to let go.
"""

import re

# IMG-20230512-WA0007.jpg
_WHATSAPP_NAME = re.compile(r'(?<![a-z0-9])WA\d{4}(?!\d)', re.IGNORECASE)

# Fields only the camera writes. Not the date: without EXIF it is taken from the file name.
_EXIF_FIELDS = ('camera_make', 'camera_model', 'lens_model', 'iso', 'aperture', 'shutter_speed',
                'focal_length', 'gps_latitude')


def is_whatsapp(path) -> bool:
    """In a WhatsApp folder (at any depth inside it), or named as WhatsApp names its files"""
    path = str(path).replace('\\', '/')
    return 'whatsapp' in path.lower() or bool(_WHATSAPP_NAME.search(path.rpartition('/')[2]))


def has_exif(photo) -> bool:
    """Whether a Photo or an Asset keeps what the camera wrote (camera, settings or GPS)"""
    return any(getattr(photo, field, None) is not None for field in _EXIF_FIELDS)
