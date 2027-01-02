"""The one place a request to a home server gets its person (`web/security.py`)."""

import sqlite3
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from resume_tailor import accounts, config
from resume_tailor.accounts import store
from resume_tailor.web import app as web_app
from resume_tailor.web import job_store, jobs, security
from resume_tailor.web.schemas import JobSettings


@pytest.fixture
def web(on_server):
    """The app with nobody signed in."""
    return TestClient(web_app.app, base_url="http://testserver")


@pytest.fixture
def bob(on_server):
    person = store.add_person("Bob")
    store.accept_notice(person.id)
    return store.get(person.id)


def _open_link(web, person_id):
    return web.get("/", params={"t": store.issue(person_id, "signin")}, follow_redirects=False)


def test_nobody_gets_in_without_a_sign_in(web, on_server, bob, monkeypatch):
    monkeypatch.setenv("RESUME_TAILOR_TOKEN", "the-desktop-token-does-not-count")
    browser, laptop = store.issue(bob.id, "browser"), on_server.headers["X-RT-Token"]
    for headers in (
        {}, {"X-RT-Token": "the-desktop-token-does-not-count"}, {"X-RT-Token": "0" * 64},
        {"X-RT-Token": browser}, {"Cookie": f"rt_session={laptop}"},  # each in its own place
        {"X-RT-Token": "0" * 64, "Cookie": f"rt_session={browser}"}, {"Cookie": "rt_session="},
    ):
        answer = web.get("/api/jobs", headers=headers)
        assert answer.status_code == 401 and answer.json()["error"] == "auth", headers
    assert web.get("/api/health").status_code == 200


