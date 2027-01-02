"""Adding, watching and removing a part. One worker thread per part, state in memory.

A part lives in ``<COMPONENTS_ROOT>/<id>-<version>/`` and counts as there only once its
``installed.json`` is written, which is the last step: a folder without one is a leftover of
an interrupted try and is deleted by the next.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from resume_tailor import config

from .download import Cancelled, ComponentError, Source, fetch

_log = logging.getLogger(__name__)

MARKER = "installed.json"
#: Kept free on the disk beyond what the part itself needs.
_SPARE_BYTES = 500_000_000

State = Literal["idle", "downloading", "unpacking", "testing", "error"]


@dataclass(frozen=True)
class Part:
    """What can be added, and how."""

    id: str
    version: str
    sources: tuple[Source, ...]
    #: Most disk space used while it is being added, without the download.
    unpacked_bytes: int
    #: Unpack the download into an empty folder; what it returns goes into the marker.
    unpack: Callable[[Path, Path], dict[str, Any]]
    #: Prove the unpacked folder works, or raise `ComponentError`.
    test: Callable[[Path, dict[str, Any]], None]
    #: Called in the working thread once it was added.
    changed: Callable[[], None] = lambda: None

    @property
    def folder(self) -> Path:
        return config.COMPONENTS_ROOT / f"{self.id}-{self.version}"


@dataclass(frozen=True)
class Progress:
    """How far adding a part is."""

    state: State = "idle"
    done_bytes: int = 0
    total_bytes: int = 0
    error: str = ""


@dataclass
class _Work:
    progress: Progress = field(default_factory=Progress)
    stop: threading.Event = field(default_factory=threading.Event)


_lock = threading.Lock()
_work: dict[str, _Work] = {}


def installed(part: Part) -> bool:
    return (part.folder / MARKER).is_file()


def progress(part: Part) -> Progress:
    work = _work.get(part.id)
    return work.progress if work else Progress()


def busy(part: Part) -> bool:
    return progress(part).state in ("downloading", "unpacking", "testing")


def start(part: Part) -> None:
    """Add ``part`` in the background. Does nothing when it is there or on its way."""
    with _lock:
        if busy(part) or installed(part):
            return
        work = _work[part.id] = _Work(
            Progress("downloading", total_bytes=part.sources[0].size)
        )
    threading.Thread(target=_add, args=(part, work), name=f"add-{part.id}", daemon=True).start()


def cancel(part: Part) -> None:
    """Stop a download. Unpacking takes a minute or two and is left to finish."""
    if work := _work.get(part.id):
        work.stop.set()


def remove(part: Part) -> None:
    """Delete every version of ``part`` and any unfinished download."""
    if busy(part):
        raise ComponentError("Wait until the download has finished.")
    for found in config.COMPONENTS_ROOT.glob(f"{part.id}-*"):
        if found.is_dir():
            (found / MARKER).unlink(missing_ok=True)
        _delete(found)
    _work.pop(part.id, None)


def _add(part: Part, work: _Work) -> None:
    def show(state: State, **values: Any) -> None:
        work.progress = replace(work.progress, state=state, **values)

    root = config.COMPONENTS_ROOT
    target = root / f"{part.id}-{part.version}.download"
    fresh = root / f"{part.id}-{part.version}.new"
    problem = ""
    try:
        root.mkdir(parents=True, exist_ok=True)
        _require_space(root, part, target)
        fetch(part.sources, target, lambda done: show("downloading", done_bytes=done),
              work.stop.is_set)
        show("unpacking")
        _delete(fresh)
        fresh.mkdir()
        facts = part.unpack(target, fresh)
        show("testing")
        part.test(fresh, facts)
        _put_in_place(fresh, part.folder)
        (part.folder / MARKER).write_text(json.dumps({"version": part.version, **facts}),
                                          encoding="utf-8")
        target.unlink(missing_ok=True)
        part.changed()
        _remove_older(part)
    except Cancelled:
        for leftover in root.glob(f"{target.name}*"):
            leftover.unlink(missing_ok=True)
    except ComponentError as exc:
        problem = str(exc)
    except Exception as exc:  # noqa: BLE001 - shown to the user; the app keeps running
        _log.exception("adding %s failed", part.id)
        problem = f"Something went wrong: {exc}"
    try:
        _delete(fresh)
    finally:  # last, so a new try never meets this one's leftovers
        if problem:
            show("error", error=problem)
        else:
            work.progress = Progress()


def _require_space(root: Path, part: Part, target: Path) -> None:
    here = sum(path.stat().st_size for path in root.glob(f"{target.name}*"))
    needed = part.sources[0].size - here + part.unpacked_bytes + _SPARE_BYTES
    if shutil.disk_usage(root).free < needed:
        raise ComponentError(f"Free up {needed / 1e9:.1f} GB of disk space, then try again.")


def _put_in_place(fresh: Path, folder: Path) -> None:
    """Rename, waiting out a virus scanner that still reads the new files."""
    _delete(folder)
    for _attempt in range(40):
        try:
            fresh.rename(folder)
            return
        except PermissionError:
            time.sleep(0.5)
    raise ComponentError("Another program is using the new files. Try again in a minute.")


def _remove_older(part: Part) -> None:
    for folder in config.COMPONENTS_ROOT.glob(f"{part.id}-*"):
        if folder != part.folder and folder.is_dir():
            _delete(folder)


def _delete(folder: Path) -> None:
    for _attempt in range(3):
        if not folder.exists():
            return
        if folder.is_file():
            folder.unlink(missing_ok=True)
            return
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            time.sleep(0.5)
