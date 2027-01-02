"""Independent schedules and a single nightly turn for a whole home server."""

import threading
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from resume_tailor import accounts, config
from resume_tailor.accounts import permissions, store
from resume_tailor.apply.funnel import scheduler
from resume_tailor.web import app as web_app


def tick(now, start):
    return scheduler.tick(enabled=True, schedule_time="02:00", busy=lambda: False,
                          start=start, now=lambda: now)


@pytest.mark.parametrize("field", ["nightly", "job_search"])
def test_permission_stops_schedule(on_server, monkeypatch, field):
    monkeypatch.setattr(permissions, "current", lambda: permissions.Permissions(**{field: False}))
    assert tick(datetime(2026, 11, 1, 3), lambda: pytest.fail("started")) == "disabled"
    status = scheduler.status(enabled=True, schedule_time="02:00")
    assert not status["enabled"] and not status["next_run_at"]


def test_no_search_refuses_both_buttons(on_server, monkeypatch):
    monkeypatch.setattr(permissions, "current", lambda: permissions.Permissions(job_search=False))
    web = TestClient(web_app.app, base_url="http://testserver", headers=on_server.headers)
    find = {"action": "find", "model_provider": "ollama", "model_name": "test"}
    for endpoint, body in (("operations", find), ("daily-run", {})):
        response = web.post("/api/applications/" + endpoint, json=body)
        assert response.status_code == 403
        assert "Job search" in response.text
    assert scheduler.load_state() == {}


def test_multiple_nights_failure_and_timeout(on_server, monkeypatch):
    ann = on_server.id
    bob, cam = store.add_person("Bob").id, store.add_person("Cam").id
    monkeypatch.setattr(scheduler, "TURN_SECONDS", 0.2)
    monkeypatch.setattr(scheduler, "_TURN", threading.Lock())
    release = threading.Event()
    cancelled = []
    calls = []

    def run(*, should_cancel, **kwargs):
        owner = config.current_person()
        calls.append(owner)
        if owner == ann:
            raise RuntimeError("Resume missing")
        if owner == bob:
            cancelled.append(should_cancel)
            release.wait(5)

    def start():
        scheduler.supervise(run, threading.Event())

    try:
        day = datetime(2026, 11, 1, 3)
        for i, owner in enumerate((cam, ann, bob)):
            with accounts.acting_as(owner):
                scheduler._save_state(last_started_at=(day + timedelta(minutes=i)).isoformat())
        for night in range(1, 4):
            for i, person in enumerate(scheduler.turns()):
                now = day + timedelta(days=night, minutes=i)
                with accounts.acting_as(person):
                    assert tick(now, start) == "run"
                    assert tick(now, start) == "done"
                    error = scheduler.status(enabled=True, schedule_time="02:00")["last_error"]
                    if person == ann:
                        assert error == "Resume missing"
                    elif person == bob:
                        assert "limit" in error and cancelled[-1]()
                    else:
                        assert error is None
        assert calls == [cam, ann, bob] * 3
    finally:
        release.set()


def test_restart_and_concurrent_run_now(on_server, monkeypatch):
    bob = store.add_person("Bob").id
    monkeypatch.setattr(scheduler, "_TURN", threading.Lock())
    now = datetime.now().replace(hour=4)
    assert tick(now, lambda: None) == "run"
    with accounts.acting_as(bob):
        assert tick(now, lambda: pytest.fail("overlap")) == "busy"
        assert not scheduler.run_now(schedule_time="02:00", busy=lambda: False,
                                     start=lambda: pytest.fail("overlap"))
        assert scheduler.load_state() == {}
    monkeypatch.setattr(scheduler, "_PROCESS", "restarted")
    monkeypatch.setattr(scheduler, "_TURN", threading.Lock())
    assert scheduler.turns() == [on_server.id, bob]
    starts = []

    def start():
        scheduler.supervise(lambda **kw: starts.append(kw["first_try_at"]), threading.Event())

    assert tick(now, start) == "run"
    with accounts.acting_as(bob):
        assert tick(now, start) == "run"
    assert starts == [scheduler.load_state()["first_try_at"], None]
