"""The server writes a letter a form asks for on the laptop (`link/letters.py`)."""

from __future__ import annotations

import json

from resume_tailor.link import letters
from resume_tailor.pipeline import runs
from resume_tailor.web.routes import jobs as job_routes
from resume_tailor.web.schemas import CoverLetterOut


def _server_writes(monkeypatch, both):
    def regenerate(job_id, **_how):
        folder = runs.run_dir(job_id)
        for name in ("cover.docx", "cover.pdf", "cover.md"):
            (folder / name).write_bytes(f"{name} by the server".encode())
        return CoverLetterOut(paragraphs=["Dear team"])

    monkeypatch.setattr(job_routes, "regenerate_cover_letter", regenerate)


def _run(job_id):
    folder = runs.run_dir(job_id)
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"job_id": job_id, "status": "succeeded"}))
    return folder


def test_the_server_writes_the_letter(connected, monkeypatch):
    _server_writes(monkeypatch, connected)
    connected.on_server(lambda: _run("r1"))
    folder = _run("r1")
    assert letters.write("r1")
    assert (folder / "cover.pdf").read_bytes() == b"cover.pdf by the server"
    assert json.loads((folder / "cover.json").read_text("utf-8"))["paragraphs"] == ["Dear team"]


def test_this_computer_writes_it_when_the_server_cannot(connected, monkeypatch):
    _server_writes(monkeypatch, connected)
    folder = _run("only-here")
    assert not letters.write("only-here")
    connected.away = True
    assert not letters.write("only-here")
    assert not (folder / "cover.pdf").exists()
