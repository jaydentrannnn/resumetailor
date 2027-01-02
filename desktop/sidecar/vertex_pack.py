"""Split the Google Vertex libraries out of the installer (`resumetailor.spec` calls this).

They are a third of the unpacked app and only people who use Google Cloud need them, so they
ship as one zip beside the installers and `resume_tailor.components.vertex` downloads it.

PyInstaller analyses the app twice, with and without `ROOTS`. What only the first finds goes
into the zip, in the layout Python imports from a plain folder. A package the app keeps a
part of stays whole in the app: Python looks for a package's modules in one place only.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import py_compile
import sys
import tempfile
import zipfile
from pathlib import Path

#: Imported for Vertex alone. Whatever only these import follows them out.
ROOTS = [
    "litellm", "tiktoken", "tiktoken_ext", "google.auth", "google.oauth2",
    "google_auth_oauthlib",
]
#: The fingerprint the app is built with, inside the `resume_tailor.components` package.
PIN = "vertex_pack.json"

Toc = list[tuple[str, str, str]]


def _top(name: str) -> str:
    return name.replace("\\", "/").split("/")[0]


def split(full: Toc, small: Toc, kept: set[str], *, modules: bool) -> tuple[Toc, Toc]:
    """What the app still needs from ``full``, and what the zip takes."""
    here = {entry[0] for entry in small}
    back, out = [], []
    for entry in full:
        if entry[0] in here:
            continue
        top = entry[0].split(".")[0] if modules else _top(entry[0])
        # A library file at the top level belongs to the program itself.
        alone = not modules and top == entry[0]
        (back if top in kept or alone else out).append(entry)
    return back, out


def platform_name() -> str:
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)
    machine = {"amd64": "x64", "x86_64": "x64"}.get(platform.machine().lower(), "arm64")
    return f"{system}-{machine}"


def _module_file(name: str, source: str) -> str:
    """Where a compiled module lies in a plain folder."""
    path = name.replace(".", "/")
    return f"{path}/__init__.pyc" if Path(source).stem == "__init__" else f"{path}.pyc"


def write(pure: Toc, files: Toc, target: Path) -> dict:
    """Write the zip and return what the app must know about it.

    The same libraries give the same bytes, so an app update does not download it again."""
    target.parent.mkdir(parents=True, exist_ok=True)
    unpacked = 0
    with (
        tempfile.TemporaryDirectory() as tmp,
        zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out,
    ):
        found: dict[str, bytes] = {}
        for name, source, _kind in pure:
            if not source.endswith(".py"):
                continue  # a namespace package: the folder alone is enough
            arc = _module_file(name, source)
            compiled = Path(tmp) / "one.pyc"
            py_compile.compile(
                source, cfile=str(compiled), dfile=arc.removesuffix("c"), doraise=True,
                invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
            )
            found[arc] = compiled.read_bytes()
        for name, source, _kind in files:
            found[name.replace("\\", "/")] = Path(source).read_bytes()
        for arc in sorted(found):
            info = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            out.writestr(info, found[arc])
            unpacked += len(found[arc])
    return {
        "file": target.name,
        "url": _url(target.name),
        "size": target.stat().st_size,
        "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "unpacked": unpacked,
    }


def _url(name: str) -> str:
    """The release this build is attached to; empty for a build without a tag."""
    ref, repo = os.environ.get("GITHUB_REF", ""), os.environ.get("GITHUB_REPOSITORY", "")
    if not ref.startswith("refs/tags/v") or not repo:
        return ""
    return f"https://github.com/{repo}/releases/download/{ref.removeprefix('refs/tags/')}/{name}"


def take_out(full, small, folder: Path) -> Toc:
    """Move the Vertex libraries from ``small`` into a zip in ``folder``; the data entry that
    tells the app about it comes back. ``full`` and ``small`` are PyInstaller analyses."""
    kept = {entry[0].split(".")[0] for entry in small.pure} | {
        _top(entry[0]) for entry in [*small.binaries, *small.datas] if _top(entry[0]) != entry[0]
    }
    back, pure = split(full.pure, small.pure, kept, modules=True)
    small.pure.extend(back)
    files: Toc = []
    for name in ("binaries", "datas"):
        back, out = split(getattr(full, name), getattr(small, name), kept, modules=False)
        getattr(small, name).extend(back)
        files += out
    if not any(name == "litellm" for name, *_ in pure):
        raise SystemExit("The app still contains litellm: something else imports it now.")
    target = folder / f"ResumeTailor-vertex-{platform_name()}.zip"
    facts = write(pure, files, target)
    print(f"Vertex pack: {target.name}, {facts['size'] / 1e6:.0f} MB, "
          f"{facts['unpacked'] / 1e6:.0f} MB unpacked, {len(pure)} modules")
    pin = folder / PIN
    pin.write_text(json.dumps(facts, indent=2), encoding="utf-8")
    return [(f"resume_tailor/components/{PIN}", str(pin), "DATA")]
