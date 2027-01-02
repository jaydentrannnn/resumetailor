"""One large file over an unreliable connection: resumed, size-checked, fingerprint-checked.

The fingerprint is part of the app, so the file is the one that was tested whatever mirror
sent it. Nothing is opened before it matches.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

_CHUNK = 1 << 20
#: Tries in a row that bring nothing before the next address, then giving up.
_TRIES = 4
_TIMEOUT = httpx.Timeout(60.0, connect=15.0)


class ComponentError(RuntimeError):
    """A part could not be added. The text is shown to the user."""


class Cancelled(Exception):
    """The user stopped the download."""


@dataclass(frozen=True)
class Source:
    """One address of a file, and exactly what it must contain."""

    url: str
    size: int
    sha256: str


Progress = Callable[[int], None]
Stop = Callable[[], bool]


def fetch(sources: tuple[Source, ...], target: Path, progress: Progress, stopped: Stop) -> None:
    """Save the first source that answers as ``target``; raise `ComponentError` if none does."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():  # an earlier try got this far and failed later
        have = target.stat().st_size
        if any(s.size == have and s.sha256 == _sha256(target, stopped) for s in sources):
            return
    problem = "Could not download it. Check your internet connection, then try again."
    for source in sources:
        part = target.with_name(f"{target.name}.{source.sha256[:12]}.part")
        if not _download(source, part, progress, stopped):
            continue
        if _sha256(part, stopped) == source.sha256:
            part.replace(target)
            return
        part.unlink(missing_ok=True)
        problem = "The downloaded file was damaged, so it was deleted. Try again."
    raise ComponentError(problem)


def _download(source: Source, part: Path, progress: Progress, stopped: Stop) -> bool:
    """Bring ``part`` to full size, continuing where an earlier try ended."""
    failures = 0
    while failures < _TRIES:
        have = part.stat().st_size if part.exists() else 0
        if have > source.size:
            part.unlink()
            have = 0
        progress(have)
        if have == source.size:
            return True
        try:
            if not _stream(source, part, have, progress, stopped):
                return False
        except (httpx.HTTPError, httpx.InvalidURL):
            pass
        got = part.stat().st_size if part.exists() else 0
        failures = 0 if got > have else failures + 1
        if got != source.size:
            _pause(min(2.0**failures, 8.0), stopped)
    return False


def _stream(source: Source, part: Path, have: int, progress: Progress, stopped: Stop) -> bool:
    """One request. False when this address does not have the file."""
    headers = {"Accept-Encoding": "identity"}
    if have:
        headers["Range"] = f"bytes={have}-"
    with httpx.stream(
        "GET", source.url, headers=headers, follow_redirects=True, timeout=_TIMEOUT
    ) as response:
        if response.status_code in (404, 410):
            return False
        if response.status_code == 416:
            part.unlink(missing_ok=True)
            return True
        response.raise_for_status()
        begins = re.match(r"bytes (\d+)-", response.headers.get("content-range", ""))
        resumed = response.status_code == 206 and begins and int(begins[1]) == have
        done = have if resumed else 0
        length = response.headers.get("content-length")
        if length and done + int(length) != source.size:
            return False  # a Wi-Fi sign-in page, or another file
        with part.open("ab" if resumed else "wb") as out:
            for chunk in response.iter_bytes(_CHUNK):
                if stopped():
                    raise Cancelled
                done += len(chunk)
                if done > source.size:
                    return False
                out.write(chunk)
                progress(done)
    return True


def _pause(seconds: float, stopped: Stop) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if stopped():
            raise Cancelled
        time.sleep(0.1)


def _sha256(path: Path, stopped: Stop) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_CHUNK * 4):
            if stopped():
                raise Cancelled
            digest.update(block)
    return digest.hexdigest()
