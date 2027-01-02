"""LibreOffice as a part the app adds itself, for computers without Word.

One tested version. Neither system needs an administrator password: on Windows
``msiexec /a`` only unpacks the official installer into a folder, and on a Mac the program
is copied out of the disk image. Nothing is registered with the system, so deleting the
folder removes all of it.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .download import ComponentError, Source
from .manager import Part

VERSION = "26.2.7"
#: The same version after the next one replaced it on the main site. Built a second time,
#: so its files have their own fingerprints.
_ARCHIVED = "26.2.7.2"

_NOW = f"https://download.documentfoundation.org/libreoffice/stable/{VERSION}/"
_LATER = f"https://downloadarchive.documentfoundation.org/libreoffice/old/{_ARCHIVED}/"

_WINDOWS = (
    Source(f"{_NOW}win/x86_64/LibreOffice_{VERSION}_Win_x86-64.msi", 373_121_024,
           "480fecf759fc6393bd614fbf43753eb95a8198fc1a065d41b727e3b664cd1e59"),
    Source(f"{_LATER}win/x86_64/LibreOffice_{_ARCHIVED}_Win_x86-64.msi", 373_186_560,
           "4dc72c6d99b2f7c28a320eb7995e5f2b400ac1468ea9ff6f52592c3ac093e647"),
)
_MAC_ARM = (
    Source(f"{_NOW}mac/aarch64/LibreOffice_{VERSION}_MacOS_aarch64.dmg", 297_813_809,
           "58601808ae2b919c82dc7c4d6a26389de0e167f344ca48e5b6c9189218eb95ae"),
    Source(f"{_LATER}mac/aarch64/LibreOffice_{_ARCHIVED}_MacOS_aarch64.dmg", 297_742_537,
           "7bbacb5a6b9960e99a9632445c33cff03fe30f3128d5ce26193c12d3982772cc"),
)
_MAC_INTEL = (
    Source(f"{_NOW}mac/x86_64/LibreOffice_{VERSION}_MacOS_x86-64.dmg", 308_070_986,
           "26a830205c617cc624b2a83783ef46434a4d6c337c3a873f79c43012171f83de"),
    Source(f"{_LATER}mac/x86_64/LibreOffice_{_ARCHIVED}_MacOS_x86-64.dmg", 308_192_609,
           "c6dfa3a0988851bac5643d4ccd0b5320bf50f222bbe6914d4f808eb986f86182"),
)

#: Left out on Windows: help, spelling, clip art, translations. 1.6 GB becomes 0.6 GB.
_UNUSED = (
    "help", "readmes", "share/extensions", "share/gallery", "share/template",
    "share/wizards", "share/Scripts", "share/basic", "share/autotext", "share/labels",
    "share/firebird", "share/tipoftheday", "share/xpdfimport", "program/resource",
)
#: The installer puts these into Windows itself; a copy reads them from its own folder.
#: They stand in for Calibri, Cambria, Arial and Times New Roman, and draw bullets.
_FONTS = ("Carlito", "Caladea", "Liberation", "DejaVuSans", "opens_")

#: `msiexec`: another installation is running.
_MSI_BUSY = 1618
#: `msiexec`: blocked by the computer's administrator.
_MSI_BLOCKED = (1625, 1643)
_UNPACK_TIMEOUT = 900


def _unpack_windows(msi: Path, folder: Path) -> dict[str, Any]:
    tool = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "msiexec.exe"
    # One string: msiexec wants the quotes around the value, not around the whole argument.
    command = f'"{tool}" /a "{msi}" /qn /norestart TARGETDIR="{folder}"'
    deadline = time.monotonic() + _UNPACK_TIMEOUT
    while (code := _run(command)) == _MSI_BUSY and time.monotonic() < deadline:
        time.sleep(10)
    if code in _MSI_BLOCKED:
        raise ComponentError(
            "This computer does not allow it. Ask its administrator to install LibreOffice."
        )
    if code == _MSI_BUSY:
        raise ComponentError("Windows is installing something else. Try again when it is done.")
    if code:
        raise ComponentError(f"Windows could not unpack LibreOffice (code {code}).")
    _trim(folder)
    return {"binary": "program/soffice.exe"}


def _run(command: str | list[str]) -> int:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, timeout=_UNPACK_TIMEOUT,
            creationflags=flags, check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        raise ComponentError("Unpacking LibreOffice took too long. Try again.") from None


def _trim(folder: Path) -> None:
    """Keep what turns a resume into a PDF. The language files cost most of each start:
    with all of them a page check takes 8 seconds, with English alone 2.4."""
    fonts = folder / "share" / "fonts" / "truetype"
    fonts.mkdir(parents=True, exist_ok=True)
    for path in (folder / "Fonts").glob("*"):
        if path.name.startswith(_FONTS):
            path.replace(fonts / path.name)
    shutil.rmtree(folder / "Fonts", ignore_errors=True)
    for name in _UNUSED:
        shutil.rmtree(folder / name, ignore_errors=True)
    for path in folder.glob("program/python-core-*"):
        shutil.rmtree(path, ignore_errors=True)
    for path in (folder / "share" / "registry" / "res").glob("*.xcd"):
        if not re.search(r"_en-US\.xcd$", path.name):
            path.unlink(missing_ok=True)
    for path in folder.glob("*.msi"):
        path.unlink(missing_ok=True)


def _unpack_mac(image: Path, folder: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="rt-lo-") as mount:
        code = _run([
            "/usr/bin/hdiutil", "attach", str(image), "-nobrowse", "-readonly", "-noautoopen",
            "-mountpoint", mount,
        ])
        if code:
            raise ComponentError(f"The Mac could not open the LibreOffice image (code {code}).")
        try:
            # `ditto` keeps the signature and the links inside the app intact.
            code = _run([
                "/usr/bin/ditto", f"{mount}/LibreOffice.app", str(folder / "LibreOffice.app"),
            ])
        finally:
            _run(["/usr/bin/hdiutil", "detach", mount, "-force"])
    if code:
        raise ComponentError(f"LibreOffice could not be copied (code {code}).")
    return {"binary": "LibreOffice.app/Contents/MacOS/soffice"}


def _test(folder: Path, facts: dict[str, Any]) -> None:
    from resume_tailor.document import convert

    try:
        convert.try_soffice(str(folder / facts["binary"]))
    except RuntimeError as exc:
        raise ComponentError(f"LibreOffice was unpacked but does not work here: {exc}") from exc


def part(changed: Callable[[], None] = lambda: None) -> Part | None:
    """LibreOffice for this computer, or None where the app has no copy for it."""
    system, machine = platform.system(), platform.machine().lower()
    if system == "Windows" and machine in ("amd64", "x86_64", "arm64"):
        return Part(
            "libreoffice", VERSION, _WINDOWS, 1_700_000_000, _unpack_windows, _test, changed
        )
    if system == "Darwin":
        sources = _MAC_ARM if machine == "arm64" else _MAC_INTEL
        return Part("libreoffice", VERSION, sources, 1_000_000_000, _unpack_mac, _test, changed)
    return None
