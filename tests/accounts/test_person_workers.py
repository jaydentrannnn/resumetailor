"""Work that outlives a request. Same profile and row IDs, different owners.

Run timers from a thread with no person. Fail Ann's work and check Bob's persisted
result as well as the identity at the point of the expensive call.
"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from resume_tailor import accounts, config, workspace
from resume_tailor.apply.funnel import (
    cover_on_demand,
    daily,
    mail_imap,
    mail_inbox,
    mail_store,
    mail_sync,
    operations,
    packet_models,
    scheduler,
    store,
    store_models,
)
from resume_tailor.content import data
from resume_tailor.infra import housekeeping
from resume_tailor.pipeline import tag_infer
from resume_tailor.web import app as web_app
from resume_tailor.web import (
    job_followups,
    job_outputs,
    job_store,
    job_types,
    jobs,
    schemas,
    skill_refresh,
)
from resume_tailor.web.routes import resume
from tests.accounts.two_people import PRIVATE, REAL_REFRESH
from tests.fixtures import synthetic_resume


@pytest.fixture
def owners(isolated_server):
    ann, bob, _, _ = isolated_server
    return ann.id, bob


def unbound(fn, *args):
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn, *args).result(timeout=10)


def one_tick(loop):
    stop = threading.Event()
    stop.set()
    unbound(loop, stop)


def test_restored_jobs_run_in_their_owners_folders(owners, monkeypatch):
    queue = jobs.get_queue()
    ann, bob = owners
    ids = {}
    for owner in owners:
        with accounts.acting_as(owner):
            master = synthetic_resume()
            master.contact.name = owner
            resume._write_master_resume(master)
            job, _ = queue.submit(owner, schemas.JobSettings())
            ids[owner] = job.job_id
            assert [j.job_id for j in queue.iter_jobs()] == [job.job_id]
    with accounts.acting_as(bob):
        assert not queue.get(ids[ann])
        assert queue.cancel(ids[ann]) is None
        assert queue.queue_position(ids[ann]) == 0

    restarted = jobs.JobQueue()
    monkeypatch.setattr(restarted, "_ensure_worker", lambda: None)
    monkeypatch.setattr(jobs, "queue_singleton", restarted)
    unbound(accounts.each_person, web_app._restore_tailoring, "restore")
    assert set(restarted._order) == set(ids.values())
    seen = []

    def execute(job):
        seen.append((config.current_person(), job.jd_text, data.load().contact.name))
        job.out_dir = config.OUTPUT_DIR / "jobs" / job.job_id
        if job.person == ann:
            raise RuntimeError(PRIVATE)

    monkeypatch.setattr(restarted, "_execute_in_context", execute)
    # Dispatch exactly two items, without leaving the permanent dispatcher alive.
    for owner in owners:
        job = restarted._jobs[restarted._order.pop(0)]
        assert job.restored and job.person == owner
        restarted._active += 1
        unbound(restarted._run_job, job)
    assert seen == [(p, p, p) for p in owners]
    for owner in owners:
        with accounts.acting_as(owner):
            folder = config.OUTPUT_DIR / "jobs"
            assert [p.name for p in folder.iterdir()] == [ids[owner]]
            record = json.loads((folder / ids[owner] / "run.json").read_text())
            assert record["status"] == ("failed" if owner == ann else "succeeded")
            assert record["error"] == (PRIVATE if owner == ann else None)
            assert not job_store.load_all()
            assert not restarted.busy()


def test_nightly_tick_and_mail_tick(owners, monkeypatch, caplog):
    ann, bob = owners
    for owner in owners:
        with accounts.acting_as(owner):
            settings = schemas.JobSettings()
            settings.apply.enabled = True
            settings.apply.schedule_time = "00:00"
            workspace.save_settings(settings.model_dump())
            mail_sync.update(
                lambda s, owner=owner: setattr(
                    s, "imap", mail_imap.MailAccount(host="mail.example.invalid", username=owner)
                )
            )
            mail_sync.set_password("mail-" + owner)

    started = []
    finished = threading.Event()
    start = web_app._start_daily_run
    finish = scheduler.finished

    def launch():
        started.append(config.current_person())
        if started[-1] == ann:
            raise RuntimeError(PRIVATE)
        start()

    def done():
        finish()
        finished.set()

    ran = []
    monkeypatch.setattr(web_app, "_scheduler_stop", threading.Event())
    monkeypatch.setattr(web_app, "_start_daily_run", launch)
    monkeypatch.setattr(scheduler, "finished", done)
    monkeypatch.setattr(daily, "run_daily", lambda **kwargs: ran.append(config.current_person()))
    one_tick(web_app._apply_scheduler_loop)
    assert finished.wait(5)
    assert started == list(owners) and ran == [bob] and PRIVATE in caplog.text

    fetched = []

    def fetch(account, password, **kwargs):
        owner = config.current_person()
        fetched.append((owner, account.username, password))
        if owner == ann:
            raise mail_imap.MailError(PRIVATE)
        return [
            mail_inbox.IncomingMail(
                message_id=bob,
                subject="Interview invitation",
                date=date.today().isoformat(),
                body=bob,
            )
        ]

    monkeypatch.setattr(mail_imap, "fetch", fetch)
    one_tick(web_app._mail_sync_loop)
    assert fetched == [(p, p, "mail-" + p) for p in owners]
    for owner in owners:
        with accounts.acting_as(owner):
            assert bool(scheduler.load_state().get("last_finished_at")) == (owner == bob)
            assert mail_sync.load().last_error == (PRIVATE if owner == ann else "")
            assert mail_store.count() == int(owner == bob)
            if owner == bob:
                assert mail_store.get(mail_store.mail_id(bob)).body == bob


def test_housekeeping_continues_after_one_broken_cache(owners, monkeypatch, caplog):
    ann, bob = owners
    for owner in owners:
        with accounts.acting_as(owner):
            config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
            (config.CACHE_DIR / "same").write_text(owner)
    prune = housekeeping.prune_cache

    def clean():
        if config.current_person() == ann:
            raise OSError(PRIVATE)
        return prune(max_bytes=0)

    monkeypatch.setattr(housekeeping, "prune_cache", clean)
    unbound(accounts.each_person, housekeeping.run, "clean-up")
    assert PRIVATE in caplog.text
    assert (config.CACHE_DIR / "same").read_text() == ann
    with accounts.acting_as(bob):
        assert not (config.CACHE_DIR / "same").exists()


def test_prepare_resumes_both_people_for_the_same_posting(owners, monkeypatch):
    ann, bob = owners
    key = "same-posting"
    for owner in owners:
        with accounts.acting_as(owner):
            store.upsert(
                store_models.Application(source_job_id=key, source="t", company=owner, role="IT")
            )
            operations._persist(
                operations.ApplyOperation(
                    operation_id="interrupted",
                    action="prepare",
                    state="running",
                    application_ids=[key],
                    held_ids=[key],
                    total=1,
                )
            )
    seen = []
    jobs_done = {owner: threading.Event() for owner in owners}
    worker = operations._worker
    both = threading.Barrier(2, timeout=5)

    def prepare(application_id, **kwargs):
        owner = config.current_person()
        seen.append((owner, application_id, store.get(application_id).company))
        both.wait()
        if owner == ann:
            raise RuntimeError(PRIVATE)
        return store.patch(key, status="ready", notes=bob)

    def joined(*args):
        try:
            worker(*args)
        finally:
            jobs_done[config.current_person()].set()

    monkeypatch.setattr(daily, "prepare_application", prepare)
    monkeypatch.setattr(operations, "_worker", joined)
    unbound(accounts.each_person, web_app._resume_prepare, "resume")
    assert all(event.wait(10) for event in jobs_done.values())
    assert sorted(seen) == sorted((p, key, p) for p in owners)
    for owner in owners:
        with accounts.acting_as(owner):
            old = operations.get("interrupted")
            assert old.state == "interrupted"
            [fresh] = [op for op in operations.list_recent() if op.restarts == 1]
            assert fresh.failed == int(owner == ann)
            assert fresh.completed == int(owner == bob)
            assert (PRIVATE in fresh.model_dump_json()) == (owner == ann)
            assert store.get(key).notes == (bob if owner == bob else "")


def test_background_cover_letters_and_skill_refresh(owners, monkeypatch):
    ann, bob = owners
    seen = []

    def draft(job_id):
        owner = config.current_person()
        seen.append((owner, data.load().contact.name))
        if owner == ann:
            raise RuntimeError(PRIVATE)
        (config.OUTPUT_DIR / "jobs" / job_id / "cover.pdf").write_text(owner)

    def infer(texts, preferred=()):
        if config.current_person() == ann:
            raise RuntimeError(PRIVATE)
        return {text: [bob] for text in texts}

    monkeypatch.setattr(job_followups, "regenerate_cover_letter", draft)
    monkeypatch.setattr(tag_infer, "infer", infer)
    futures = {}
    key = "1234abcd"
    for owner in owners:
        with accounts.acting_as(owner):
            master = synthetic_resume()
            master.contact.name = owner
            resume._write_master_resume(master)
            REAL_REFRESH(master)
            folder = config.OUTPUT_DIR / "jobs" / key
            job_outputs._persist_run_record(
                job_types.Job(
                    job_id=key,
                    jd_text=owner,
                    settings=schemas.JobSettings(),
                    out_dir=folder,
                    workspace_id=config.active_workspace_id(),
                    status="succeeded",
                )
            )
            futures[owner] = cover_on_demand.start(packet_models.Packet(job_id=key, built_at=""))
    for owner in owners:
        with accounts.acting_as(owner):
            assert futures[owner].result(timeout=10) == (owner == bob)
            assert not cover_on_demand.busy()
            folder = config.OUTPUT_DIR / "jobs" / key
            assert (folder / "packet.json").exists() == (owner == bob)
            assert (folder / "cover.pdf").exists() == (owner == bob)
            assert skill_refresh.wait_idle(config.active_workspace_id(), 10)
            _, error = skill_refresh.status()
            if owner == ann:
                assert PRIVATE in error and not tag_infer.cache_path().exists()
            else:
                assert not error and bob in tag_infer.cache_path().read_text()
                assert (folder / "cover.pdf").read_text() == bob
                assert PRIVATE not in (folder / "packet.json").read_text()
    assert sorted(seen) == sorted((p, p) for p in owners)
