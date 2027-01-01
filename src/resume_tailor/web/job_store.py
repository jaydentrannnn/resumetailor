"""Waiting and running tailoring jobs on disk, so a restart picks them up again.

One file per job, ``<the job's DATA_DIR>/tailor_queue/<job_id>.json``, written before
`JobQueue.submit` returns and deleted when the job ends. It holds everything the run was
given (posting, settings, guidance and the master resume as it was then), so a job
restored later builds the same resume. ``run.json`` stays the history of finished runs.

Files rather than a table in ``app.db``: an older app version refuses a newer database
(`storage.db.NewerSchema`), and nothing here needs a query.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from resume_tailor import config
from resume_tailor.content.data import MasterResume
from resume_tailor.content.industries import GuidanceSnapshot
from resume_tailor.infra import atomic
from resume_tailor.pipeline import runs
from resume_tailor.web.schemas import JobSettings, RunMetadata, RunReportOut

from . import job_types

_log = logging.getLogger(__name__)

#: Left out of an exported profile, and ignored in an imported one (`data_transfer`).
FOLDER = "tailor_queue"
#: A job cut short this many times is marked failed instead of started again: the run
#: itself may be what stops the app.
MAX_ATTEMPTS = 2

_FINAL = ("succeeded", "failed", "cancelled")


def folder(workspace_id: str | None) -> Path:
    data_dir = (
        config.workspace_paths(workspace_id)["DATA_DIR"] if workspace_id else config.DATA_DIR
    )
    return data_dir / FOLDER


def save(job: job_types.Job) -> None:
    """Write (or rewrite) the job's file. A failure is logged: the job still runs, it
    just would not survive a restart."""
    try:
        if job.queue_file is None:
            path = folder(job.workspace_id) / f"{job.job_id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            job.queue_file = path
        atomic.write_text(job.queue_file, json.dumps(_to_dict(job), ensure_ascii=False))
    except (OSError, TypeError, ValueError):
        _log.warning("could not save tailoring job %s for a restart", job.job_id, exc_info=True)


def remove(job: job_types.Job) -> None:
    """The job ended: forget its file."""
    if job.queue_file is None:
        return
    try:
        job.queue_file.unlink(missing_ok=True)
    except OSError:
        _log.warning("could not remove %s", job.queue_file, exc_info=True)


def load_all() -> list[job_types.Job]:
    """Every saved job of every profile (the current person's), in the order they were
    queued."""
    found = [
        job
        for workspace_id in _profiles()
        for path in sorted(folder(workspace_id).glob("*.json"))
        if (job := _read(path, workspace_id)) is not None
    ]
    return sorted(found, key=lambda job: job.queued_ns)


def finished_run(job: job_types.Job) -> dict[str, Any] | None:
    """The job's ``run.json`` when it already has a result: the app stopped after the
    run ended and before its file was removed."""
    output = (
        config.workspace_paths(job.workspace_id)["OUTPUT_DIR"]
        if job.workspace_id else config.OUTPUT_DIR
    )
    try:
        raw = json.loads(
            (runs.run_dir(job.job_id, output) / "run.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) and raw.get("status") in _FINAL else None


def adopt_result(job: job_types.Job, run: dict[str, Any]) -> None:
    """Give a restored job the result its ``run.json`` already holds."""
    job.error = run.get("error")
    try:
        job.report = RunReportOut.model_validate(run["report"]) if run.get("report") else None
    except ValueError:
        job.report = None
    job.status = run["status"]


def _profiles() -> list[str | None]:
    """Profiles on disk; None is the layout from before profiles existed."""
    root = config.DATA_ROOT / config.WORKSPACES_DIRNAME
    ids: list[str | None] = sorted(
        child.name for child in (root.iterdir() if root.is_dir() else ())
        if (child / "workspace.json").is_file()
    )
    return ids if config.active_workspace_id() is not None else [None, *ids]


def _to_dict(job: job_types.Job) -> dict[str, Any]:
    return {
        "version": 1,
        "job_id": job.job_id,
        "created_at": job.created_at,
        "queued_ns": job.queued_ns,
        "priority": job.priority,
        "attempts": job.attempts,
        "jd_text": job.jd_text,
        "settings": job.settings.model_dump(mode="json"),
        "metadata": job.metadata.model_dump(mode="json") if job.metadata else None,
        "guidance": job.guidance.to_dict() if job.guidance else None,
        "resume": job.resume.model_dump(mode="json", by_alias=True) if job.resume else None,
    }


def _read(path: Path, workspace_id: str | None) -> job_types.Job | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return job_types.Job(
            job_id=path.stem,
            jd_text=raw["jd_text"],
            settings=JobSettings.model_validate(raw["settings"]),
            created_at=raw["created_at"],
            workspace_id=workspace_id,
            metadata=RunMetadata.model_validate(raw["metadata"]) if raw["metadata"] else None,
            guidance=GuidanceSnapshot.from_dict(raw["guidance"]) if raw["guidance"] else None,
            resume=MasterResume.model_validate(raw["resume"]) if raw["resume"] else None,
            priority="background" if raw.get("priority") == "background" else "user",
            attempts=int(raw.get("attempts") or 0),
            queued_ns=int(raw.get("queued_ns") or time.time_ns()),
            queue_file=path,
            restored=True,
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        _log.warning("ignoring an unreadable saved tailoring job: %s", path, exc_info=True)
        return None
