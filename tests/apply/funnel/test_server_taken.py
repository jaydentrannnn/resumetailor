"""A run the laptop took stays intact until a person requests a new one."""

import os

import pytest

from resume_tailor.apply.funnel import (
    daily,
    daily_retry,
    daily_rows,
    operations,
    store,
    store_models,
)
from resume_tailor.document import rerender
from resume_tailor.infra import housekeeping
from resume_tailor.web.schemas import ApplySettings
from tests.apply.funnel.test_apply_daily import apply_paths, stub_pipeline  # noqa: F401


@pytest.fixture
def taken(monkeypatch):
    monkeypatch.setenv("RESUME_TAILOR_ROLE", "server")
    return store.upsert(store_models.Application(
        source="test", source_job_id="one", company="Example", role="Intern", status="needs_browser",
        job_id="original", link=store_models.LinkState(run_id="original", taken_at="today"),
    ))


def test_taken_skipped_by_sweeps_and_restarts(taken, monkeypatch):
    monkeypatch.setattr(daily_retry, "retry_application", lambda *_: pytest.fail("retried"))
    monkeypatch.setattr(daily_rows, "run_coverage", lambda *_: pytest.fail("updated coverage"))
    assert daily_retry.refetch_stuck() == daily.sync_run_coverage() == 0
    assert operations._tailoring_again("one")
    taken.status = "tailoring"
    store.upsert(taken)
    assert daily.recover_orphaned_tailoring() == 0
    taken.job_id = "replacement"
    assert not store.taken(taken)
    taken.job_id = "original"
    monkeypatch.delenv("RESUME_TAILOR_ROLE")
    assert not store.taken(taken)


def test_housekeeping_leaves_taken_folder_intact(taken, tmp_path):
    root = tmp_path / "jobs"
    folder = root / taken.job_id
    folder.mkdir(parents=True)
    (folder / rerender.SNAPSHOT).write_text("{}")
    (folder / rerender.TEMPLATE).write_bytes(b"sample")
    os.utime(folder, (0, 0))
    assert housekeeping.prune_jobs(0, root)["removed"] == 0
    assert housekeeping.dedupe_run_templates(root)["moved"] == 0
    assert (folder / rerender.TEMPLATE).is_file()


def test_nightly_skips_taken_but_manual_prepare_replaces_it(stub_pipeline, apply_paths, monkeypatch):
    monkeypatch.setenv("RESUME_TAILOR_ROLE", "server")
    settings = ApplySettings(enabled=True)
    daily.run_daily(settings=settings)
    app = store.get(stub_pipeline.job_id)
    app.job_id = "original"
    app.link = store_models.LinkState(run_id="original", taken_at="today")
    store.upsert(app)
    monkeypatch.setattr(daily.daily_batch, "_discover_new_rows", lambda *a, **kw: [stub_pipeline])
    assert daily.run_daily(settings=settings).processed == 0
    assert store.get(app.source_job_id) == app
    monkeypatch.setattr(daily.daily_row_run.runs, "closest_run", lambda *a: pytest.fail("reused"))
    prepared = daily.prepare_application(app.source_job_id, settings=settings)
    assert prepared.job_id == "tailor-job-1" and not store.taken(prepared)
