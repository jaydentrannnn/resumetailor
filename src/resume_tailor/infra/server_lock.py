"""One server per data folder carries on the work a restart left behind.

Uvicorn runs the app's startup before it binds the port, so a second launch on the same
data gets that far even when it is about to exit. Without this it would start the first
server's tailoring jobs again beside it and mark the applications it is on as failed.
"""

from __future__ import annotations

import errno
import os
from typing import IO

from resume_tailor import config

FILENAME = ".server.lock"
_BUSY = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)

#: Held until the process ends, however it ends: the system releases it then.
_held: IO[bytes] | None = None


def claim() -> bool:
    """Whether this process is the one server of the data folder."""
    global _held
    if _held is not None:
        return True
    root = config.base_root("DATA_ROOT")
    root.mkdir(parents=True, exist_ok=True)
    handle = (root / FILENAME).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        # A folder that cannot lock at all (some network drives) has no second server
        # to tell apart, so the work still goes on.
        return exc.errno not in _BUSY
    _held = handle
    return True
