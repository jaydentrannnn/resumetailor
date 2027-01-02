"""Bounded job queue for tailoring runs.

Each job enters a context that captures its workspace paths, calibration, backend
routing, vocabulary, and writing style. PDF conversion is serialized in convert.py.

A server has one queue for everyone. A job carries its person, runs as them, and nobody
else can see, cancel or wait on it: every lookup here answers for the current person only.
The next job there is the one of the person with the fewest running, then of whoever was
last given a turn longest ago, within each person's and the server's limits (`_next`).

Each job writes into `output/jobs/<job_id>/` so successive runs never overwrite each
other's `.docx` / `.pdf`. JD and score caches stay in the shared `config.CACHE_DIR`.
"""

from __future__ import annotations

import logging
import shutil
import threading
import traceback
import uuid
from collections import Counter

from resume_tailor import config
from resume_tailor.accounts import permissions, storage
from resume_tailor.accounts import store as accounts
from resume_tailor.content import data, industries
from resume_tailor.infra import housekeeping, logs, model_queue
from resume_tailor.pipeline import runs
from resume_tailor.pipeline.events import ProgressEvent
from resume_tailor.web.schemas import (
    JobSettings,
    RunMetadata,
)

from . import job_outputs, job_routing, job_store, job_tailor_run, job_types

logger = logging.getLogger(__name__)

_STOPPED = "The app stopped during this run. It starts again with the app."
_GAVE_UP = (
    "The app stopped twice during this run, so it was not started a third time. "
    "Tailor this job again to retry."
)


#: How often a server looks for a job it may start, even when nothing here changed: an
#: account can also be resumed from the terminal (`python -m resume_tailor.accounts`).
_LOOK_AGAIN_S = 15.0


def _context(job: job_types.Job) -> config.RunContext:
    """The paths and vocabulary of the profile the job belongs to."""
    if job.workspace_id is None:
        return config.default_context()
    return config.context_for_workspace(job.workspace_id)


def _mine(job: job_types.Job) -> bool:
    return job.person == config.person_or_none()


