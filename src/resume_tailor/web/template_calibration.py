"""A single in-memory page-fit measurement for each person.

The HTTP request starts the work and returns. The measuring thread keeps
`template_ops.LOCK` until the numbers are written, so a template switch cannot
slip in between. State lives only in memory: a restart is idle, never running.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException

from resume_tailor import config
from resume_tailor.document import calibrate
from resume_tailor.infra.per_person import PersonDict, PersonLock

from . import template_info, template_ops
from .jobs import get_queue
from .schemas import CalibrateResponse, CalibrationJob, TemplateBuildResponse

_jobs: PersonDict[str, CalibrationJob] = PersonDict()

#: Held by a short save that runs while a measurement holds the template lock; the
#: measurement gives that lock back only when no such save is under way.
_saving = PersonLock()


def status() -> CalibrationJob:
    """The current person's latest measurement, or idle if none has started."""
    return _jobs.get("latest", CalibrationJob())


def _measure(job: CalibrationJob) -> None:
    """Run calibration for `job`, then release the template lock this thread inherited."""
    try:
        result = calibrate.run(verify_anchors=True)
        config.reload_calibration()
        response = CalibrateResponse(
            ok=True, log=result.log, warnings=list(result.warnings or []),
            calibration=template_info._calibration_info(config.DEFAULT_TEMPLATE_PATH),
        )
        _jobs["latest"] = CalibrationJob(id=job.id, state="done", result=response)
    except Exception as exc:
        _jobs["latest"] = CalibrationJob(
            id=job.id, state="error", error=f"Calibration failed: {exc}"
        )
    finally:
        # threading.Lock can be released by another thread. The request acquired it
        # before changing the template, so no job can start in the handoff.
        with _saving:
            template_ops.LOCK.release()


@contextmanager
def saving() -> Iterator[None]:
    """For a short save that needs the active profile to stay the same: `template_ops.LOCK`,
    but without waiting a minute or more for a measurement. One that is running has the lock,
    and it changes neither the profile nor anything the person edits."""
    while not template_ops.LOCK.acquire(timeout=0.2):
        with _saving:
            if status().state == "running" and template_ops.LOCK.locked():
                yield
                return
    try:
        yield
    finally:
        template_ops.LOCK.release()


class Change:
    """A template-lock hold that may hand the lock to a measuring thread."""

    def __init__(self) -> None:
        """Start with the lock still owned by the request thread."""
        self.handed_off = False

    def start(self) -> CalibrationJob:
        """Start measuring and keep the lock until that thread finishes."""
        job = CalibrationJob(id=uuid.uuid4().hex, state="running")
        _jobs["latest"] = job
        thread = threading.Thread(target=config.carry_person(_measure), args=(job,), daemon=True)
        try:
            thread.start()
        except Exception:
            _jobs.pop("latest", None)
            raise
        self.handed_off = True
        # Stubbed tests finish at once; a real measurement is still running after this.
        thread.join(timeout=0.05)
        latest = status()
        return latest if latest.id == job.id else job

    def installed(self, response: TemplateBuildResponse, tune: bool) -> TemplateBuildResponse:
        """Attach a started measurement to a successful install or activation."""
        if tune:
            job = self.start()
            response.calibration_job = job
            if job.result:
                response.log += "\n\n" + job.result.log
                if job.result.warnings:
                    response.log += "\n" + "\n".join(
                        f"warning: {w}" for w in job.result.warnings
                    )
                if response.info:
                    response.info.calibration = job.result.calibration
            elif job.error:
                response.log = (
                    response.log + f"\n\nCalibration failed (template install kept): {job.error}"
                ).strip()
        return response


def _no_job() -> None:
    if get_queue().busy():
        raise HTTPException(409, "Wait for the tailoring job to finish first.")


@contextmanager
def changing() -> Iterator[Change]:
    """Hold the template lock for an install, activation, or measurement.

    Waits for a preview or a save, which take seconds, and refuses while a measurement
    runs, which takes minutes. The queue is asked before, so nobody waits for nothing,
    and again with the lock held: what it waited for may have been a new job.
    """
    _no_job()
    while not template_ops.LOCK.acquire(timeout=0.2):
        if status().state == "running":
            raise HTTPException(409, "The template is in use. Try again in a moment.")
    change = Change()
    try:
        _no_job()
        yield change
    finally:
        if not change.handed_off:
            template_ops.LOCK.release()
