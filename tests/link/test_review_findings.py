"""What an independent review of the server side found (2027-01-01): a Prepare that stops,
requests in parallel, mail read here, and runs or paths the two computers don't share."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import threading

import pytest

from resume_tailor import config, workspace
from resume_tailor.apply.forms.submit_guard import AUTO_NOTE
from resume_tailor.apply.funnel import (
    attempts,
    daily,
    daily_row_run,
    daily_rows,
    operations,
    outcomes,
    store,
)
from resume_tailor.apply.funnel.daily_row_run import PrepareInterrupted
from resume_tailor.content import stored_paths
from resume_tailor.infra import housekeeping
from resume_tailor.link import models, server_side
from resume_tailor.web.schemas import ApplySettings
from resume_tailor.workspace import bootstrap
from tests.link.test_server_side import (  # noqa: F401 - fixtures and helpers
    KEY,
    _post,
    _posting,
    _row,
    _run,
    _send,
    client,
    prepared,
)
from tests.test_workspace import isolated_roots  # noqa: F401 - pytest fixture


@pytest.fixture
def prepare(monkeypatch):
    """The real `daily.prepare_application`; only the work on the posting is replaced."""
    monkeypatch.setattr(workspace, "load_settings", lambda *_a: {"defaults": {}})
    monkeypatch.setattr(daily.data, "load", lambda *_a: None)
    monkeypatch.setattr(daily, "_resume_skills", lambda *_a: [])

    def run(work, key="a"):
        monkeypatch.setattr(daily_row_run, "_process_one", lambda *_a, **_k: work())
        return daily.prepare_application(key, settings=ApplySettings(), force_prepare=True)

    return run


def _sha(job_id: str) -> str:
    return hashlib.sha256(f"%PDF {job_id}".encode()).hexdigest()


# --- 1. A Prepare that stops puts the row back -------------------------------------------


def test_a_stopped_prepare_keeps_what_the_laptop_sent(client, prepare):  # noqa: F811
    _run("run1")
    _row()

    def work():
        _send(client, ("submitted", AUTO_NOTE))  # revokes the Prepare, which then stops
        raise PrepareInterrupted

    with pytest.raises(PrepareInterrupted):
        prepare(work)
    app = store.get("a")
    assert app.status == "submitted"
    assert len(app.attempts) == 1, "the record of what was sent is gone"
    assert app.link and app.link.received, "the laptop's changes are forgotten"


def test_a_failed_forced_prepare_is_not_started_again_and_again(client, prepare, monkeypatch):  # noqa: F811
    _run("run1")
    _row()
    started, working, go_on = [], threading.Event(), threading.Event()
    threads: list[threading.Thread] = []

    def work():
        working.set()
        assert go_on.wait(10)
        raise RuntimeError("the model is not available")

    def prepare_quietly():
        with pytest.raises(RuntimeError):
            prepare(work)

    def start(request, **_):  # as `operations.start`: the work begins on another thread
        started.append(request.application_ids)
        threads.append(threading.Thread(target=config.carry_person(prepare_quietly)))
        threads[-1].start()
        assert working.wait(10)

    monkeypatch.setattr(operations, "start", start)
    _post(client, _posting(row={"canonical_key": "greenhouse:acme:a"}, prepare=True, force=True))
    go_on.set()
    threads[0].join(10)
    assert store.get("a").status == "ready"
    assert store.get("a").link.wanted == ""
    server_side.start_wanted()  # the scheduler's next call
    for thread in threads:
        thread.join(10)
    assert len(started) == 1


# --- 2. The same postings twice in parallel ----------------------------------------------


def test_a_posting_sent_twice_in_parallel_never_resets_the_row(client, prepared, monkeypatch):  # noqa: F811
    _run("run1")
    posting = models.PostingUp.model_validate(_posting(prepare=True))
    real, calls = server_side._find, []

    def find(sent):
        found = real(sent)
        calls.append(found)
        if len(calls) == 1:  # the laptop's second request finishes, and so does its Prepare
            server_side.receive_postings([posting])

            def ready(app):
                app.job_id = "run1"
                store.set_status(app, "ready")

            store.update(KEY, ready)
        return found

    monkeypatch.setattr(server_side, "_find", find)
    server_side.receive_postings([posting])
    app = store.get(KEY)
    assert (app.status, app.job_id) == ("ready", "run1")


# --- 3. Undoing on the laptop what the server learned by itself --------------------------


def test_undoing_a_mark_does_not_undo_the_servers_own(client):  # noqa: F811
    _run("run1")
    _row()
    store.update("a", lambda row: store.set_status(
        row, "submitted", note="Confirmed by email: We got your application"))
    _send(client, ("submitted", "sent"))
    _send(client, ("ready", "undone"), first=1)
    app = store.get("a")
    assert app.status == "submitted" and attempts.latest(app) is not None


@pytest.mark.parametrize("change", ["ready", "skipped"])
def test_an_answer_read_from_mail_outranks_a_correction(client, change):  # noqa: F811
    """A mail answer is an outcome event; the row's status stays ``submitted``."""
    _run("run1")
    _row()
    _send(client, ("submitted", "sent"))
    store.update("a", lambda row: outcomes.add_event(row, "rejected", source="monitor") and None)
    _send(client, (change, "my mistake"), first=1)
    app = store.get("a")
    assert app.status == "submitted" and attempts.latest(app) is not None


