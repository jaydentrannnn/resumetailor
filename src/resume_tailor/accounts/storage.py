"""How much of a server's disk one person uses, and the limit on it.

Checked before the things that fill it: a tailoring run, an upload, and a copy of a whole
profile. Everything else a person saves is small, and blocking it would stop them from
making room.

Counting is slow, so its answer is kept for a minute. What is being written meanwhile is
counted by hand (`holding`), and the files are counted again afterwards: several uploads
at once, or one after another, share the same room.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from resume_tailor import config
from resume_tailor.accounts import permissions

MB = 1024 * 1024
#: Counting walks every file, so an answer is used for this long.
_KEEP_S = 60.0
_known: dict[str, tuple[float, int]] = {}
#: Bytes now on their way into each person's folders.
_coming: Counter[str] = Counter()
#: Goes up when a person's files changed, so a count that began before is not kept.
_changes: Counter[str] = Counter()
_lock = threading.Lock()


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


def folder_bytes(folder: Path) -> int:
    total = 0
    for entry in _files(str(folder)):
        try:
            total += entry.stat(follow_symlinks=False).st_size
        except FileNotFoundError:
            continue
    return total


def used(person: str) -> int:
    """Bytes in all of one person's folders, at most a minute old."""
    now = time.monotonic()
    known = _known.get(person)
    if known is not None and now - known[0] < _KEEP_S:
        return known[1]
    changes = _changes[person]
    with config.as_person(person):
        roots = {config.person_root(name, person) for name in config._ROOT_NAMES}
        total = sum(map(folder_bytes, roots))
    with _lock:
        if _changes[person] == changes:
            _known[person] = (now, total)
    return total


def forget(person: str) -> None:
    """Count this person's files again at the next question."""
    with _lock:
        _changes[person] += 1
        _known.pop(person, None)


@contextmanager
def counted(more: int) -> Iterator[None]:
    """Count ``more`` bytes as used while they are written. `check` says whether they fit."""
    if not config.is_server():
        yield
        return
    person = config.current_person()
    with _lock:
        _coming[person] += more
    try:
        yield
    finally:
        with _lock:
            _coming[person] -= more
        forget(person)


@contextmanager
def holding(more: int) -> Iterator[None]:
    """Keep room for ``more`` bytes while they are written, or raise `NotAllowed`."""
    with counted(more):
        check()
        yield


def used_mb(person: str) -> int:
    return round(used(person) / MB)


def room() -> int | None:
    """Bytes the current person may still add; None on a desktop, where there is no limit."""
    allowed = permissions.current()
    if allowed is None:
        return None
    person = config.current_person()
    return allowed.storage_mb * MB - used(person) - _coming[person]


def check(more: int = 0) -> None:
    """Raise `NotAllowed` when ``more`` bytes do not fit their limit, or the server's disk."""
    left = room()
    if left is None:
        return
    if left <= more:  # unless they made room in the last minute
        forget(config.current_person())
        left = room()
    if left <= more:
        raise permissions.NotAllowed(
            "Your storage on the server is full. Delete old resumes or a profile, or ask "
            "whoever runs the server for more."
        )
    with _lock:
        everyone = _coming.total()
    if shutil.disk_usage(config.base_root("DATA_ROOT")).free < more + everyone + 512 * MB:
        raise permissions.NotAllowed("The server's disk is almost full. Tell whoever runs it.")
