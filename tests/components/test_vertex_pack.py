"""The Google Vertex libraries outside the installer: building the file, and adding it."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from resume_tailor import config
from resume_tailor.components import manager, vertex
from resume_tailor.infra import vertex_catalog
from resume_tailor.web.app import app

_PATH = Path(__file__).resolve().parents[2] / "desktop" / "sidecar" / "vertex_pack.py"
_spec = importlib.util.spec_from_file_location("vertex_pack", _PATH)
pack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pack)


@pytest.fixture
def libraries(tmp_path):
    """Two PyInstaller analyses of a tiny app: with `litellm`, and without it."""
    def file(name: str, text: str = "x = 1\n") -> str:
        path = tmp_path / "site" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return str(path)

    app_module = ("app", file("app.py"), "PYMODULE")
    shared = ("email", file("email/__init__.py"), "PYMODULE")
    small = SimpleNamespace(pure=[app_module, shared], binaries=[("python313.dll", file("p"), "BINARY")], datas=[])
    full = SimpleNamespace(
        pure=[
            app_module, shared, ("email.extra", file("email/extra.py"), "PYMODULE"),
            ("litellm", file("litellm/__init__.py", "from .main import answer\n"), "PYMODULE"),
            ("litellm.main", file("litellm/main.py", "answer = 42\n"), "PYMODULE"),
            ("google", "-", "PYMODULE"),
        ],
        binaries=[*small.binaries, ("ssl.dll", file("s"), "BINARY"),
                  ("tiktoken\\fast.pyd", file("f"), "EXTENSION")],
        datas=[("litellm/prices.json", file("prices.json", "{}"), "DATA")],
    )
    return full, small


def test_only_what_vertex_alone_needs_leaves_the_app(libraries, tmp_path, monkeypatch):
    full, small = libraries
    monkeypatch.setenv("GITHUB_REF", "refs/tags/v1.40.0")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/app")
    entry = pack.take_out(full, small, tmp_path / "out")
    assert [name for name, *_ in small.pure] == ["app", "email", "email.extra"]
    assert [name for name, *_ in small.binaries] == ["python313.dll", "ssl.dll"]
    assert entry[0][0] == "resume_tailor/components/vertex_pack.json"
    pin = json.loads(Path(entry[0][1]).read_text())
    archive = tmp_path / "out" / pin["file"]
    assert pin["url"] == f"https://github.com/owner/app/releases/download/v1.40.0/{pin['file']}"
    assert pin["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
    with zipfile.ZipFile(archive) as packed:
        assert packed.namelist() == [
            "litellm/__init__.pyc", "litellm/main.pyc", "litellm/prices.json", "tiktoken/fast.pyd",
        ]


def test_the_same_libraries_give_the_same_file(libraries, tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_REF", raising=False)
    full, _small = libraries
    one = pack.write(full.pure, full.datas, tmp_path / "a" / "x.zip")
    two = pack.write(list(reversed(full.pure)), full.datas, tmp_path / "b" / "x.zip")
    assert one == two and one["url"] == ""


def test_a_build_that_still_needs_the_library_fails(libraries, tmp_path):
    full, _small = libraries
    with pytest.raises(SystemExit, match="still contains litellm"):
        pack.take_out(full, SimpleNamespace(pure=list(full.pure), binaries=[], datas=[]), tmp_path)


@pytest.fixture
def installed_app(libraries, tmp_path, monkeypatch):
    """An app built without the libraries, whose file is there to download."""
    full, _small = libraries
    pin = pack.write(full.pure, full.datas, tmp_path / "out" / "ResumeTailor-vertex-x.zip")
    package = tmp_path / "package"
    package.mkdir()
    (package / "vertex_pack.json").write_text(json.dumps({**pin, "url": "https://example.invalid/x"}))
    monkeypatch.setattr(vertex.resources, "files", lambda name: package)
    monkeypatch.setattr(config, "COMPONENTS_ROOT", tmp_path / "components")
    monkeypatch.setattr(manager, "_work", {})
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delenv(vertex.FOLDER_VAR, raising=False)
    return tmp_path / "out" / pin["file"]


def test_the_added_libraries_can_be_imported(installed_app):
    part = vertex.part()
    vertex.activate()
    assert str(part.folder) not in sys.path
    part.folder.mkdir(parents=True)
    vertex._unpack(installed_app, part.folder)
    (part.folder / manager.MARKER).write_text("{}")
    vertex.activate()
    vertex.activate()
    assert sys.path.count(str(part.folder)) == 1
    spec = importlib.util.spec_from_file_location("one", part.folder / "litellm" / "main.pyc")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.answer == 42


@pytest.mark.parametrize(("older", "connected", "starts"), [
    (True, False, True), (False, True, True), (False, False, False),
])
def test_an_update_brings_them_back_only_for_people_who_had_them(
    installed_app, monkeypatch, older, connected, starts
):
    started = []
    monkeypatch.setattr(manager, "start", started.append)
    monkeypatch.setattr(vertex, "_connected", lambda: connected)
    if older:
        folder = config.COMPONENTS_ROOT / "vertex-old"
        folder.mkdir(parents=True)
        (folder / manager.MARKER).write_text("{}")
    vertex.add_again_after_update()
    assert bool(started) is starts


def test_without_them_google_says_what_to_do(monkeypatch):
    monkeypatch.setattr(vertex_catalog, "added", lambda: False)
    with TestClient(app) as client:
        answer = client.get("/api/vertex/models")
    assert answer.status_code == 409 and "Add Google Cloud support" in answer.json()["detail"]
    with pytest.raises(vertex_catalog.NotAdded):
        vertex_catalog.sdk()


def test_a_checkout_has_them_already():
    assert vertex.part() is None and vertex_catalog.added()