# --- 4. Which run was sent ---------------------------------------------------------------


def test_a_confirmation_never_vouches_for_another_run(client):  # noqa: F811
    """The server marked it sent with its newer run; the laptop really sent run1."""
    _run("run1")
    _run("run2")
    _row(job_id="run2")
    store.update("a", lambda row: store.set_status(row, "submitted", note="Confirmed by email: x"))
    _send(client, ("submitted", AUTO_NOTE), run_id="run1")
    sent = attempts.latest(store.get("a"))
    assert sent.confirmed and sent.files["tailored.pdf"] == _sha("run1")
    assert sent.submitted_at == "2026-12-20T10:00:00+00:00"


def test_a_run_the_laptop_took_is_kept_until_it_is_sent(client):  # noqa: F811
    _run("run1")
    _row()
    client.post("/api/link/applications/a/taken", json={"run_id": "run1"})
    _run("run2")
    store.patch("a", job_id="run2")
    for folder in (config.OUTPUT_DIR / "jobs").iterdir():
        os.utime(folder, (1, 1))
    housekeeping.prune_jobs(keep=0)
    _send(client, ("submitted", "sent"), run_id="run1")
    assert attempts.latest(store.get("a")).files.get("tailored.pdf") == _sha("run1")


# --- 5. "Maybe sent" is not protected from Prepare ---------------------------------------


def test_a_maybe_sent_row_is_not_prepared_later(client, monkeypatch, prepared):  # noqa: F811
    _run("run1")
    _row()
    monkeypatch.setattr(operations, "row_busy", lambda _id: True)
    _post(client, _posting(row={"canonical_key": "greenhouse:acme:a"}, prepare=True, force=True))
    monkeypatch.setattr(operations, "row_busy", lambda _id: False)
    _send(client, ("submit_unconfirmed", AUTO_NOTE))
    server_side.start_wanted()
    assert prepared == []


def test_a_running_prepare_does_not_overwrite_maybe_sent(client, prepare, monkeypatch):  # noqa: F811
    _run("run1")
    _row()
    revoked = []
    monkeypatch.setattr(operations, "revoke", lambda key, _why: revoked.append(key))

    def work():
        app = store.get("a")
        _send(client, ("submit_unconfirmed", AUTO_NOTE))
        if revoked:
            raise PrepareInterrupted
        store.set_status(app, "ready", note="tailored")
        store.upsert(app)

    with contextlib.suppress(PrepareInterrupted):
        prepare(work)
    assert store.get("a").status == "submit_unconfirmed"


