"""The Google Vertex libraries as a part the installed app adds when somebody wants them.

They are not in the installer (`desktop/sidecar/vertex_pack.py`). The app build names the
one file that belongs to it, so the libraries always match the app, and an update that
changes them downloads them again by itself. A source checkout and a server have them
installed like every other package: there `part()` is None.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import subprocess
import sys
import zipfile
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from resume_tailor import config

from . import manager
from .download import ComponentError, Source
from .manager import Part

_log = logging.getLogger(__name__)
#: Written by the app build.
_PIN = "vertex_pack.json"
#: Runs this same program, which tries the libraries and ends (`desktop/sidecar/entry.py`).
CHECK_FLAG = "--check-vertex-runtime"
#: Tells that run where the new, not yet used libraries are.
FOLDER_VAR = "RESUME_TAILOR_VERTEX_DIR"
#: A build without a release, and its test, serve the file themselves. The fingerprint still
#: decides, so this cannot bring in anything else.
_URL_VAR = "RESUME_TAILOR_VERTEX_URL"


def part(changed: Callable[[], None] | None = None) -> Part | None:
    try:
        pin = json.loads((resources.files(__package__) / _PIN).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    source = Source(os.environ.get(_URL_VAR) or pin["url"], pin["size"], pin["sha256"])
    return Part(
        "vertex", pin["sha256"][:12], (source,), pin["unpacked"], _unpack, _test,
        changed or activate,
    )


def _unpack(archive: Path, folder: Path) -> dict[str, Any]:
    with zipfile.ZipFile(archive) as packed:
        packed.extractall(folder)
    return {}


def _test(folder: Path, facts: dict[str, Any]) -> None:
    """Load them in a process of their own: this one keeps what it once imported."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(
            [sys.executable, CHECK_FLAG], env={**os.environ, FOLDER_VAR: str(folder)},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180,
            creationflags=flags, check=False,
        )
    except subprocess.TimeoutExpired:
        raise ComponentError("Google Cloud support did not start. Try again.") from None
    if done.returncode:
        _log.error("the Vertex libraries failed their test: %s", done.stderr[-2000:])
        raise ComponentError("Google Cloud support was added but does not work here.")


def activate() -> None:
    """Let this process import the libraries, if they are there."""
    folder = os.environ.get(FOLDER_VAR)
    if not folder:
        own = part()
        if own is None or not manager.installed(own):
            return
        folder = str(own.folder)
    if folder not in sys.path:
        sys.path.append(folder)
    importlib.invalidate_caches()


def add_again_after_update() -> None:
    """Fetch the libraries of this version when the last one had them, or was from before
    they were separate and Google Cloud is connected."""
    own = part()
    if own is None or manager.installed(own) or not own.sources[0].url:
        return
    if any(config.COMPONENTS_ROOT.glob("vertex-*/" + manager.MARKER)) or _connected():
        manager.start(own)


def _connected() -> bool:
    from resume_tailor.infra import vertex_auth

    try:
        return bool(vertex_auth.state()["connected"])
    except vertex_auth.ConnectionError:
        return False
