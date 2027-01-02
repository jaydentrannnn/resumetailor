"""Which program makes the PDFs, and switching between them."""

from __future__ import annotations

import sys
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from resume_tailor import config
from resume_tailor.components import manager
from resume_tailor.web import pdf_engine, template_calibration
from resume_tailor.web.app import app
from resume_tailor.web.routes import components as routes


@pytest.fixture
def computer(monkeypatch, tmp_path):
    """Set what is installed; `engine()` is what the app would use at its next start."""
    monkeypatch.delenv("RESUME_TAILOR_PDF_BACKEND", raising=False)
    monkeypatch.delenv("SOFFICE_BINARY", raising=False)
    monkeypatch.setattr(config, "COMPONENTS_ROOT", tmp_path / "components")
    monkeypatch.setattr(config, "PDF_BACKEND", config.PDF_BACKEND)
    monkeypatch.setattr(config, "SOFFICE_BINARY", config.SOFFICE_BINARY)
    has = {"word": False, "soffice": None}
    monkeypatch.setattr(config, "word_installed", lambda: has["word"])
    monkeypatch.setattr(config.shutil, "which", lambda name: has["soffice"] if name in ("soffice", has["soffice"]) else None)
    monkeypatch.setattr(config.platform, "system", lambda: "Linux")
    monkeypatch.setattr(config, "reload_calibration", lambda: None)
    return has


def _pick(engine: str) -> None:
    config.COMPONENTS_ROOT.mkdir(exist_ok=True)
    (config.COMPONENTS_ROOT / config.PDF_ENGINE_CHOICE).write_text(engine)


def test_word_is_used_where_it_is_installed(computer):
    computer["word"] = True
    assert config._default_pdf_backend() == "word"
    computer["soffice"] = "/usr/bin/soffice"
    assert config._default_pdf_backend() == "word"


def test_libreoffice_is_used_without_word_or_where_it_was_picked(computer):
    computer["soffice"] = "/usr/bin/soffice"
    assert config._default_pdf_backend() == "soffice"
    computer["word"] = True
    _pick("soffice")
    assert config._default_pdf_backend() == "soffice"
    computer["soffice"] = None  # it was uninstalled since
    assert config._default_pdf_backend() == "word"


def test_the_environment_still_decides(computer, monkeypatch):
    computer["word"] = True
    monkeypatch.setenv("RESUME_TAILOR_PDF_BACKEND", "soffice")
    assert config._default_pdf_backend() == "soffice"


@pytest.mark.skipif(sys.platform != "win32", reason="reads the Windows registry")
def test_word_detection_reads_the_registry():
    assert config.word_installed() in (True, False)


def _own_copy() -> str:
    folder = config.COMPONENTS_ROOT / "libreoffice-9"
    (folder / "program").mkdir(parents=True)
    (folder / "program" / "soffice").write_bytes(b"x")
    (folder / manager.MARKER).write_text('{"binary": "program/soffice"}')
    return str(folder / "program" / "soffice")


class _Change:
    started = 0

    def start(self) -> None:
        _Change.started += 1


@contextmanager
def _idle(*, tune):
    yield _Change()


def test_adding_libreoffice_switches_to_it_and_measures_page_fit(computer, monkeypatch, tmp_path):
    computer["word"] = True
    config.refresh_pdf_engine()
    assert config.PDF_BACKEND == "word"
    computer["soffice"] = _own_copy()
    template = tmp_path / "main_template.docx"
    template.write_bytes(b"x")
    monkeypatch.setattr(config, "DEFAULT_TEMPLATE_PATH", template)
    monkeypatch.setattr(config, "CALIBRATION_SOURCE", "fallback")
    monkeypatch.setattr(_Change, "started", 0)
    busy = [True, True, False]

    @contextmanager
    def changing(*, tune):
        if busy.pop(0):
            raise pdf_engine.HTTPException(409, "Wait for the tailoring job to finish first.")
        yield _Change()

    monkeypatch.setattr(template_calibration, "changing", changing)
    monkeypatch.setattr(pdf_engine, "_RETRY_SECONDS", 0)
    pdf_engine._added()
    assert config.PDF_BACKEND == "soffice" and config.SOFFICE_BINARY == computer["soffice"]
    assert not busy and _Change.started == 1


def test_the_routes_choose_and_remove(computer, monkeypatch):
    monkeypatch.setattr(template_calibration, "changing", _idle)
    monkeypatch.setattr(config, "CALIBRATION_SOURCE", "measured")
    computer["word"] = True
    config.refresh_pdf_engine()
    with TestClient(app) as client:
        assert client.put("/api/components/pdf-engine", json={"engine": "soffice"}).status_code == 409
        computer["soffice"] = _own_copy()
        config.refresh_pdf_engine()
        info = client.put("/api/components/pdf-engine", json={"engine": "soffice"}).json()
        assert info["pdf"] == {"engine": "soffice", "ready": True, "word": True, "libreoffice": True}
        part = manager.Part("libreoffice", "9", (), 1, None, None)
        monkeypatch.setattr(routes, "_parts", lambda: {"libreoffice": part})
        monkeypatch.setattr(routes, "_info", lambda part: routes.PartInfo(
            id=part.id, installed=manager.installed(part), state="idle", download_bytes=1))
        info = client.delete("/api/components/libreoffice").json()
        assert info["pdf"]["engine"] == "word" and not info["parts"][0]["installed"]
        assert client.post("/api/components/nothing").status_code == 404


def test_a_computer_without_either_is_told_in_the_setup_list(computer, monkeypatch):
    config.refresh_pdf_engine()
    monkeypatch.setattr(pdf_engine, "libreoffice_part", lambda: object())
    with TestClient(app) as client:
        items = {item["id"]: item for item in client.get("/api/setup-status").json()["items"]}
    assert not items["pdf"]["ok"] and items["pdf"]["fix"]["label"] == "Add LibreOffice"
