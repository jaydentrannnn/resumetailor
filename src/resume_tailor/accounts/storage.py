"""How much of a server's disk one person uses, and the limit on it.

Checked before the two things that fill it: a tailoring run and an upload. Everything else
a person saves is small, and blocking it would stop them from making room.
"""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Iterator

from resume_tailor import config
from resume_tailor.accounts import permissions

MB = 1024 * 1024
#: Counting walks every file, so an answer is used for this long.
_KEEP_S = 60.0
_known: dict[str, tuple[float, int]] = {}


def _files(folder: str) -> Iterator[os.DirEntry]:
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    yield from _files(entry.path)
                else:
                    yield entry
    except FileNotFoundError:  # never used, or cleaned up while counting
        return


def used(person: str) -> int:
    """Bytes in all of one person's folders, at most a minute old."""
    now = time.monotonic()
    known = _known.get(person)
    if known is not None and now - known[0] < _KEEP_S:
        return known[1]
    total = 0
    with config.as_person(person):
        for root in {str(config.person_root(name, person)) for name in config._ROOT_NAMES}:
            for entry in _files(root):
                try:
                    total += entry.stat(follow_symlinks=False).st_size
                except FileNotFoundError:
                    continue
    _known[person] = (now, total)
    return total


def forget(person: str) -> None:
    _known.pop(person, None)


def used_mb(person: str) -> int:
    return round(used(person) / MB)


def room() -> int | None:
    """Bytes the current person may still add; None on a desktop, where there is no limit."""
    allowed = permissions.current()
    return None if allowed is None else allowed.storage_mb * MB - used(config.current_person())


def check(more: int = 0) -> None:
    """Raise `NotAllowed` when ``more`` bytes do not fit their limit, or the server's disk."""
    left = room()
    if left is None:
        return
    if left <= more:  # unless they made room in the last minute
        _known.pop(config.current_person(), None)
        left = room()
    if left <= more:
        raise permissions.NotAllowed(
            "Your storage on the server is full. Delete old resumes or a profile, or ask "
            "whoever runs the server for more."
        )
    if shutil.disk_usage(config.base_root("DATA_ROOT")).free < more + 512 * MB:
        raise permissions.NotAllowed("The server's disk is almost full. Tell whoever runs it.")
