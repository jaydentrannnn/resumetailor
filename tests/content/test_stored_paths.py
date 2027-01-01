"""Stored file paths follow a profile whose folders moved."""

from __future__ import annotations

import json

import pytest

from resume_tailor import config, workspace
from resume_tailor.apply.funnel import store, store_models
from resume_tailor.content import data_transfer, stored_paths
from resume_tailor.workspace import bootstrap
from tests.test_workspace import isolated_roots  # noqa: F401 - pytest fixture

OLD = r"C:\Users\me\AppData\Local\ResumeTailorData"


@pytest.fixture
def moved(isolated_roots):  # noqa: F811
    """A profile copied from a Windows laptop: its files are here, its paths are not."""
    bootstrap()
    output = config.OUTPUT_DIR
    there = rf"{OLD}\output\workspaces\old-id"
    for name in ("applications/a/jd.txt", "applications/a/attempts/1/packet.json", "jobs/run1/tailored.pdf"):
        (output / name).parent.mkdir(parents=True, exist_ok=True)
        (output / name).write_text("x", encoding="utf-8")
    (config.DATA_DIR / "documents").mkdir()
    (config.DATA_DIR / "documents" / "transcript.pdf").write_text("x", encoding="utf-8")
    store.upsert(store_models.Application(
        source="s", source_job_id="a", company="Acme", role="Analyst",
        notes=r"see C:\Users\me\Documents\notes.txt",
        jd_text_path=rf"{there}\applications\a\jd.txt",
        fill={"screenshot_path": rf"{there}\applications\a\gone.png"},
        attempts=[store_models.SubmissionAttempt(
            id="1", number=1, submitted_at="", method="manual",
            snapshot_dir=rf"{there}\applications\a\attempts\1",
        )],
    ))
    (output / "jobs/run1/packet.json").write_text(json.dumps({
        "artifacts": {"resume_pdf": rf"{there}\jobs\run1\tailored.pdf"}, "role": "Analyst",
    }), encoding="utf-8")
    (output / "jobs/run1/run.json").write_text("{half", encoding="utf-8")
    config.APPLICANT_PROFILE_PATH.write_text(json.dumps({
        "transcript_path": rf"{OLD}\data\workspaces\old-id\documents\transcript.pdf",
    }), encoding="utf-8")
    return config.active_workspace_id()


def test_every_stored_path_points_at_the_file_here(moved):
    assert stored_paths.rebase(moved) == 4
    row = store.get("a")
    assert row.jd_text_path == str(config.OUTPUT_DIR / "applications" / "a" / "jd.txt")
    assert row.attempts[0].snapshot_dir == str(config.OUTPUT_DIR / "applications/a/attempts/1")
    packet = json.loads((config.OUTPUT_DIR / "jobs/run1/packet.json").read_text("utf-8"))
    assert packet["artifacts"]["resume_pdf"] == str(config.OUTPUT_DIR / "jobs/run1/tailored.pdf")
    profile = json.loads(config.APPLICANT_PROFILE_PATH.read_text("utf-8"))
    assert profile["transcript_path"] == str(config.DATA_DIR / "documents" / "transcript.pdf")


def test_other_text_missing_files_and_sent_copies_are_untouched(moved):
    stored_paths.rebase(moved)
    row = store.get("a")
    assert row.notes == r"see C:\Users\me\Documents\notes.txt"
    assert store_models.FillResult.model_validate(row.fill).screenshot_path.startswith(OLD)
    assert (config.OUTPUT_DIR / "applications/a/attempts/1/packet.json").read_text("utf-8") == "x"
    assert (config.OUTPUT_DIR / "jobs/run1/run.json").read_text("utf-8") == "{half"


def test_a_second_pass_changes_nothing(moved):
    stored_paths.rebase(moved)
    before = store.revision()
    assert stored_paths.rebase(moved) == 0
    assert store.revision() == before


def test_a_path_from_before_profiles_existed(moved):
    store.patch("a", jd_text_path=r"D:\ResumeTailor\output\applications\a\jd.txt")
    stored_paths.rebase(moved)
    assert store.get("a").jd_text_path == str(config.OUTPUT_DIR / "applications/a/jd.txt")


@pytest.mark.parametrize("path", [
    r"C:\x\workspaces\old-id\..\..\secrets.txt", "workspaces/old-id/applications/a/jd.txt",
    r"C:\x\workspaces\old-id", "https://example.com/jobs/run1/tailored.pdf",
])
def test_text_that_is_not_a_stored_path_is_kept(moved, path):
    store.patch("a", jd_text_path=path)
    stored_paths.rebase(moved)
    assert store.get("a").jd_text_path == path


def test_an_imported_profile_uses_its_own_files(moved):
    stored_paths.rebase(moved)
    entry = data_transfer.import_zip(data_transfer.export_zip_bytes(moved))
    own = config.workspace_paths(entry.id)["OUTPUT_DIR"]
    workspace.activate(entry.id)
    assert store.get("a").jd_text_path == str(own / "applications" / "a" / "jd.txt")
