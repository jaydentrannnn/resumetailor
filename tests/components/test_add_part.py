"""Downloading and adding a part, against a server on this computer."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from resume_tailor import config
from resume_tailor.components import download, libreoffice, manager
from resume_tailor.components.download import Cancelled, ComponentError, Source

DATA = bytes(range(256)) * 12_000
SHA = hashlib.sha256(DATA).hexdigest()


class _Mirror(BaseHTTPRequestHandler):
    """Serves `DATA`; `/breaks` drops the line half-way until asked to continue."""

    ranges: list[str | None] = []

    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        asked = self.headers.get("Range")
        self.ranges.append(asked)
        if self.path == "/gone":
            self.send_error(404)
            return
        start = int(re.match(r"bytes=(\d+)-", asked)[1]) if asked else 0
        body = b"<html>Sign in to the Wi-Fi</html>" if self.path == "/portal" else DATA[start:]
        self.send_response(206 if asked else 200)
        if asked:
            self.send_header("Content-Range", f"bytes {start}-{len(DATA) - 1}/{len(DATA)}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.path == "/breaks" and not asked:
            self.wfile.write(body[: len(body) // 2])
            self.wfile.flush()
            self.connection.close()
            return
        self.wfile.write(body)


@pytest.fixture
def mirror(monkeypatch):
    _Mirror.ranges = []
    monkeypatch.setattr(download, "_pause", lambda seconds, stopped: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Mirror)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield lambda path, sha=SHA: Source(f"http://127.0.0.1:{server.server_port}{path}", len(DATA), sha)
    server.shutdown()
    server.server_close()


def _fetch(sources, target: Path, stopped=lambda: False) -> list[int]:
    seen: list[int] = []
    download.fetch(tuple(sources), target, seen.append, stopped)
    return seen


def test_an_interrupted_download_continues_where_it_stopped(mirror, tmp_path):
    seen = _fetch([mirror("/breaks")], tmp_path / "file")
    assert (tmp_path / "file").read_bytes() == DATA
    assert _Mirror.ranges[0] is None and _Mirror.ranges[1] not in (None, "bytes=0-")
    assert seen == sorted(seen) and seen[-1] == len(DATA)
    assert not list(tmp_path.glob("*.part"))


def test_the_archive_is_used_once_the_first_address_is_gone(mirror, tmp_path):
    _fetch([mirror("/gone"), mirror("/file")], tmp_path / "file")
    assert (tmp_path / "file").read_bytes() == DATA


def test_a_file_that_does_not_match_is_never_kept(mirror, tmp_path):
    with pytest.raises(ComponentError, match="damaged"):
        _fetch([mirror("/file", "0" * 64)], tmp_path / "file")
    with pytest.raises(ComponentError, match="internet connection"):
        _fetch([mirror("/portal")], tmp_path / "file")
    assert not (tmp_path / "file").exists()


def test_stopping_ends_the_download(mirror, tmp_path):
    with pytest.raises(Cancelled):
        _fetch([mirror("/file")], tmp_path / "file", lambda: True)


@pytest.fixture
def part(mirror, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "COMPONENTS_ROOT", tmp_path / "components")
    monkeypatch.setattr(manager, "_work", {})
    monkeypatch.setattr(manager, "_SPARE_BYTES", 0)

    def unpack(file: Path, folder: Path) -> dict:
        (folder / "tool").write_bytes(file.read_bytes()[:10])
        return {"binary": "tool"}

    return manager.Part("libreoffice", "2", (mirror("/file"),), 1, unpack, lambda folder, facts: None)


def _wait(part: manager.Part) -> manager.Progress:
    deadline = time.monotonic() + 10
    while manager.busy(part) and time.monotonic() < deadline:
        time.sleep(0.01)
    return manager.progress(part)


def test_a_part_counts_only_when_it_is_complete(part):
    changed = []
    old = config.COMPONENTS_ROOT / "libreoffice-1"
    old.mkdir(parents=True)
    (old / manager.MARKER).write_text("{}")
    manager.start(replace(part, changed=lambda: changed.append(manager.installed(part))))
    assert _wait(part).state == "idle"
    assert changed == [True]
    assert [path.name for path in config.COMPONENTS_ROOT.iterdir()] == ["libreoffice-2"]
    assert json.loads((part.folder / manager.MARKER).read_text()) == {"version": "2", "binary": "tool"}
    assert config.downloaded_soffice() == str(part.folder / "tool")
    manager.remove(part)
    assert not manager.installed(part) and config.downloaded_soffice() is None


def test_a_part_that_fails_its_test_is_deleted_but_not_downloaded_again(part):
    def broken(folder, facts):
        raise ComponentError("It does not start.")

    manager.start(replace(part, test=broken))
    assert _wait(part).error == "It does not start."
    assert [path.name for path in config.COMPONENTS_ROOT.iterdir()] == ["libreoffice-2.download"]
    _Mirror.ranges.clear()
    manager.start(part)
    assert _wait(part).state == "idle" and manager.installed(part)
    assert not _Mirror.ranges


def test_a_full_disk_is_said_before_downloading(part, monkeypatch):
    monkeypatch.setattr(manager.shutil, "disk_usage", lambda path: type("Disk", (), {"free": 5}))
    manager.start(part)
    assert "Free up" in _wait(part).error
    assert not _Mirror.ranges


def test_windows_unpacking_keeps_only_what_a_resume_needs(tmp_path, monkeypatch):
    commands = []

    def fake_msiexec(command):
        commands.append(command)
        if len(commands) == 1:
            return 1618  # another installation is running
        for name in (
            "program/soffice.exe", "program/resource/de/x.mo", "program/python-core-3/os.py",
            "help/media/a.png", "share/registry/main.xcd", "share/registry/res/registry_de.xcd",
            "share/registry/res/registry_en-US.xcd", "Fonts/Carlito-Bold.ttf",
            "Fonts/Rubik-Bold.ttf", "LibreOffice.msi",
        ):
            path = tmp_path / "a b" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
        return 0

    monkeypatch.setattr(libreoffice, "_run", fake_msiexec)
    monkeypatch.setattr(libreoffice.time, "sleep", lambda seconds: None)
    facts = libreoffice._unpack_windows(tmp_path / "lo.msi", tmp_path / "a b")
    assert facts == {"binary": "program/soffice.exe"}
    assert f'TARGETDIR="{tmp_path / "a b"}"' in commands[0] and len(commands) == 2
    kept = {p.relative_to(tmp_path / "a b").as_posix() for p in (tmp_path / "a b").rglob("*") if p.is_file()}
    assert kept == {
        "program/soffice.exe", "share/registry/main.xcd", "share/registry/res/registry_en-US.xcd",
        "share/fonts/truetype/Carlito-Bold.ttf",
    }


def test_a_mac_image_is_always_closed_again(tmp_path, monkeypatch):
    commands = []

    def run(command):
        commands.append(command[1] if "hdiutil" in command[0] else "ditto")
        return 1 if "ditto" in command[0] else 0

    monkeypatch.setattr(libreoffice, "_run", run)
    with pytest.raises(ComponentError, match="could not be copied"):
        libreoffice._unpack_mac(tmp_path / "lo.dmg", tmp_path)
    assert commands == ["attach", "ditto", "detach"]


def test_every_computer_gets_its_own_file(monkeypatch):
    def name(system, machine):
        monkeypatch.setattr(libreoffice.platform, "system", lambda: system)
        monkeypatch.setattr(libreoffice.platform, "machine", lambda: machine)
        found = libreoffice.part()
        return found and [source.url.rsplit("_", 2)[-1] for source in found.sources]

    assert name("Windows", "AMD64") == ["x86-64.msi"] * 2
    assert name("Darwin", "arm64") == ["aarch64.dmg"] * 2
    assert name("Darwin", "x86_64") == ["x86-64.dmg"] * 2
    assert name("Linux", "x86_64") is None
