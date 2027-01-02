"""The HTTP request ends before measurement, without losing the template lock."""

import threading
from types import SimpleNamespace

import pytest

from resume_tailor import config
from resume_tailor.document import calibrate
from resume_tailor.infra.per_person import PersonDict
from resume_tailor.web import template_calibration, template_install, template_ops
from tests.web.helpers import _minimal_docx_bytes, _point_templates_at

URL = "/api/template/calibrate"


@pytest.fixture
def blocked(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    people = []

    def measure(*, verify_anchors):
        assert verify_anchors and template_ops.LOCK.locked()
        people.append(config.current_person() if config.is_server() else None)
        entered.set()
        if not release.wait(10):
            raise RuntimeError("Test measurement never released")
        return SimpleNamespace(log="measured", warnings=["check fonts"])

    monkeypatch.setattr(template_calibration, "_jobs", PersonDict())
    monkeypatch.setattr(calibrate, "run", measure)
    monkeypatch.setattr(config, "reload_calibration", lambda: None)
    monkeypatch.setattr(template_install, "_run_build", lambda **kw: (1, "in-process"))
    yield entered, release, people
    release.set()
    assert template_ops.LOCK.acquire(timeout=5)
    template_ops.LOCK.release()


def test_slow_measurement_is_pollable_and_exclusive(client, tmp_path, monkeypatch, blocked):
    c, _ = client
    entered, release, _ = blocked
    folder = _point_templates_at(tmp_path, monkeypatch)
    (folder / "main_template.docx").write_bytes(_minimal_docx_bytes())
    assert c.get(URL).json()["state"] == "idle"
    start = c.post(URL).json()
    assert start["state"] == "running" and entered.wait(2)
    assert c.get(URL).json() == start
    assert c.post(URL).status_code == 409
    assert c.post("/api/template/library/other/activate").status_code == 409
    assert c.post("/api/template/defaults/classic/install").status_code == 409
    release.set()
    with template_ops.LOCK:
        result = c.get(URL).json()
    assert result["state"] == "done" and result["id"] == start["id"]
    assert result["result"]["warnings"] == ["check fonts"]


def test_a_save_does_not_wait_for_the_measurement(client, tmp_path, monkeypatch, blocked):
    c, _ = client
    entered, release, _ = blocked
    folder = _point_templates_at(tmp_path, monkeypatch)
    (folder / "main_template.docx").write_bytes(_minimal_docx_bytes())
    resume = c.get("/api/master-resume").json()
    assert c.post(URL).json()["state"] == "running" and entered.wait(2)
    resume["contact"]["name"] = "Saved Meanwhile"
    assert c.put("/api/master-resume", json=resume).status_code == 200
    assert c.get("/api/master-resume").json()["contact"]["name"] == "Saved Meanwhile"
    assert c.get(URL).json()["state"] == "running" and template_ops.LOCK.locked()
    with template_calibration.saving():  # the lock is not handed on in the middle of a save
        release.set()
        assert not template_ops.LOCK.acquire(timeout=0.3)


def test_a_save_waits_for_any_other_change():
    saved = threading.Event()

    def save():
        with template_calibration.saving():
            saved.set()

    with template_ops.LOCK:
        other = threading.Thread(target=save)
        other.start()
        assert not saved.wait(0.5)
    assert saved.wait(5)
    other.join()
    assert not template_ops.LOCK.locked()


@pytest.mark.parametrize("activate", [False, True])
def test_starter_install_and_activation_return_during_measurement(
    client, tmp_path, monkeypatch, blocked, activate
):
    c, _ = client
    entered, release, _ = blocked
    _point_templates_at(tmp_path, monkeypatch)
    path = "/api/template/defaults/classic/install"
    if activate:
        entry = c.post(path).json()["info"]["active_library_id"]
        path = f"/api/template/library/{entry}/activate"
    response = c.post(path + "?calibrate=true").json()
    assert entered.wait(2) and response["ok"]
    assert response["calibration_job"]["state"] == "running"
    assert response["calibration_job"] == c.get(URL).json()
    assert config.DEFAULT_TEMPLATE_PATH.is_file()
    release.set()


@pytest.mark.parametrize("new_job", [False, True])
def test_a_change_waits_for_a_preview_and_asks_again_about_jobs(
    client, tmp_path, monkeypatch, blocked, new_job
):
    c, _ = client
    _entered, release, _ = blocked
    release.set()
    _point_templates_at(tmp_path, monkeypatch)
    entry = c.post("/api/template/defaults/classic/install").json()["info"]["active_library_id"]
    busy = []
    monkeypatch.setattr(
        template_calibration, "get_queue", lambda: SimpleNamespace(busy=lambda: bool(busy))
    )
    answers = []
    change = threading.Thread(target=lambda: answers.append(
        c.post(f"/api/template/library/{entry}/activate?calibrate=true")
    ))
    with template_ops.LOCK:  # what a preview holds
        change.start()
        change.join(0.6)
        assert not answers
        busy.extend([True] if new_job else [])
    change.join(20)
    assert answers[0].status_code == (409 if new_job else 200)


def test_carries_person_and_restart_clears_state(on_server, blocked, monkeypatch):
    entered, release, people = blocked
    config.DEFAULT_TEMPLATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.DEFAULT_TEMPLATE_PATH.write_bytes(_minimal_docx_bytes())
    job = template_install.calibrate_now()
    assert entered.wait(2) and people == [config.current_person()]
    assert template_calibration.status() == job
    with config.as_person("someone-else"):
        assert template_calibration.status().state == "idle"
        assert not template_ops.LOCK.locked()
    release.set()
    with template_ops.LOCK:
        assert template_calibration.status().state == "done"
    monkeypatch.setattr(template_calibration, "_jobs", PersonDict())
    assert template_calibration.status().state == "idle"


def test_failure_is_reported_and_lock_released(client, tmp_path, monkeypatch):
    c, _ = client
    folder = _point_templates_at(tmp_path, monkeypatch)
    (folder / "main_template.docx").write_bytes(_minimal_docx_bytes())

    def fail(**kwargs):
        raise RuntimeError("No PDF engine")

    monkeypatch.setattr(calibrate, "run", fail)
    c.post(URL)
    with template_ops.LOCK:
        job = c.get(URL).json()
    assert job["state"] == "error" and "No PDF engine" in job["error"]
