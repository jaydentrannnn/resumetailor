"""A second check under the whole app: a server never opens another person's file.

Paths come from `config`, which only knows the current person's folder, so nothing should
ever reach this. It is here for the mistake nobody has found yet: a path kept from an
earlier request, or one read from a file somebody uploaded. Python reports every file it
opens (`sys.addaudithook`); on a server, this refuses everything under the storage folders
except the current person's own folder and what everyone shares on purpose.

It does not see files opened by C libraries or other programs, so it is not the boundary,
only the net below it.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

from resume_tailor import config
from resume_tailor.infra import server_lock

#: Audited calls that touch a file, and which of their arguments are paths.
_CALLS: dict[str, tuple[int, ...]] = {
    "open": (0,), "os.listdir": (0,), "os.scandir": (0,), "os.remove": (0,),
    "os.rename": (0, 1), "os.mkdir": (0,), "os.rmdir": (0,), "os.link": (0, 1),
    "os.symlink": (0, 1), "os.truncate": (0,), "os.chmod": (0,), "os.utime": (0,),
    "shutil.copyfile": (0, 1), "shutil.copytree": (0, 1), "shutil.move": (0, 1),
    "shutil.rmtree": (0,), "shutil.make_archive": (2, 3), "shutil.unpack_archive": (0, 1),
    "sqlite3.connect": (0,),
}
#: Files under /proc that libraries read. The rest shows the server's keys or is another
#: way to the same folders.
_PROC_OK = frozenset({
    "cgroup", "cpuinfo", "loadavg", "maps", "meminfo", "mountinfo", "overcommit_memory",
    "smaps_rollup", "stat", "statm", "status", "uptime", "version",
})

_accounts: ContextVar[bool] = ContextVar("accounts_open", default=False)
_LOCK = threading.Lock()
_installed = False


class Refused(config.NoPerson):
    """Code reached for a file outside the current person's folders."""


@contextmanager
def accounts_open() -> Iterator[None]:
    """Let this block use the account list, the owner's keys and the archives: every shared
    name that starts with "accounts". For `accounts` only."""
    token = _accounts.set(True)
    try:
        yield
    finally:
        _accounts.reset(token)


def _full(path: str) -> str:
    """One spelling for each file, whatever link or short name led to it."""
    return os.path.normcase(os.path.realpath(path))


@lru_cache(maxsize=8)
def _full_root(path: str) -> str:
    return _full(path)


def _below(path: str) -> tuple[str, list[str]] | None:
    """The storage root ``path`` is in and the folders under it; None when it is in none."""
    roots = [_full_root(root) for root in config.all_roots()]
    inside = [root for root in roots if path == root or path.startswith(root + os.sep)]
    if not inside:
        return None
    root = max(inside, key=len)  # one root may sit inside another
    return root, [part for part in path[len(root):].split(os.sep) if part]


def _allowed(path: str, root: str, parts: list[str], event: str, mode: str) -> bool:
    """Whether the current person may touch ``parts`` under ``root``."""
    making = event == "os.mkdir"
    if not parts:
        return making
    if parts[0] == config.PEOPLE_DIRNAME:
        return making if len(parts) == 1 else parts[1] == config.person_or_none()
    shared = _full_root(str(config.shared_dir()))
    if path == shared or path.startswith(shared + os.sep):
        return _accounts.get() or not any(part.startswith("accounts") for part in parts)
    if root == _full_root(str(config.base_root("OUTPUT_ROOT"))) and parts[0] == "logs":
        # The log is everyone's: it may be added to and rotated, never read.
        return making or event in {"os.remove", "os.rename"} or mode.startswith("a")
    return parts == [server_lock.FILENAME]


def _check(raw: Any, event: str, mode: str) -> None:
    if isinstance(raw, int) or raw is None:
        return
    text = os.path.abspath(os.fsdecode(raw))
    if text.startswith("//"):  # Linux keeps two leading slashes, and opens the same file
        text = text[1:]
    if text.startswith("/proc/"):
        parts = text.split("/")
        if parts[-1] not in _PROC_OK or {"root", "cwd", "fd", "task"} & set(parts):
            raise Refused("That file is not part of this account.")
        return
    path = _full(text)
    found = _below(path)
    if found and not _allowed(path, *found, event, mode):
        raise Refused("That file is not part of this account.")


def _hook(event: str, args: tuple[Any, ...]) -> None:
    wanted = _CALLS.get(event)
    if wanted is None or not config.is_server():
        return
    mode = args[1] if event == "open" and isinstance(args[1], str) else ""
    for index in wanted:
        if index < len(args):
            _check(args[index], event, mode)


def install() -> None:
    """Start checking. Python cannot remove the hook again; off a server it does nothing."""
    global _installed
    with _LOCK:
        if not _installed:
            sys.addaudithook(_hook)
            _installed = True
