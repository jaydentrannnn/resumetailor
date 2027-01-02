"""Tailoring jobs across a restart of the app (`web/job_store.py`, `JobQueue.restore`).

A "restart" here is a second `JobQueue` reading the files the first one left behind. The
first queue never starts its worker, so nothing of it runs on beside the second.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from resume_tailor import config
from resume_tailor.apply.funnel import store, store_models
from resume_tailor.content import data_transfer
from resume_tailor.web import job_store
from resume_tailor.web import jobs as jobs_mod
from resume_tailor.web.jobs import JobQueue
from resume_tailor.web.schemas import JobSettings, RunMetadata
from tests.fixtures import synthetic_resume

# Taken before the suite's `_isolated_job_files` replaces it for every test.
REAL_FOLDER = job_store.folder


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for name in ("DATA", "TEMPLATES", "OUTPUT", "CACHE"):
        monkeypatch.setattr(config, f"{name}_ROOT", tmp_path / name.lower())
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    resume = tmp_path / "master_resume.json"
    resume.write_text(synthetic_resume().model_dump_json(by_alias=True), encoding="utf-8")
    monkeypatch.setattr(config, "MASTER_RESUME_PATH", resume)
    monkeypatch.setattr(jobs_mod.housekeeping, "run", lambda: None)
    return tmp_path


@pytest.fixture
def dead_queue(monkeypatch):
    """The queue of the process that is about to stop."""
    queue = JobQueue()
    monkeypatch.setattr(queue, "_ensure_worker", lambda: None)
    return queue


def _files() -> list[str]:
    return sorted(path.stem for path in job_store.folder(None).glob("*.json"))


def _started(job) -> None:
    """What the worker records as it starts a job."""
    job.attempts += 1
    job_store.save(job)


def _wait(condition, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def _restart(monkeypatch, execute=lambda job: None) -> tuple[JobQueue, int]:
    queue = JobQueue()
    monkeypatch.setattr(queue, "_execute", execute)
    return queue, queue.restore()


def _row(job_id: str, status: str = "tailoring", row_id: str = "row-1") -> store_models.Application:
    return store.upsert(store_models.Application(
        source="simplify", source_job_id=row_id, company="Acme", role="Engineer",
        status=status, job_id=job_id,
    ))


def test_waiting_jobs_come_back_with_their_id_order_and_inputs(dead_queue, monkeypatch):
    settings = JobSettings(model="ollama", max_concurrent_jobs=1, max_pages=1)
    metadata = RunMetadata(company="Acme", role="Engineer", source_job_id="nobody")
    jobs = [dead_queue.submit(f"posting {n}", settings, metadata)[0] for n in range(3)]
    _started(jobs[0])  # it was running; the other two waited
    assert len(_files()) == 3

    ran = []
    queue, count = _restart(monkeypatch, ran.append)
    assert count == 3
    _wait(lambda: not queue.busy())
    _wait(lambda: not _files())
    assert [job.job_id for job in ran] == [job.job_id for job in jobs]
    assert [job.attempts for job in ran] == [2, 1, 1]
    for before, after in zip(jobs, ran, strict=True):
        assert after.status == "succeeded" and after.restored
        assert (after.jd_text, after.created_at) == (before.jd_text, before.created_at)
        assert after.settings == before.settings and after.metadata == before.metadata
        assert after.guidance == before.guidance and after.resume == before.resume


def test_a_finished_job_leaves_nothing_to_restore(monkeypatch):
    def fail(job):
        raise RuntimeError("no model")

    queue = JobQueue()
    monkeypatch.setattr(queue, "_execute", fail)
    job, _ = queue.submit("posting", JobSettings())
    _wait(lambda: job.status == "failed" and not _files())
    assert _restart(monkeypatch)[1] == 0


def test_a_cancelled_job_stays_cancelled(dead_queue, monkeypatch):
    waiting, _ = dead_queue.submit("posting", JobSettings())
    dead_queue.cancel(waiting.job_id)
    assert waiting.status == "cancelled" and _files() == []
    assert _restart(monkeypatch)[1] == 0

    started = threading.Event()

    def until_cancelled(job):
        started.set()
        assert job.cancel_requested.wait(5)
        job.check_cancelled()

    queue = JobQueue()
    monkeypatch.setattr(queue, "_execute", until_cancelled)
    running, _ = queue.submit("posting", JobSettings())
    assert started.wait(5)
    queue.cancel(running.job_id)
    _wait(lambda: running.status == "cancelled" and not _files())


def test_a_job_that_stops_the_app_twice_is_failed_not_started_again(dead_queue, monkeypatch):
    job, _ = dead_queue.submit("posting", JobSettings(), RunMetadata(source_job_id="row-1"))
    _row(job.job_id)
    _started(job)
    _started(job)

    ran = []
    queue, count = _restart(monkeypatch, ran.append)
    assert count == 0 and ran == [] and _files() == []
    assert queue.get(job.job_id).status == "failed"
    record = json.loads((config.OUTPUT_DIR / "jobs" / job.job_id / "run.json").read_text("utf-8"))
    assert record["status"] == "failed" and "stopped twice" in record["error"]
    row = store.get("row-1")
    assert row.status == "tailor_failed" and "stopped twice" in row.error


def test_normal_restarts_are_no_failed_attempts(dead_queue, monkeypatch):
    job, _ = dead_queue.submit("posting", JobSettings())
    hold = threading.Event()
    try:
        for _ in range(job_store.MAX_ATTEMPTS + 1):
            queue, count = _restart(monkeypatch, lambda _job: hold.wait(20))
            assert count == 1
            _wait(lambda queue=queue: queue.get(job.job_id).attempts == 1)
            queue.stop()
            queue.stop()  # said twice, counted once
            assert job_store.load_all()[0].attempts == 0
    finally:
        hold.set()


def test_cancelling_a_restored_job_that_still_waits_settles_its_application(
    dead_queue, monkeypatch
):
    job, _ = dead_queue.submit("posting", JobSettings(), RunMetadata(source_job_id="row-1"))
    _row(job.job_id)
    queue = JobQueue()
    monkeypatch.setattr(queue, "_ensure_worker", lambda: None)  # something else runs first
    assert queue.restore() == 1 and store.get("row-1").status == "tailoring"
    assert queue.cancel(job.job_id).status == "cancelled"
    assert store.get("row-1").status == "tailor_failed" and not _files()
    assert queue.cancel(job.job_id) is None


def test_a_run_that_had_ended_is_not_run_again(dead_queue, monkeypatch):
    """The app stopped between writing run.json and settling the job."""
    job, _ = dead_queue.submit("posting", JobSettings(), RunMetadata(source_job_id="row-1"))
    _row(job.job_id)
    out_dir = config.OUTPUT_DIR / "jobs" / job.job_id
    out_dir.mkdir(parents=True)
    (out_dir / "run.json").write_text(json.dumps({"status": "succeeded"}), encoding="utf-8")

    ran = []
    assert _restart(monkeypatch, ran.append)[1] == 0
    assert ran == [] and _files() == []
    assert store.get("row-1").status == "ready"


@pytest.mark.parametrize(("error", "status"), [(None, "ready"), ("no model", "tailor_failed")])
def test_a_restored_job_finishes_its_application(dead_queue, monkeypatch, error, status):
    job, _ = dead_queue.submit("posting", JobSettings(), RunMetadata(source_job_id="row-1"))
    _row(job.job_id)

    def execute(_job):
        if error:
            raise RuntimeError(error)

    _restart(monkeypatch, execute)
    _wait(lambda: not _files())
    row = store.get("row-1")
    assert (row.status, row.error) == (status, error)


def test_an_application_that_moved_on_is_left_alone(dead_queue, monkeypatch):
    job, _ = dead_queue.submit("posting", JobSettings(), RunMetadata(source_job_id="row-1"))
    _row("a-newer-run")
    _restart(monkeypatch)
    _wait(lambda: not _files())
    row = store.get("row-1")
    assert (row.status, row.job_id) == ("tailoring", "a-newer-run")
    assert job.job_id != row.job_id


def test_a_failure_caused_by_the_shutdown_is_not_recorded(monkeypatch):
    """The interpreter stops giving out threads while a run is going; that run comes back."""
    started, stopped = threading.Event(), threading.Event()

    def dies_with_the_app(_job):
        started.set()
        assert stopped.wait(5)
        raise RuntimeError("cannot schedule new futures after interpreter shutdown")

    queue = JobQueue()
    monkeypatch.setattr(queue, "_execute", dies_with_the_app)
    job, _ = queue.submit("posting", JobSettings(), RunMetadata(source_job_id="row-1"))
    assert started.wait(5)
    queue.stop()
    later, _ = queue.submit("posting two", JobSettings())
    stopped.set()
    _wait(lambda: job.status == "failed")
    _row(job.job_id, status="tailor_failed")  # as the thread waiting for it records it
    assert not (config.OUTPUT_DIR / "jobs" / job.job_id / "run.json").exists()
    assert later.status == "queued"
    assert _files() == sorted([job.job_id, later.job_id])

    hold = threading.Event()
    _queue, count = _restart(monkeypatch, lambda _job: hold.wait(5))
    assert count == 2
    assert store.get("row-1").status == "tailoring"
    hold.set()
    _wait(lambda: not _files())
    assert store.get("row-1").status == "ready"


def test_an_unreadable_file_does_not_block_the_others(dead_queue, monkeypatch, caplog):
    job, _ = dead_queue.submit("posting", JobSettings())
    (job_store.folder(None) / "broken.json").write_text("{", encoding="utf-8")
    (job_store.folder(None) / "old.json").write_text('{"jd_text": "x"}', encoding="utf-8")
    queue, count = _restart(monkeypatch)
    assert count == 1
    _wait(lambda: queue.get(job.job_id).status == "succeeded")
    assert caplog.text.count("unreadable saved tailoring job") == 2


def test_each_profile_gets_its_own_jobs_back(env, monkeypatch):
    monkeypatch.setattr(job_store, "folder", REAL_FOLDER)
    monkeypatch.setattr(config, "DATA_DIR", env / "data")
    queue = JobQueue()
    monkeypatch.setattr(queue, "_ensure_worker", lambda: None)
    expected = {}
    for profile in ("alpha", "beta", "gone"):
        home = config.workspace_paths(profile)["DATA_DIR"]
        home.mkdir(parents=True)
        if profile != "gone":  # a folder left behind by a deleted profile
            (home / "workspace.json").write_text("{}", encoding="utf-8")
        with config.use_context(config.context_for_workspace(profile)):
            job, _ = queue.submit(profile, JobSettings())
        assert (home / "tailor_queue" / f"{job.job_id}.json").is_file()
        expected[profile] = job.job_id

    ran = []
    _queue, count = _restart(monkeypatch, ran.append)
    assert count == 2
    _wait(lambda: len(ran) == 2)
    assert {job.workspace_id: job.job_id for job in ran} == {
        "alpha": expected["alpha"], "beta": expected["beta"],
    }


def test_a_job_someone_started_goes_before_the_nightly_ones(dead_queue, monkeypatch):
    one = JobSettings(max_concurrent_jobs=1)
    nightly = [dead_queue.submit(f"n{n}", one, priority="background")[0] for n in range(2)]
    mine, place = dead_queue.submit("mine", one)
    second, second_place = dead_queue.submit("mine too", one)
    assert (place, second_place) == (1, 2)
    assert [dead_queue.queue_position(job.job_id) for job in nightly] == [3, 4]

    ran = []
    _queue, count = _restart(monkeypatch, lambda job: ran.append(job.job_id))
    assert count == 4
    _wait(lambda: len(ran) == 4)
    assert ran == [mine.job_id, second.job_id, *(job.job_id for job in nightly)]


def test_a_running_nightly_job_is_not_interrupted(monkeypatch):
    started, release, ran = threading.Event(), threading.Event(), []

    def execute(job):
        ran.append(job.jd_text)
        started.set()
        assert release.wait(5)

    queue = JobQueue()
    monkeypatch.setattr(queue, "_execute", execute)
    one = JobSettings(max_concurrent_jobs=1)
    queue.submit("nightly 1", one, priority="background")
    assert started.wait(5)
    queue.submit("nightly 2", one, priority="background")
    queue.submit("mine", one)
    assert ran == ["nightly 1"]
    release.set()
    _wait(lambda: not queue.busy())
    assert ran == ["nightly 1", "mine", "nightly 2"]


def test_an_export_leaves_unfinished_jobs_out_and_an_import_ignores_them(env, monkeypatch):
    import io
    import zipfile

    home = config.workspace_paths("alpha")["DATA_DIR"]
    (home / "tailor_queue").mkdir(parents=True)
    (home / "tailor_queue" / "abc.json").write_text("{}", encoding="utf-8")
    (home / "settings.json").write_text("{}", encoding="utf-8")
    archive = data_transfer.export_zip_bytes("alpha")
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        assert [n for n in zipped.namelist() if n.startswith("data/")] == ["data/settings.json"]

    crafted = io.BytesIO(archive)
    with zipfile.ZipFile(crafted, "a") as zipped:
        zipped.writestr("data/tailor_queue/evil.json", "{}")
    entry = data_transfer.import_zip(crafted.getvalue(), label="Copy")
    imported = config.workspace_paths(entry.id)["DATA_DIR"]
    assert (imported / "settings.json").is_file()
    assert not (imported / "tailor_queue").exists()