# --- 6. Bundle ---------------------------------------------------------------------------


def test_a_rejected_calibration_names_no_folder_of_this_computer(tmp_path):
    file = tmp_path / "data" / "workspaces" / "mine" / "calibration" / "soffice.json"
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps({"chars_per_line": 1, "lines_per_page": 1}), encoding="utf-8")
    why = f"{file} was rejected: chars_per_line=1"  # the text `config` writes
    out = server_side._without_paths(
        json.dumps({"report": {"calibration_rejection": why}}).encode())
    assert str(file.parent) not in json.loads(out)["report"]["calibration_rejection"]


# --- 7. Postings that meet a row the server already has -----------------------------------


def test_prepare_uses_the_description_the_laptop_sent(client, prepared):  # noqa: F811
    """The server could not read this page; the laptop could."""
    _row("uuid", status="needs_browser", job_id=None)
    store.patch("uuid", canonical_key=KEY, jd_text_path=None)
    _post(client, _posting(prepare=True))
    assert daily_rows._captured_jd(store.get(KEY)) is not None


def test_a_board_posting_linked_to_the_employers_page_is_one_row(client, prepared):  # noqa: F811
    _row("uuid", status="discovered", job_id=None)
    store.patch("uuid", canonical_key=KEY)
    _post(client, _posting(row={
        "canonical_key": "linkedin:99", "source_refs": [
            {"source": "extension", "source_job_id": "ext-1"},
            {"source": "extension", "source_job_id": KEY},  # `extension._attach_apply_url`
        ],
    }))
    assert len(store.load_all()) == 1


# --- 8. Stored paths ---------------------------------------------------------------------


def test_a_profile_not_opened_since_the_database_came_is_repaired_too(isolated_roots):  # noqa: F811
    """Its rows are still in ``applications.json``, which is read at the first open."""
    bootstrap()
    jd = config.OUTPUT_DIR / "applications" / "a" / "jd.txt"
    jd.parent.mkdir(parents=True)
    jd.write_text("x", encoding="utf-8")
    config.APPLICATIONS_PATH.write_text(json.dumps({"schema_version": 5, "applications": {"k:a": {
        "source": "s", "source_job_id": "a", "company": "Acme", "role": "Analyst",
        "canonical_key": "k:a",
        "jd_text_path": r"C:\Users\me\output\workspaces\old-id\applications\a\jd.txt",
    }}}), encoding="utf-8")
    stored_paths.rebase(config.active_workspace_id())
    assert store.get("a").jd_text_path == str(jd)


# --- Checked and sound -------------------------------------------------------------------


def test_the_same_results_in_parallel_record_one_submission(client):  # noqa: F811
    from resume_tailor.link import server_results

    _run("run1")
    _row()
    result = models.ResultUp(server_id="a", run_id="run1", changes=[models.StatusUp(
        change_id="0", status="submitted", at="2026-12-20T10:00:00+00:00", note=AUTO_NOTE)])
    receive = config.carry_person(server_results.receive)
    threads = [threading.Thread(target=receive, args=([result],)) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    app = store.get("a")
    assert len(app.attempts) == 1 and len(app.status_history) == 2


def test_a_crash_while_saving_is_repaired_by_sending_again(client, monkeypatch):  # noqa: F811
    _run("run1")
    _row()
    real = store.upsert
    with monkeypatch.context() as patch:
        def crash(app):
            raise OSError("disk full")

        patch.setattr(store, "upsert", crash)
        answer = client.post("/api/link/results", json={"results": [{
            "server_id": "a", "run_id": "run1", "changes": [
                {"change_id": "0", "status": "submitted", "at": "2026-12-20T10:00:00+00:00"}]}]})
        assert answer.json()["rows"] == []
    assert store.upsert is real and store.get("a").status == "ready"
    _send(client, ("submitted", "sent"))
    assert [a.number for a in store.get("a").attempts] == [1]
