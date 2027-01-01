"""Treat a profile a laptop brings along as untrusted, including its SQLite rows."""

import io
import json
import sqlite3
import zipfile
from contextlib import closing

import pytest
from jinja2.defaults import DEFAULT_NAMESPACE
from jinja2.sandbox import unsafe

from resume_tailor import accounts, config
from resume_tailor.apply.funnel import store
from resume_tailor.storage import db
from tests.accounts.two_people import PRIVATE, STAMP, check_response, response_bytes, snapshot
from tests.fixtures import _docx_bytes


@pytest.fixture
def server(two_runs):
    """These tests supply their own templates and profiles inside the upload."""
    return two_runs


def export(server):
    response = server.request("GET", "data/export.zip")
    check_response(response)
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def upload(server, members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, raw in members.items():
            archive.writestr(name, raw)
    response = server.request(
        "POST", "data/import", files={"file": ("profile.zip", buffer.getvalue())}
    )
    check_response(response)
    return response


def install(server, members):
    response = upload(server, members)
    assert response.status_code == 200, response.text
    key = response.json()["id"]
    response = server.request("POST", f"workspaces/{key}/activate")
    check_response(response)
    assert response.status_code == 200 and response.json()["active_id"] == key


def redirect_rows(server, raw, path, attempt):
    """Change the *exported* database, after normal validation and before import."""
    path.write_bytes(raw)
    with closing(sqlite3.connect(path)) as conn, conn:
        rows = conn.execute("select key, doc from applications").fetchall()
        assert len(rows) == 2
        for key, doc in rows:
            row = json.loads(doc)
            row["jd_text_path"] = str(server.ann.posting)
            if row["attempts"]:
                row["attempts"][0]["snapshot_dir"] = attempt.snapshot_dir
                row["fill"]["screenshot_path"] = str(server.ann.folder / "tailored.pdf")
            conn.execute("update applications set doc=? where key=?", (json.dumps(row), key))
    return path.read_bytes()


def redirected_export(server, tmp_path, attempt):
    members = export(server)
    bob, ann = server.bob, server.ann
    database = "data/" + db.DB_NAME
    members[database] = redirect_rows(server, members[database], tmp_path / "copy.db", attempt)
    run = f"output/jobs/{bob.run}/"
    record = json.loads(members[run + "run.json"])
    record["report"]["out_path"] = str(ann.folder / "tailored.docx")
    members[run + "run.json"] = json.dumps(record)
    packet = json.loads(members[run + "packet.json"])
    packet["artifacts"]["resume_pdf"] = str(ann.folder / "tailored.pdf")
    for artifact in packet["preparation"]["artifacts"]:
        artifact["path"] = str(ann.folder / artifact["filename"])
    members[run + "packet.json"] = json.dumps(packet)
    settings = json.loads(members["data/settings.json"])
    settings["defaults"]["rewrite_style"] = str(config.MASTER_RESUME_PATH)
    members["data/settings.json"] = json.dumps(settings)
    return members


def test_foreign_files_in_an_imported_profile(server, tmp_path):
    # Our own lookup as Ann can update SQLite's shared-memory file.
    attempt = store.get(server.ann.sent).attempts[0]
    before = snapshot()
    members = redirected_export(server, tmp_path, attempt)
    install(server, members)
    bob = server.bob
    with accounts.acting_as(bob.id):
        # Prove the forged rows were loaded and the validator discarded their paths.
        assert not store.get(bob.app).jd_text_path
        sent = store.get(bob.sent)
        assert not sent.attempts[0].snapshot_dir
        files = sent.attempts[0].files
        assert "tailored.pdf" in files and "fill.json" in files
    downloads = [
        "applications",
        "applications/report.html",
        "applications/export.csv",
        f"applications/{bob.sent}",
        f"applications/{bob.app}",
        f"applications/{bob.app}/pay",
        f"applications/{bob.app}/company-research",
        f"applications/{bob.sent}/submit-evidence",
        f"applications/{bob.sent}/submit-evidence/{STAMP}/after.json",
        f"link/applications/{bob.app}/bundle.zip",
        "link/ready",
        "data/export.zip",
        "diagnostics.zip",
        "applicant-profile",
        "settings",
        "jobs",
        f"jobs/{bob.run}",
    ]
    downloads += [
        f"jobs/{bob.run}/{suffix}"
        for suffix in (
            "preview.pdf",
            "download.pdf",
            "download.docx",
            "cover-letter.md",
            "cover-letter.docx",
            "cover-letter.pdf",
            "cover-letter/preview.pdf",
            "skills.md",
            "expansion.md",
            "packet.json",
        )
    ]
    for path in downloads:
        answer = server.request("GET", path)
        check_response(answer)
        assert answer.status_code == 200, (path, answer.text[:200])
        assert snapshot() == before, path
    for name in files:
        path = f"applications/{bob.sent}/attempts/1/files/{name}"
        answer = server.request("GET", path, params={"download": True})
        check_response(answer)
        assert answer.status_code == 404, name
        assert snapshot() == before, name
    answer = server.request("POST", f"jobs/{bob.run}/packet/rebuild")
    check_response(answer)
    assert snapshot() == before


def test_unsafe_profile_members(server):
    before = snapshot()
    members = export(server)
    for name in (
        "data/../escaped",
        "output/../../escaped",
        r"templates\..\escaped",
        "data/../../../" + server.ann.id + "/escaped",
        str(server.ann.posting),
    ):
        response = upload(server, {**members, name: b"not mine"})
        assert response.status_code == 400 and "unsafe path" in response.text, name
        assert snapshot() == before


class ForeignTranscript(Exception):
    """A read reached the fence even when a route swallowed its exception."""


@pytest.mark.parametrize(("method", "suffix"), [("GET", "packet.json"), ("POST", "packet/rebuild")])
@pytest.mark.xfail(
    strict=True,
    raises=ForeignTranscript,
    reason="packet.build_packet hashes a foreign transcript named in an imported applicant profile",
)
def test_imported_transcript_never_reaches_the_fence(server, method, suffix):
    before = snapshot()
    members = export(server)
    target = str(server.ann.folder / "tailored.pdf")
    profile = json.loads(members["data/applicant_profile.json"])
    profile["transcript_path"] = target
    members["data/applicant_profile.json"] = json.dumps(profile)
    install(server, members)
    assert not server.refusals
    answer = server.request(method, f"jobs/{server.bob.run}/{suffix}")
    assert snapshot() == before
    assert PRIVATE.lower().encode() not in response_bytes(answer)
    if server.refusals:
        # Consume only this particular refusal. Another one still fails teardown.
        person, event, path, stack = server.refusals[0]
        assert (person, event, path) == (server.bob.id, "open", target)
        assert "in build_packet" in stack
        server.refusals.pop(0)
        raise ForeignTranscript(f"{method} {suffix} returned {answer.status_code}: {stack}")
    check_response(answer)


class PreviewError(Exception):
    """Only the handling of a safely rejected tag may be marked xfail."""


@pytest.mark.xfail(
    strict=True,
    raises=PreviewError,
    reason="routes/template.py maps sandbox rejection in template preview to HTTP 500",
)
def test_uploaded_template_cannot_call_python(server, monkeypatch):
    before = snapshot()
    calls = []

    @unsafe
    def probe():
        calls.append(True)
        return "Unexpected"

    # A real Python callable with a harmless observable effect instead of an OS command.
    monkeypatch.setitem(DEFAULT_NAMESPACE, "isolation_probe", probe)
    raw = _docx_bytes(lambda doc: doc.add_paragraph("{{ isolation_probe() }}"))
    members = export(server)
    members["templates/" + config.DEFAULT_TEMPLATE_PATH.name] = raw
    install(server, members)
    response = server.request("GET", "template/preview.pdf")
    assert not calls
    assert not server.refusals and snapshot() == before
    assert PRIVATE.lower().encode() not in response_bytes(response)
    if response.status_code == 500 and "not allowed" in response.text:
        raise PreviewError(response.text)
    check_response(response)
    assert 400 <= response.status_code < 500
