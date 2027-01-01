"""A fake home server at the HTTP boundary, with real SQLite rows and job folders."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import secrets
import stat
import threading
from dataclasses import replace
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from resume_tailor import config
from resume_tailor.apply.answers import profile
from resume_tailor.apply.funnel import daily_rows, mail_sync, operations, packet, scheduler, store
from resume_tailor.apply.funnel.store_models import Application, LinkState
from resume_tailor.infra import server_lock
from resume_tailor.link import client_side as laptop
from resume_tailor.link import models, settings
from resume_tailor.link.remote import Problem
from resume_tailor.pipeline import runs
from resume_tailor.web.app import app
from resume_tailor.web.schemas import ApplyOperationRequest
from tests.fixtures import synthetic_resume


def posting(**kwargs):
    return Application(
        source="extension", source_job_id="local", company="Example", role="Engineer", **kwargs
    )


def bundle(extra="", *, wrong=False, unlisted=False, symlink=False, size=12):
    data = io.BytesIO()
    files = {
        "jd.txt": b"The job description",
        "run/run.json": b'{"job_id":"run-1","report":{"coverage_total":4,"coverage_matched":3}}',
        "run/resume.pdf": b"x" * size,
    }
    if extra:
        files[extra] = b"bad"
    hashes = {name: hashlib.sha256(value).hexdigest() for name, value in files.items()}
    if wrong:
        hashes["jd.txt"] = "0" * 64
    if unlisted:
        del hashes["run/resume.pdf"]
    manifest = models.BundleManifest(
        server_id="remote",
        run_id="run-1",
        files=hashes,
        row={
            "source": "list",
            "source_job_id": "remote",
            "canonical_key": "same",
            "company": "Example",
            "role": "Engineer",
            "status": "submitted",
            "notes": "must not travel",
            "jd_text_path": "not-local",
        },
    )
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as out:
        out.writestr("manifest.json", manifest.model_dump_json())
        for name, value in files.items():
            if symlink and name == extra:
                info = ZipInfo(name)
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                out.writestr(info, value)
            else:
                out.writestr(name, value)
    return data.getvalue()


class Home:
    def __init__(self):
        self.connection = settings.Connection(
            "https://home.example", *(secrets.token_hex(16) for _ in range(3))
        )
        self.code = settings.make_code(self.connection)
        self.requests = []
        self.status = "tailoring"
        self.failure = None
        self.lose = ""
        self.problem = ""
        self.bundle = None
        self.applied = {}

    def __call__(self, request):
        path = request.url.path.removeprefix("/api/link/")
        body = json.loads(request.content) if request.content else {}
        self.requests.append((path, body))
        if not all(request.headers.get(k) == v for k, v in self.connection.headers().items()):
            return httpx.Response(401)
        if self.failure == "offline":
            raise httpx.ConnectError(self.connection.token)
        if self.failure:
            return self.failure
        if path == "status":
            return httpx.Response(
                200,
                json=models.LinkStatus(
                    workspace_label="Home", waiting=int(bool(self.bundle))
                ).model_dump(),
            )
        if path == "postings":
            postings = models.PostingsRequest.model_validate(body).postings
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"laptop_id": p.laptop_id, "server_id": "remote", "status": self.status}
                        for p in postings
                    ]
                },
            )
        if path == "results":
            for result in models.ResultsRequest.model_validate(body).results:
                for change in result.changes:
                    self.applied.setdefault(change.change_id, change.status)
        if path == self.lose:
            self.lose = ""
            raise httpx.ReadError(self.connection.access_secret)
        if path in {"check", "results"}:
            return httpx.Response(
                200,
                json={
                    "rows": [{"server_id": "remote", "status": self.status, "error": self.problem}]
                },
            )
        if path == "ready":
            return httpx.Response(
                200,
                json={
                    "applications": [
                        {"server_id": "remote", "run_id": "run-1", "canonical_key": "same"}
                    ]
                    if self.bundle
                    else []
                },
            )
        if path == "applications/remote/bundle.zip":
            return httpx.Response(200, content=self.bundle)
        if path == "applications/remote/taken":
            assert body == {"run_id": "run-1"}
            self.bundle = None
            return httpx.Response(204)
        raise AssertionError(path)


@pytest.fixture
def home(monkeypatch, tmp_path):
    test = Home()
    real = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(test), **kw)
    )
    monkeypatch.setattr(server_lock, "claim", lambda: True)
    monkeypatch.setattr(laptop, "_state", laptop.State())
    monkeypatch.setattr(packet.data, "load", synthetic_resume)
    paths = {
        **config._DEFAULT.paths,
        "OUTPUT_DIR": tmp_path / "output",
        "SETTINGS_PATH": tmp_path / "settings.json",
    }
    monkeypatch.setattr(
        config, "_DEFAULT", replace(config._DEFAULT, paths=paths, workspace_id="mine")
    )
    return test


@pytest.fixture
def linked(home):
    assert laptop.connect(home.code).linked
    home.requests.clear()
    return home


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        ("offline", "unreachable"),
        (httpx.Response(401), "refused"),
        (httpx.Response(403), "refused"),
        (httpx.Response(302, headers={"Location": "https://other.example"}), "refused"),
        (httpx.Response(200, text="<html>Sign in</html>"), "refused"),
        (httpx.Response(200, headers={"content-type": "text/html"}), "refused"),
        (httpx.Response(404), "not_a_server"),
        (httpx.Response(200, json={}), "not_a_server"),
        (httpx.Response(200, json={"workspace_label": "oops"}), "not_a_server"),
        (httpx.Response(200, json={"link_version": 99}), "version"),
    ],
)
def test_failed_connect_saves_nothing(home, failure, kind):
    home.failure = failure
    with pytest.raises(Problem) as exc:
        laptop.connect(home.code)
    assert exc.value.kind == kind
    assert settings.load() is None
    assert home.requests == [("status", {})]


def test_settings_routes_and_secrets(home, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    client = TestClient(app)
    path = "/api/home-server"
    assert not client.get(path).json()["linked"]
    answers = [client.post(path + "/connect", json={"code": [home.code]})]
    assert answers[-1].status_code == 422
    answers.append(client.post(path + "/connect", json={"code": home.code}))
    assert answers[-1].json()["server_profile"] == "Home"
    assert settings.active().workspace_id == "mine"
    store.upsert(posting())
    home.problem = home.connection.token
    answers.append(client.post(path + "/sync"))
    assert answers[-1].json()["last_sync"]
    home.failure = "offline"
    answers.append(client.post(path + "/sync"))
    assert answers[-1].json()["problem"] == "unreachable"
    answers.append(client.get(path))
    assert answers[-1].json()["applications"] == 1
    for value in [home.code, *home.connection.headers().values()]:
        assert value not in caplog.text + "".join(a.text for a in answers)
        assert value not in store.get("local").model_dump_json()
    with monkeypatch.context() as m:
        m.setattr(config, "_DEFAULT", replace(config._DEFAULT, workspace_id="other"))
        assert not client.get(path).json()["linked"]
        assert not laptop.sync_once().linked
        assert not client.delete(path).json()["linked"]
    assert settings.linked()
    assert not client.delete(path).json()["linked"]
    assert store.get("local") and not settings.load()
    monkeypatch.setenv("RESUME_TAILOR_ROLE", "server")
    for method, suffix in [("GET", ""), ("DELETE", ""), ("POST", "/connect"), ("POST", "/sync")]:
        assert client.request(method, path + suffix).status_code == 404


def test_offline_replay_undo_and_order(linked):
    row = posting(link=LinkState(server_id="remote"))
    store.set_status(row, "ready")
    store.set_status(row, "submitted")
    store.upsert(row)
    linked.status = "skipped"
    linked.failure = "offline"
    assert laptop.sync_once().pending_changes == 2
    linked.failure = None
    linked.lose = "results"
    assert laptop.sync_once().pending_changes == 2
    assert not laptop.sync_once().pending_changes
    sends = [b for path, b in linked.requests if path == "results"]
    assert len(sends) == 2 and sends[0] == sends[1]
    assert len(linked.applied) == 2
    assert store.get("local").status == "submitted"
    row = store.get("local")
    assert store.undo_terminal(row, "Undo submitted")
    row.archived_at = None
    store.upsert(row)
    linked.status = "ready"
    linked.requests.clear()
    assert not laptop.sync_once().problem
    assert list(linked.applied.values()) == ["ready", "submitted", "ready"]
    assert [p for p, _ in linked.requests] == ["status", "results", "check", "ready"]


def test_capture_stub_waits_then_upload_and_close(linked):
    row = posting(capture_stub=True, notes="private")
    store.upsert(row)
    laptop.sync_once()
    assert not store.get("local").link
    row.capture_stub = False
    daily_rows.save_jd(row, "Saved text", None)
    store.upsert(row)
    linked.problem = "Check the posting"
    laptop.sync_once()
    sent = next(b["postings"][0] for p, b in linked.requests if p == "postings")
    assert set(sent["row"]) == set(models.ROW_FIELDS)
    assert sent["jd_text"] == "Saved text" and not sent["prepare"]
    row = store.get("local")
    assert row.link.other_status == "tailoring" and row.link.problem == linked.problem
    linked.status = "screened_out"
    laptop.sync_once()
    assert store.get("local").status == "screened_out"


@pytest.mark.parametrize(
    "status",
    ["awaiting_review", "fill_failed", "filling", "submitted", "skipped", "archived", "busy"],
)
def test_protected_row_is_never_replaced(linked, status, monkeypatch):
    row = posting(canonical_key="same", job_id="old")
    if status == "busy":
        monkeypatch.setattr(operations, "row_busy", lambda _: True)
    elif status == "archived":
        row.archived_at = "today"
    else:
        row.status = status
    store.upsert(row)
    linked.bundle = bundle()
    assert not laptop.sync_once().problem
    assert store.get("local").job_id == "old"
    assert not any("applications/" in p for p, _ in linked.requests)


def test_crash_before_row_and_lost_taken_answer(linked, monkeypatch):
    linked.bundle = bundle()
    profile.save_profile(profile.ApplicantProfile(first_name="Local"))
    run = runs.run_dir("run-1")
    with monkeypatch.context() as m:

        def crash(row):
            raise OSError("power cut")

        m.setattr(store, "upsert", crash)
        assert laptop.sync_once().problem == "error"
    assert not store.get("remote") and (run / "run.json").is_file()
    linked.lose = "applications/remote/taken"
    assert laptop.sync_once().problem == "unreachable"
    row = store.get("remote")
    assert row.status == "ready" and row.job_id == row.link.run_id == "run-1"
    assert not row.notes and Path(row.jd_text_path).read_text() == "The job description"
    assert "Local" in (run / "packet.json").read_text(encoding="utf-8")
    linked.requests.clear()
    assert not laptop.sync_once().problem
    assert not linked.bundle
    assert all("bundle.zip" not in path for path, _ in linked.requests)


@pytest.mark.parametrize(
    "name",
    [
        "/absolute",
        "run/../bad",
        r"run/a\b",
        "run/C:/bad",
        "run/NUL.txt",
        "run/aux",
        "run/a.",
        "run/a ",
        "run/packet.json",
        "run//nested",
        "other/file",
    ],
)
def test_bad_name(linked, name):
    linked.bundle = bundle(name)
    assert laptop.sync_once().problem == "error"
    assert not runs.run_dir("run-1").exists() and not store.get("remote")


@pytest.mark.parametrize("bad", ["link", "hash", "unlisted", "short", "size", "count", "wire"])
def test_bad_zip(linked, bad, monkeypatch):
    linked.bundle = bundle(
        "run/link",
        symlink=bad == "link",
        wrong=bad == "hash",
        unlisted=bad == "unlisted",
        size=100_000,
    )
    if bad == "short":
        linked.bundle = linked.bundle[:-10]
    if bad in {"size", "wire"}:
        monkeypatch.setattr(models, "MAX_BUNDLE_BYTES", 3000 if bad == "size" else 500)
    if bad == "count":
        monkeypatch.setattr(models, "MAX_BUNDLE_FILES", 4)
    assert laptop.sync_once().problem == "error"
    assert not runs.run_dir("run-1").exists() and not store.get("remote")


def test_linked_prepare_and_manual_checks(linked, monkeypatch):
    row = posting()
    store.upsert(row)
    request = ApplyOperationRequest(
        action="prepare",
        application_ids=["local"],
        force_prepare=True,
        model_provider="ollama",
        model_name="test",
    )
    linked.failure = "offline"
    with pytest.raises(Problem, match="reach"):
        operations.start(request)
    assert store.get("local").model_dump() == row.model_dump()
    linked.failure = None
    op = operations.start(request)
    assert op.state == "completed" and op.message == "Sent 1 to your home server."
    assert op.stage == "home_server"
    from resume_tailor.web.routes import extension

    assert extension.prepare("local").message == op.message
    with pytest.raises(RuntimeError, match="home server"):
        operations.start(request.model_copy(update={"action": "find"}))
    assert store.get("local").link.requested_at
    sent = linked.requests[-1][1]["postings"][0]
    assert sent["prepare"]
    assert any(
        b["postings"][0]["force"]
        for p, b in linked.requests
        if p == "postings" and b["postings"][0]["prepare"]
    )
    assert not operations.active()
    client = TestClient(app)
    for url in ["/api/applications/daily-run", "/api/mail/account/check"]:
        reply = client.post(url)
        assert reply.status_code == 409 and "home server" in reply.json()["detail"]
    calls = []
    monkeypatch.setattr(mail_sync, "due", lambda *_: True)
    monkeypatch.setattr(mail_sync, "run", lambda: calls.append("mail"))
    monkeypatch.setattr(scheduler, "load_state", dict)
    monkeypatch.setattr(scheduler, "_save_state", lambda **_: None)

    def tick():
        mail_sync.tick()
        scheduler.tick(
            enabled=True,
            schedule_time="00:00",
            busy=lambda: False,
            start=lambda: calls.append("nightly"),
        )

    tick()
    assert not calls
    laptop.disconnect()
    tick()
    assert calls == ["mail", "nightly"]
    monkeypatch.setattr(threading.Thread, "start", lambda _: calls.append("local"))
    local = operations.start(request)
    assert local.state == "queued" and calls[-1] == "local"
    operations._unregister(local)


@pytest.mark.parametrize("by", ["server_id", "canonical_key", "source_job_id"])
def test_import_finds_existing_row_and_keeps_local_notes(linked, by):
    row = posting(notes="keep", screen={"passed": True})
    if by == "server_id":
        row.link = LinkState(server_id="remote", requested_at="today")
    elif by == "canonical_key":
        row.canonical_key = "same"
    else:
        row.source_job_id = "remote"
    store.upsert(row)
    linked.bundle = bundle()
    assert not laptop.sync_once().problem
    assert len(store.rows_view()) == 1
    saved = store.get(row.source_job_id)
    assert saved.notes == "keep" and saved.link.server_id == "remote"
    assert saved.screen.coverage_matched == 3 and saved.screen.coverage_total == 4
    assert not saved.link.requested_at


def test_closing_and_remote_submission_win(linked):
    store.upsert(posting(status="ready", link=LinkState(server_id="remote")))
    linked.status = "rejected"
    laptop.sync_once()
    row = store.get("local")
    assert row.status == "rejected" and row.archived_at
    store.set_status(row, "skipped")
    store.upsert(row)
    linked.status = "submitted"
    laptop.sync_once()
    assert store.get("local").status == "submitted"


def test_no_sync_when_another_process_owns_the_lock(linked, monkeypatch):
    monkeypatch.setattr(server_lock, "claim", lambda: False)
    with pytest.raises(Problem):
        laptop.sync_once()
    assert not linked.requests


def test_unlinked_start_is_free_and_connection_starts_one_worker(home, monkeypatch):
    done = threading.Event()
    calls = []
    real = laptop.sync_once

    def sync():
        calls.append(threading.current_thread())
        view = real()
        done.set()
        return view

    monkeypatch.setattr(laptop, "sync_once", sync)
    monkeypatch.setattr(laptop, "_worker", None)
    laptop.start()
    try:
        assert laptop._worker is None
        laptop.connect(home.code)
        assert done.wait(5)
        done.clear()
        laptop.start()
        assert done.wait(5)
        assert len(set(calls)) == 1
    finally:
        laptop.stop()
    assert not laptop._worker.is_alive()


def test_worker_backs_off_and_recovers(linked, monkeypatch):
    delays = []

    def wait(delay):
        delays.append(delay)
        if len(delays) == 3:
            linked.failure = None
        if len(delays) == 4:
            laptop._running = False

    monkeypatch.setattr(laptop, "_running", True)
    monkeypatch.setattr(laptop._wake, "wait", wait)
    linked.failure = "offline"
    laptop._loop()
    assert delays == [60, 120, 240, 60]
    assert not laptop.state().problem


def test_held_during_download_and_changed_run_are_left_alone(linked, monkeypatch):
    row = posting(canonical_key="same", job_id="old")
    store.upsert(row)
    linked.bundle = bundle()
    with operations.rows_idle(["local"]):
        assert not laptop.sync_once().problem
        assert linked.bundle
    dest = runs.run_dir("run-1")
    dest.mkdir(parents=True)
    (dest / "run.json").write_text("{}")
    assert laptop.sync_once().problem == "error"
    assert (dest / "run.json").read_text() == "{}"
    assert store.get("local").job_id == "old"


def test_long_history_sent_in_order_without_repeating_changes(linked):
    row = posting(link=LinkState(server_id="remote"))
    for i in range(90):
        store.set_status(row, "ready", f"Change {i}")
    store.upsert(row)
    assert not laptop.sync_once().pending_changes
    assert list(linked.applied) == [
        models.change_id(i, "ready", change.at) for i, change in enumerate(row.status_history)
    ]
