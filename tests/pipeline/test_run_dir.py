"""`runs.run_dir`: a run ID from a request never leads outside ``<OUTPUT_DIR>/jobs``."""

from __future__ import annotations

import threading

import pytest

from resume_tailor import config
from resume_tailor.pipeline import runs

BAD_IDS = [
    "", ".", "..", "...", " ", "run1 ", "run1.", "../jobs", "..\\jobs", "..\\..", "../..",
    "NUL", "con", "a/b", "a\\b", "\\\\server\\share", "/etc", "C:\\x", "C:x", "C:", "run1:stream", "run\0", "jobs/../..",
]


@pytest.mark.parametrize("job_id", ["run1", "3f2a9c0b1d2e", "cli-Ada Lovelace - Acme", "histdelete01"])
def test_plain_ids_stay_under_jobs(tmp_path, monkeypatch, job_id):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    assert runs.run_dir(job_id) == tmp_path / "jobs" / job_id
    other = tmp_path / "other"
    assert runs.run_dir(job_id, other) == other / "jobs" / job_id


@pytest.mark.parametrize("job_id", BAD_IDS)
def test_an_id_that_is_not_one_folder_name_is_unknown(tmp_path, monkeypatch, job_id):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    with pytest.raises(runs.UnknownRun):
        runs.run_dir(job_id)


def test_a_run_folder_being_created_or_removed_is_still_found(tmp_path, monkeypatch):
    """A page polls a run while its thread creates the folder; that is a known ID."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    folder = tmp_path / "jobs" / "run1"
    folder.parent.mkdir()
    stop = threading.Event()

    def churn() -> None:
        while not stop.is_set():
            folder.mkdir()
            folder.rmdir()

    worker = threading.Thread(target=churn)
    worker.start()
    try:
        for _ in range(3000):
            assert runs.run_dir("run1") == folder
    finally:
        stop.set()
        worker.join()