class JobQueue:
    """Process-wide queue that dispatches up to the configured concurrent jobs.

    Every queued or running job is also a file (`job_store`), so `restore` carries on
    after a restart where the app stopped.
    """

    #: Retained job records are never pruned by time — a long-running server process
    #: (this is a `daemon` background thread with no natural end) would otherwise grow
    #: `_jobs` without bound: every job keeps its full `jd_text` (up to 50k chars),
    #: every progress event (including a full traceback on failure), and its final
    #: report forever. Pruned opportunistically in `submit`, oldest terminal job first,
    #: the same way `template_uploads._prune_upload_cache` runs opportunistically rather
    #: than on a timer.
    _MAX_RETAINED_JOBS = 50

    def __init__(self) -> None:
        """Create an empty queue. The worker thread starts on the first `submit`."""
        self._jobs: dict[str, job_types.Job] = {}
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._active = 0
        self._worker: threading.Thread | None = None
        self._order: list[str] = []  # job ids still waiting, oldest first within a priority
        #: On a server: each person's running jobs, and the number of their latest turn.
        self._running: Counter[str | None] = Counter()
        self._turns: dict[str | None, int] = {}
        self._stopping = threading.Event()

    def submit(
        self,
        jd_text: str,
        settings: JobSettings,
        metadata: RunMetadata | None = None,
        priority: job_types.JobPriority = "user",
    ) -> tuple[job_types.Job, int]:
        """Enqueue a run. Returns `(job, 1-based queue position)`.

        A ``user`` job waits ahead of every ``background`` one (the nightly run's); a
        running job is never interrupted for it. Raises `NotAllowed` when this person's
        storage is full.
        """
        storage.check()
        job_id = uuid.uuid4().hex[:12]
        workspace_id = config.active_workspace_id()
        guidance = job_routing.tailoring_guidance(settings, workspace_id)
        try:
            resume = data.load()  # captured now: an edit saved while it waits stays out
        except Exception:  # noqa: BLE001 - the run reads it again and reports the error
            resume = None
        job = job_types.Job(
            job_id=job_id,
            jd_text=jd_text,
            settings=settings.model_copy(deep=True),
            workspace_id=workspace_id,
            metadata=metadata,
            guidance=guidance,
            resume=resume,
            priority=priority,
        )
        job_store.save(job)  # before it can run, so its end always finds the file to remove
        with self._idle:
            self._enqueue(job)
            self._prune_old_jobs()
        return job, self.queue_position(job_id)

    def _enqueue(self, job: job_types.Job) -> None:
        """Add a waiting job at its place. Caller holds the lock."""
        self._jobs[job.job_id] = job
        place = len(self._order)
        if job.priority == "user":
            place = next(
                (i for i, jid in enumerate(self._order)
                 if self._jobs[jid].priority != "user"),
                place,
            )
        self._order.insert(place, job.job_id)
        self._ensure_worker()
        self._idle.notify_all()

    def restore(self) -> int:
        """Queue again every job the last process left unfinished; returns how many.

        Called once at startup, on a server once for each person, before anything else
        looks for orphaned work. Jobs keep their ID, profile, inputs and order. One that
        had in fact ended only gets its Apply row settled, and one cut short
        `job_store.MAX_ATTEMPTS` times is failed.
        """
        self._stopping.clear()
        waiting: list[job_types.Job] = []
        for job in job_store.load_all():
            try:
                if run := job_store.finished_run(job):
                    job_store.adopt_result(job, run)
                    self._settle(job)
                elif job.attempts >= job_store.MAX_ATTEMPTS:
                    self._give_up(job)
                else:
                    self._update_row(job, reopen=True)
                    waiting.append(job)
            except Exception:  # noqa: BLE001 - one bad job must not block startup
                logger.exception("could not restore tailoring job %s", job.job_id)
        with self._idle:  # all at once, so the first to start is the first in line
            for job in waiting:
                self._enqueue(job)
        return len(waiting)

    def stop(self) -> None:
        """The app is shutting down: start nothing more, and record no failure the
        shutdown itself causes, so those jobs run again at the next start. A normal stop
        is no failed attempt (`job_store.MAX_ATTEMPTS`): only a run that ended the app is."""
        if self._stopping.is_set():
            return
        self._stopping.set()
        with self._lock:
            running = [job for job in self._jobs.values() if job.status == "running"]
        for job in running:
            job.attempts -= 1
            with config.as_person(job.person):
                job_store.save(job)

    def _give_up(self, job: job_types.Job) -> None:
        job.error = _GAVE_UP
        job.emit(ProgressEvent(stage="error", message=_GAVE_UP, detail={}))
        with config.use_context(_context(job)):
            job.out_dir = runs.run_dir(job.job_id)
            job_outputs._persist_run_record(job, "failed")
        job.status = "failed"
        with self._lock:
            self._jobs[job.job_id] = job
        self._settle(job)

    def _settle(self, job: job_types.Job) -> None:
        """A job reached its end: write its packet, finish the Apply row of a restored
        one (the thread that waited for it is gone), and drop its file."""
        if job.status == "succeeded":
            try:
                from resume_tailor.apply.funnel import packet as apply_packet

                with config.use_context(_context(job)):
                    apply_packet.write_packet(job.job_id)
            except Exception as exc:  # noqa: BLE001 - never fail a finished run
                job.emit(
                    ProgressEvent(
                        stage="packet", message=f"Packet build failed: {exc}", detail={}
                    )
                )
        if job.restored:
            try:
                self._update_row(job)
            except Exception:  # noqa: BLE001 - the run itself is done and kept
                logger.exception("could not update the application of job %s", job.job_id)
        job_store.remove(job)

    @staticmethod
    def _update_row(job: job_types.Job, *, reopen: bool = False) -> None:
        """Show on the Apply row a restored job tailors, if it still does, that the job
        is waiting again (``reopen``) or how it ended."""
        row_id = job.metadata.source_job_id if job.metadata else ""
        if not row_id:
            return
        from resume_tailor.apply.funnel import daily_rows, store

        with config.use_context(_context(job)):
            app = store.get(row_id)
            if (
                app is not None and app.job_id == job.job_id
                and app.status in ("tailoring", "tailor_failed")
            ):
                (daily_rows.reopen_tailoring if reopen else daily_rows.finish_tailoring)(app, job)

    def _prune_old_jobs(self) -> None:
        """Drop the oldest terminal jobs once retained history exceeds
        `_MAX_RETAINED_JOBS`. Never touches a queued/running job. Caller must already
        hold `self._lock`; `self._jobs` is a plain dict, so insertion order (Python
        3.7+) already reflects submission order without a separate tracking list —
        `job_id` is a fresh uuid every call, so no key is ever reinserted out of order.
        """
        mine = {jid: job for jid, job in self._jobs.items() if _mine(job)}
        excess = len(mine) - self._MAX_RETAINED_JOBS
        if excess <= 0:
            return
        terminal_ids = [
            jid for jid, job in mine.items() if job.status in ("succeeded", "failed")
        ]
        for jid in terminal_ids[:excess]:
            del self._jobs[jid]

    def get(self, job_id: str) -> job_types.Job | None:
        """Look up a job by id, or None if it was never submitted."""
        job = self._jobs.get(job_id)
        return job if job is not None and _mine(job) else None

    def iter_jobs(self) -> list[job_types.Job]:
        """Snapshot of every retained in-memory job (for history overlay)."""
        with self._lock:
            return [job for job in self._jobs.values() if _mine(job)]

    def everyones(self) -> list[job_types.Job]:
        """Every waiting and running job, whoever's. For the admin page and for stopping
        one person's work, never for an answer to somebody else."""
        with self._lock:
            return [job for job in self._jobs.values() if job.status in ("queued", "running")]

    def queue_position(self, job_id: str) -> int:
        """1-based position among still-waiting jobs, or 0 if already running/done."""
        with self._lock:
            if self.get(job_id) is None or job_id not in self._order:
                return 0
            return [jid for jid in self._order if _mine(self._jobs[jid])].index(job_id) + 1

    def busy(self) -> bool:
        """True when any job is queued or running (template must not swap mid-run)."""
        with self._lock:
            return any(
                j.status in ("queued", "running") for j in self._jobs.values() if _mine(j)
            )

    def cancel(self, job_id: str) -> job_types.Job | None:
        """Request cancellation of a queued or running job.

        A queued job is cancelled immediately — the worker thread hasn't touched it —
        by pulling it out of `self._order` and marking it terminal directly here. A
        running job only has its `cancel_requested` flag set:
        `_execute` notices it at the next checkpoint between pipeline stages, not
        mid-LLM-call, so the job may keep running briefly after this returns. Returns
        `None` (nothing to cancel) if the job doesn't exist or is already terminal.
        """
        with self._lock:
            job = self.get(job_id)
            if job is None:
                return None
            if job.status == "queued":
                if job_id in self._order:
                    self._order.remove(job_id)
                job.status = "cancelled"
                job.emit(
                    ProgressEvent(
                        stage="cancel", message="Cancelled before it started.", detail={}
                    )
                )
                self._idle.notify_all()
            elif job.status == "running":
                job.cancel_requested.set()
                return job
            else:
                return None
        self._settle(job)  # not under the lock: a restored job's Apply row is written
        return job

    def remove_from_history(self, job_id: str) -> str | None:
        """Delete a finished run's artifacts and drop it from memory.

        Returns ``None`` on success, or a short reason when the run cannot be removed.
        """
        with self._lock:
            job = self.get(job_id)
            if job is not None and job.status in ("queued", "running"):
                return "still active"
            if job is not None:
                del self._jobs[job_id]
                if job_id in self._order:
                    self._order.remove(job_id)

        output_dir = (
            config.workspace_paths(job.workspace_id)["OUTPUT_DIR"]
            if job is not None and job.workspace_id is not None
            else config.OUTPUT_DIR
        )
        try:
            out_dir = runs.run_dir(job_id, output_dir)
        except runs.UnknownRun:
            return "not found"
        if not out_dir.exists():
            return "not found"
        try:
            shutil.rmtree(out_dir)
        except OSError as exc:
            return str(exc)
        return None

    def _ensure_worker(self) -> None:
        """Start the background worker once, on first submit."""
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run_loop, name="job-worker", daemon=True)
        self._worker.start()

    def _run_loop(self) -> None:
        """Dispatch waiting jobs when their requested concurrency has room."""
        while True:
            with self._idle:
                while (job_id := self._next_or_none()) is None:
                    self._idle.wait(_LOOK_AGAIN_S if config.is_server() else None)
                job = self._take(job_id)
                job.status = "running"
                job.emit(
                    ProgressEvent(stage="start", message="Starting tailoring run", detail={})
                )
            threading.Thread(
                target=config.run_in_context(self._run_job),
                args=(job,), name=f"job-{job.job_id}", daemon=True,
            ).start()

    def _take(self, job_id: str) -> job_types.Job:
        """Give a waiting job its slot. Caller holds the lock."""
        self._order.remove(job_id)
        job = self._jobs[job_id]
        self._active += 1
        self._running[job.person] += 1
        self._turns[job.person] = max(self._turns.values(), default=0) + 1
        return job

    def _release(self, job: job_types.Job) -> None:
        with self._idle:
            self._active -= 1
            self._running[job.person] -= 1
            self._idle.notify_all()

    def _next_or_none(self) -> str | None:
        """`_next`, for the one thread that starts everyone's jobs: nothing may end it."""
        try:
            return self._next()
        except Exception:  # noqa: BLE001 - e.g. a busy account list; asked again soon
            logger.exception("could not choose the next job")
            return None

    def _next(self) -> str | None:
        """The waiting job to start now, or None. Caller holds the lock."""
        if not self._order or self._stopping.is_set():
            return None
        if config.is_server():
            return self._next_in_turn()
        first = self._jobs[self._order[0]]
        return first.job_id if self._active < first.settings.max_concurrent_jobs else None

    def _next_in_turn(self) -> str | None:
        """Somebody waiting for their own click comes before anyone's nightly job. Then the
        fewest running, then the longest since their last turn. A paused person's jobs wait."""
        if self._active >= permissions.server().jobs_at_once:
            return None
        active = {person.id for person in accounts.people() if person.active}
        first: dict[str | None, job_types.Job] = {}
        for job_id in self._order:
            first.setdefault(self._jobs[job_id].person, self._jobs[job_id])
        ready = [
            job for person, job in first.items()
            if person in active
            and self._running[person] < permissions.of(person).jobs_at_once
        ]
        if not ready:
            return None
        return min(ready, key=lambda job: (
            job.priority != "user", self._running[job.person], self._turns.get(job.person, 0),
        )).job_id

    def look_again(self) -> None:
        """A limit changed or somebody was resumed: see whether a waiting job may start."""
        with self._idle:
            self._idle.notify_all()

    def _run_job(self, job: job_types.Job) -> None:
        """Finish one dispatched job, as the person who asked for it, and release its
        queue slot."""
        with config.as_person(job.person):
            self._run_to_end(job)

    def _run_to_end(self, job: job_types.Job) -> None:
        try:
            job.attempts += 1
            job_store.save(job)
            try:
                logs.call_in_context(job.job_id, self._execute, job)
                job_outputs._persist_run_record(job, "succeeded")
                job.status = "succeeded"
            except job_types.JobCancelled:
                job.emit(ProgressEvent(stage="cancel", message="Run cancelled.", detail={}))
                job_outputs._persist_run_record(job, "cancelled")
                job.status = "cancelled"
            except BaseException as exc:  # noqa: BLE001 - surface any failure to the UI
                if self._stopping.is_set():
                    # The interpreter is going away under the run (no new threads, no
                    # network). Not its own failure: the file stays and it runs again.
                    job.error = _STOPPED
                    job.status = "failed"
                    return
                # `Exception` alone left a `SystemExit`/`KeyboardInterrupt`/
                # `RecursionError`-flavoured failure with the job frozen at "running"
                # forever: `busy()` scans for exactly that status, so every mutating
                # route (template upload, workspace switch, library writes) would 409
                # permanently until the process restarted, with no way to clear it.
                # Marking the job failed before re-raising un-wedges `busy()`
                # immediately; re-raising still lets the worker thread die for a
                # genuine `BaseException`, but `_ensure_worker` already respawns on
                # the next `submit()` since it checks `is_alive()`.
                job.error = str(exc)
                job.emit(
                    ProgressEvent(
                        stage="error",
                        message=str(exc),
                        detail={"traceback": traceback.format_exc()},
                    )
                )
                try:
                    job_outputs._persist_run_record(job, "failed")
                finally:
                    job.status = "failed"
                if not isinstance(exc, Exception):
                    self._settle(job)
                    raise
            self._settle(job)
            with config.use_context(_context(job)):
                housekeeping.run()
        finally:
            self._release(job)

    def _execute(self, job: job_types.Job) -> None:
        """Run one job in its workspace context."""
        with config.use_context(_context(job)), model_queue.observe(job.emit, job.check_cancelled):
            industries.bind(job.guidance)
            self._execute_in_context(job)

    def _execute_in_context(self, job: job_types.Job) -> None:
        """Run one job end-to-end. Mutates `job` with events and a final report."""
        job_tailor_run._TailorJobRun(job).run()


#: Process-wide queue, shared by everyone on a server.
queue_singleton = JobQueue()


def get_queue() -> JobQueue:
    """Return the process-wide job queue."""
    return queue_singleton
