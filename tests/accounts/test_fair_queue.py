"""Whose job a server starts next (`web.jobs`). No worker thread: each test asks the queue."""

import sqlite3
import threading

import pytest

from resume_tailor import accounts
from resume_tailor.accounts import permissions, store
from resume_tailor.web import job_store, jobs, schemas


@pytest.fixture
def queue(on_server, monkeypatch):
    made = jobs.JobQueue()
    monkeypatch.setattr(made, "_ensure_worker", lambda: None)
    monkeypatch.setattr(job_store, "save", lambda job: None)
    permissions.save_server(permissions.ServerSettings(jobs_at_once=3))
    return made


def add(name, jobs_at_once=1):
    person = store.add_person(name).id
    permissions.save(person, permissions.Permissions(jobs_at_once=jobs_at_once))
    return person


def submit(queue, person, *names, priority="user"):
    with accounts.acting_as(person):
        for name in names:
            queue.submit(name, schemas.JobSettings(), priority=priority)


def start(queue):
    """Start the next job as the worker does, and say which one."""
    job_id = queue._next()
    if job_id is None:
        return None
    job = queue._take(job_id)
    return job.jd_text


def end(queue, name):
    job = next(job for job in queue._jobs.values() if job.jd_text == name)
    queue._release(job)


def test_people_take_turns_however_many_jobs_one_has_waiting(queue):
    permissions.save_server(permissions.ServerSettings(jobs_at_once=1))
    bea, cal = add("Bea"), add("Cal")
    submit(queue, bea, "b1", "b2", "b3")
    submit(queue, cal, "c1", "c2")
    order = []
    while (name := start(queue)) is not None:
        order.append(name)
        end(queue, name)
    assert order == ["b1", "c1", "b2", "c2", "b3"]


def test_limits_for_a_person_and_for_the_server(queue):
    bea, cal, dan, eve = add("Bea", 2), add("Cal"), add("Dan"), add("Eve")
    submit(queue, bea, "b1", "b2", "b3")
    submit(queue, cal, "c1", "c2")
    # The one with fewest running goes first, so Cal's comes before Bea's second.
    assert [start(queue) for _ in range(4)] == ["b1", "c1", "b2", None]
    submit(queue, dan, "d1")
    submit(queue, eve, "e1")
    assert start(queue) is None
    end(queue, "b1")
    assert start(queue) == "d1"  # not Bea's third: she still has one running
    end(queue, "c1")
    assert start(queue) == "e1"


def test_a_click_goes_ahead_of_everyones_nightly_jobs(queue):
    permissions.save_server(permissions.ServerSettings(jobs_at_once=1))
    bea, cal = add("Bea"), add("Cal")
    submit(queue, bea, "b-night", priority="background")
    submit(queue, cal, "c1")
    assert start(queue) == "c1"
    submit(queue, cal, "c2")
    end(queue, "c1")
    assert start(queue) == "c2"
    end(queue, "c2")
    assert start(queue) == "b-night"


def test_a_paused_persons_jobs_wait_and_hold_nobody_up(queue):
    bea, cal = add("Bea"), add("Cal")
    submit(queue, bea, "b1")
    submit(queue, cal, "c1")
    store.set_status(bea, "paused")
    assert [start(queue), start(queue)] == ["c1", None]
    store.set_status(bea, "active")
    assert start(queue) == "b1"


def test_the_place_in_line_counts_only_their_own(queue):
    bea, cal = add("Bea"), add("Cal")
    submit(queue, bea, "b1", "b2")
    with accounts.acting_as(cal):
        _, place = queue.submit("c1", schemas.JobSettings())
        assert place == 1
    with accounts.acting_as(bea):
        mine = [job.job_id for job in queue.iter_jobs()]
        assert [queue.queue_position(job_id) for job_id in mine] == [1, 2]


def test_the_thread_that_starts_jobs_survives_and_looks_again(on_server, monkeypatch):
    """The account list fails once, and an account is resumed from the terminal: nothing
    tells the queue either time."""
    made, started = jobs.JobQueue(), threading.Event()
    monkeypatch.setattr(jobs, "_LOOK_AGAIN_S", 0.02)
    monkeypatch.setattr(job_store, "save", lambda job: None)
    monkeypatch.setattr(made, "_run_job", lambda job: (made._release(job), started.set()))
    people, failed = store.people, threading.Event()

    def busy():
        if not failed.is_set():
            failed.set()
            raise sqlite3.OperationalError("database is locked")
        return people()

    monkeypatch.setattr(store, "people", busy)
    bea = add("Bea")
    store.set_status(bea, "paused")
    submit(made, bea, "b1")
    assert failed.wait(5) and not started.wait(0.2)
    store.set_status(bea, "active")
    assert started.wait(5)
    made.stop()
