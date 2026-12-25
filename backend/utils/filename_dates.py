"""
Date taken read from a file name, for photos and videos whose metadata has none
(WhatsApp removes the EXIF date of every photo it sends or receives).
"""

import re
from datetime import datetime
from typing import Optional

# Day and time, as phones and cameras name their files: IMG_20260116_195017, VID_20260116_195017,
# PXL_20260116_195017123, 20260116_195017, Screenshot_20260116-195017
_DAY_AND_TIME = re.compile(r'(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})')
# The same with separators: Screenshot_2021-04-11-09-18-31-376_com.android.chrome,
# WhatsApp Image 2020-04-23 at 20.45.39
_SEPARATED_DAY_AND_TIME = re.compile(
    r'(?<!\d)((?:19|20)\d{2})-(\d{2})-(\d{2})(?:[ _-]| at )(\d{2})[-.:](\d{2})[-.:](\d{2})(?!\d)')
# Day only, as WhatsApp names them: IMG-20260116-WA0003, VID-20260116-WA0003
_WHATSAPP_DAY = re.compile(r'(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})-WA\d', re.IGNORECASE)

_FIRST_YEAR = 1990


def _valid(*parts: int) -> Optional[datetime]:
    try:
        value = datetime(*parts)
    except ValueError:
        return None
    return value if _FIRST_YEAR <= value.year <= datetime.now().year + 1 else None


def date_from_filename(name: str, modified: Optional[float] = None) -> Optional[datetime]:
    """
    The date in a file name (just the name, not its folders), or None. A name with only the day
    (WhatsApp) takes the time from `modified` (file modification time, a timestamp) when that is
    the same day, and midnight otherwise.
    """
    for pattern in (_DAY_AND_TIME, _SEPARATED_DAY_AND_TIME):
        match = pattern.search(name)
        if match:
            return _valid(*map(int, match.groups()))

    match = _WHATSAPP_DAY.search(name)
    if not match:
        return None
    day = _valid(*map(int, match.groups()))
    if day and modified is not None:
        try:
            saved = datetime.fromtimestamp(modified)
        except (OverflowError, OSError, ValueError):
            return day
        if saved.date() == day.date():
            return saved.replace(microsecond=0)
    return day
