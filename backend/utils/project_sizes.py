"""
What each kind of file of a project takes on the PC, for its card on the home screen
"""

import os
from pathlib import Path

from utils.catalog import SKIP_FILES, file_kind

# Working subfolders, at any depth. The discarded photos count as such with all their derivatives.
_WORKING = {'thumbs': 'thumbs', 'web': 'web', 'preferite': 'favorites', 'cancellate': 'discarded'}
_KINDS = {'photo': 'originals', 'video': 'videos', 'other': 'others'}


def project_sizes(root: Path, skip_dirs: frozenset = frozenset()) -> dict:
    """
    {kind: {files, bytes}} of the files on disk. `skip_dirs` (normcased): the projects inside this
    one, which have their own card. What cannot be read is not counted.
    """
    sizes = {kind: {'files': 0, 'bytes': 0} for kind in (*_KINDS.values(), *_WORKING.values())}
    pending = [(str(root), None)]
    while pending:
        directory, working = pending.pop()
        try:
            entries = os.scandir(directory)
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if os.path.normcase(entry.path) not in skip_dirs:
                            pending.append((entry.path, working or _WORKING.get(entry.name.lower())))
                        continue
                    if not entry.is_file() or entry.name.lower() in SKIP_FILES:
                        continue
                    size = entry.stat().st_size   # on Windows it comes with the listing: no file is opened
                except OSError:
                    continue
                total = sizes[working or _KINDS[file_kind(Path(entry.name))]]
                total['files'] += 1
                total['bytes'] += size
    return sizes