def test_a_link_signs_the_browser_in_for_a_month(web, bob):
    answer = _open_link(web, bob.id)
    cookie = answer.headers["set-cookie"]
    assert answer.status_code == 303 and "t=" not in answer.headers["location"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Max-Age=2592000" in cookie
    assert web.get("/api/jobs").status_code == 200
    store.set_status(bob.id, "paused")
    assert web.get("/api/jobs").status_code == 403
    store.set_status(bob.id, "active")
    store.sign_out(bob.id)
    assert web.get("/api/jobs").status_code == 401


def test_a_browser_in_use_stays_signed_in(web, bob, on_server, monkeypatch):
    session = _open_link(web, bob.id).cookies["rt_session"]
    first, second = web.get("/api/jobs"), web.get("/api/jobs")
    assert "set-cookie" not in second.headers  # every ten minutes is enough
    monkeypatch.setattr(store, "_TOUCH_EVERY", timedelta(0))
    for answer in (first, web.get("/api/jobs"), web.get("/api/jobs/unknown")):
        cookie = answer.headers["set-cookie"]
        assert cookie.startswith(f"rt_session={session};") and "Max-Age=2592000" in cookie
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert web.get("/api/jobs", headers={"X-Forwarded-Proto": "https"}).headers[
        "set-cookie"].endswith("; Secure")
    laptop = web.get("/api/jobs", headers=on_server.headers)
    assert laptop.status_code == 200 and "set-cookie" not in laptop.headers


@pytest.mark.parametrize("path", ["/", "/api/health"])
def test_an_upload_from_nobody_is_an_ordinary_refusal(web, path):
    with config.as_person(None):  # the fixture works as Ann, a real request as nobody
        answer = web.post(path, files={"file": ("x.pdf", b"%PDF")})
    assert answer.status_code in (404, 405)


@pytest.mark.parametrize("path", [
    "/api/extension/status", "/api/extension/pair/complete", "/api/extension-pairings",
    "/api/extension-pairings/code", "/api/desktop/title", "/api/vertex/auth", "/docs",
    "/openapi.json",
])
def test_what_a_server_does_not_offer(web, on_server, path):
    for method in ("GET", "POST"):
        assert web.request(method, path, headers=on_server.headers).status_code == 404


def test_each_request_sees_only_its_own_person(web, on_server, bob):
    hers, his = on_server.headers, {"X-RT-Token": store.issue(bob.id, "laptop")}
    config.DATA_ROOT.mkdir(parents=True, exist_ok=True)
    assert web.put("/api/appearance", json={"scale": 1.25}, headers=hers).status_code == 200
    assert web.get("/api/appearance", headers=hers).json()["scale"] == 1.25
    assert web.get("/api/appearance", headers=his).json()["scale"] != 1.25


def test_nothing_on_the_way_may_keep_a_copy(web, on_server):
    """Everyone uses the same addresses, e.g. behind Cloudflare."""
    for path in ("/api/applications", "/api/master-resume", "/api/jobs", "/api/data/export.zip"):
        rule = web.get(path, headers=on_server.headers).headers["cache-control"]
        assert "private" in rule or "no-store" in rule, path


def test_the_desktop_still_uses_its_own_token(monkeypatch):
    monkeypatch.setenv("RESUME_TAILOR_TOKEN", "local")
    web = TestClient(web_app.app)
    assert web.get("/api/jobs").status_code == 401
    assert web.get("/api/jobs", headers={"X-RT-Token": "local"}).status_code == 200
    answer = web.get("/", params={"t": "local"}, follow_redirects=False)
    assert answer.status_code == 303 and "Max-Age" not in answer.headers["set-cookie"]
    assert security.session_token() == "local"


# --- The queue everyone shares ------------------------------------------------------------


@pytest.fixture
def queue(monkeypatch):
    """A queue whose jobs wait: nothing takes them."""
    made = jobs.JobQueue()
    monkeypatch.setattr(made, "_ensure_worker", lambda: None)
    monkeypatch.setattr(jobs, "queue_singleton", made)
    return made


def test_a_job_is_its_owners_alone(queue, on_server, bob):
    mine, _ = queue.submit("A posting", JobSettings())
    assert mine.person == on_server.id and queue.busy()
    with accounts.acting_as(bob.id):
        assert queue.get(mine.job_id) is None and queue.iter_jobs() == []
        assert not queue.busy() and queue.queue_position(mine.job_id) == 0
        assert queue.cancel(mine.job_id) is None
        queue.remove_from_history(mine.job_id)
        theirs, _ = queue.submit("Another posting", JobSettings())
        assert queue.iter_jobs() == [theirs]
    assert queue.get(mine.job_id).status == "queued" and queue.get(theirs.job_id) is None


def test_a_job_runs_as_its_owner(queue, on_server, bob, monkeypatch):
    ran = []
    monkeypatch.setattr(queue, "_run_to_end", lambda job: ran.append(config.current_person()))
    with accounts.acting_as(bob.id):
        theirs, _ = queue.submit("A posting", JobSettings())
    queue._run_job(theirs)
    assert ran == [bob.id] and config.current_person() == on_server.id


def test_a_restart_gives_each_job_back_to_its_owner(on_server, bob, monkeypatch):
    # The real folder; the shared fixture keeps every job in one.
    monkeypatch.setattr(job_store, "folder", lambda _id: config.DATA_DIR / job_store.FOLDER)
    first = jobs.JobQueue()
    monkeypatch.setattr(first, "_ensure_worker", lambda: None)
    owners = {first.submit("Hers", JobSettings())[0].job_id: on_server.id}
    with accounts.acting_as(bob.id):
        owners[first.submit("His", JobSettings())[0].job_id] = bob.id
        assert [job.jd_text for job in job_store.load_all()] == ["His"]
    after = jobs.JobQueue()
    monkeypatch.setattr(after, "_ensure_worker", lambda: None)
    accounts.each_person(after.restore, "restore")
    assert {job.job_id: job.person for job in after._jobs.values()} == owners


def test_the_daily_clean_up_goes_on_after_a_bad_day(on_server, monkeypatch):
    days, cleaned = iter([False, False, True]), []

    def each_person(_step, _what):
        cleaned.append(len(cleaned))
        if len(cleaned) == 1:
            raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(web_app.accounts, "each_person", each_person)
    web_app._clean_up_loop(SimpleNamespace(wait=lambda _seconds: next(days)))
    assert cleaned == [0, 1, 2]


def test_background_loops_work_for_everyone_in_turn(on_server, bob, monkeypatch):
    import threading

    seen = []
    monkeypatch.setattr(
        web_app, "_apply_scheduler_tick", lambda: seen.append(config.current_person())
    )
    monkeypatch.setattr(web_app.server_side, "start_wanted", lambda: None)
    stop = threading.Event()
    stop.set()
    web_app._apply_scheduler_loop(stop)
    assert seen == [on_server.id, bob.id]
