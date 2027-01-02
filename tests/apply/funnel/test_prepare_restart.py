"""`operations.resume_interrupted`: what a restart of the app carries on by itself."""

from __future__ import annotations

import threading

import pytest

from resume_tailor import config
from resume_tailor.apply.funnel import daily, operations, store, store_models
from resume_tailor.web import job_types
from resume_tailor.web import jobs as jobs_mod
from resume_tailor.web.schemas import ApplyOperationRequest, JobSettings


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APPLICATIONS_OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(operations, "_ACTIVE", {})
    monkeypatch.setattr(operations, "_CONTROLS", {})
    monkeypatch.setattr(
        daily.workspace, "load_settings", lambda *a: {"defaults": JobSettings().model_dump()}
    )
    queue = jobs_mod.JobQueue()
    monkeypatch.setattr(jobs_mod, "get_queue", lambda: queue)
    _rows()
    return queue


def _rows() -> None:
    for name in ("a", "b", "c"):
        store.upsert(store_models.Application(
            source="test", source_job_id=name, company=name, role="Engineer", status="jd_fetched",
        ))


@pytest.fixture
def prepared(monkeypatch):
    """Applications Prepare was called for, with the force flag."""
    calls: list[tuple[str, bool]] = []

    def prepare(source_job_id, *, force_prepare=False, **_kwargs):
        calls.append((source_job_id, force_prepare))
        app = store.get(source_job_id)
        store.set_status(app, "ready")
        return store.upsert(app)

    monkeypatch.setattr(daily, "prepare_application", prepare)
    return calls


def _left_behind(**fields) -> operations.ApplyOperation:
    """An operation the last process was still on."""
    fields = {
        "operation_id": "old", "action": "prepare", "state": "running",
        "application_ids": ["a", "b", "c"], "held_ids": ["b", "c"], **fields,
    }
    operation = operations.ApplyOperation(**fields)
    operations._save({"old": operation})
    return operation


def _finish(resumed: list[operations.ApplyOperation]) -> None:
    for thread in threading.enumerate():
        if thread.name.startswith("apply-prepare-"):
            thread.join(timeout=10)
    assert all(operations.get(operation.operation_id).state == "completed" for operation in resumed)


@pytest.mark.parametrize("force", [False, True])
def test_prepare_carries_on_with_the_postings_it_had_left(prepared, force):
    _left_behind(force_prepare=force)
    resumed = operations.resume_interrupted()
    assert [operation.total for operation in resumed] == [2]
    _finish(resumed)
    assert sorted(prepared) == [("b", force), ("c", force)]
    assert operations.get("old").state == "interrupted"
    assert operations.get(resumed[0].operation_id).restarts == 1


def _take(name: str) -> None:
    _rows()  # this person's: `env` made its own before the server had one
    store.patch(name, status="ready", job_id="run", link=store_models.LinkState(
        run_id="run", taken_at="today"))


def _ask(*names: str, **kwargs) -> operations.ApplyOperation:
    return operations.start(ApplyOperationRequest(
        action="prepare", application_ids=list(names), force_prepare=True,
        model_provider="ollama", model_name="test",
    ), **kwargs)


def test_only_a_resume_asked_for_by_itself_is_made_again_for_the_laptop(on_server, prepared):
    _take("a")
    picked = _ask("a", "b")
    _finish([picked])
    assert picked.excluded == {"a": ["on_laptop"]} and prepared == [("b", True)]
    asked = [_ask("a")]
    _finish(asked)
    asked.append(_ask("a", "b", replace_taken=True))  # the laptop's own request
    _finish(asked)
    assert sorted(prepared) == [("a", True), ("a", True), ("b", True), ("b", True)]


@pytest.mark.parametrize("asked", [True, False])
def test_a_restart_keeps_the_laptops_request(on_server, prepared, asked):
    _take("b")
    _left_behind(replace_taken=asked)
    _finish(operations.resume_interrupted())
    assert sorted(prepared) == [("b", False), ("c", False)][0 if asked else 1:]


def test_a_finished_posting_is_let_go_at_once(prepared):
    """What is still held is on disk as each posting ends, not at the next heartbeat."""
    operation = _left_behind()
    operations._release(operation, "b")
    assert operations._load()["old"].held_ids == ["c"]


@pytest.mark.parametrize("fields", [
    {"state": "paused"},
    {"events": [{"stage": "cancel_requested", "message": "Cancelling…"}]},
    {"state": "interrupted"},
    {"state": "completed", "held_ids": []},
    {"held_ids": []},
    {"restarts": 2},
    {"action": "fill"},
    {"action": "fill", "auto_submit": True},
    {"action": "correct"},
    {"action": "find", "application_ids": [], "held_ids": []},
])
def test_everything_else_waits_for_the_applicant(prepared, monkeypatch, fields):
    monkeypatch.setattr(operations, "start", lambda *a, **k: pytest.fail("started by itself"))
    _left_behind(**fields)
    assert operations.resume_interrupted() == []
    assert prepared == []


def test_a_posting_whose_tailor_job_came_back_is_left_to_it(env, prepared):
    job = job_types.Job(job_id="job-b", jd_text="", settings=JobSettings(), status="queued")
    env._jobs[job.job_id] = job
    app = store.get("b")
    app.job_id = "job-b"
    store.set_status(app, "tailoring")
    store.upsert(app)
    _left_behind()
    resumed = operations.resume_interrupted()
    _finish(resumed)
    assert prepared == [("c", False)]
    assert store.get("b").status == "tailoring"


def test_an_archived_rest_does_not_stop_startup(prepared):
    for name in ("b", "c"):
        app = store.get(name)
        app.archived_at = "2027-01-01T00:00:00+00:00"
        store.upsert(app)
    _left_behind()
    assert operations.resume_interrupted() == []
