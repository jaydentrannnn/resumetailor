"""The admin page's only connection to the host is two small files."""

from __future__ import annotations

import os
import stat
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast, get_args

from resume_tailor import config
from resume_tailor.accounts import store
from resume_tailor.web.admin_schemas import HostAction, HostStatus, HostTask

_REPORT = Path("/app/host/status.json")
_SLOT = Path("/app/requests/task")
_LOCK = threading.Lock()


def _read(path: Path, limit: int) -> tuple[bytes, float]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise ValueError
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        return stream.read(limit + 1), info.st_mtime


def status() -> HostStatus:
    if not config.is_server():
        return HostStatus()
    try:
        report = HostStatus.model_validate_json(_read(_REPORT, 8192)[0])
    except (OSError, ValueError, config.NoPerson):
        report = HostStatus()
    if report.damaged_accounts and not report.backup_error:
        names = [person.name for person in map(store.get, report.damaged_accounts) if person]
        if names:
            report.backup_error = f"Backed up, but a database is damaged: {', '.join(names)}."
    if report.task and report.task.state == "running":
        return report
    try:
        data, modified = _read(_SLOT, 8)
        report.task = HostTask(
            action=cast(HostAction, data.decode("ascii")), state="asked",
            asked_at=datetime.fromtimestamp(modified, UTC).isoformat(),
        )
    except (OSError, ValueError, OverflowError, config.NoPerson):
        pass
    return report


def ask(action: HostAction) -> HostStatus:
    if not config.is_server() or action not in get_args(HostAction):
        raise ValueError("Unknown server task.")
    with _LOCK:
        task = status().task
        if task and task.state in ("asked", "running"):
            raise ValueError("A server task is already in progress.")
        if task and task.finished_at:
            try:
                elapsed = datetime.now(UTC) - datetime.fromisoformat(task.finished_at)
            except (ValueError, TypeError):
                elapsed = None
            if elapsed is not None and elapsed < timedelta(minutes=5):
                raise ValueError("Wait five minutes after a server task before asking again.")
        try:
            with NamedTemporaryFile(dir=_SLOT.parent, delete_on_close=False) as tmp:
                tmp.write(action.encode("ascii"))
                tmp.close()
                os.replace(tmp.name, _SLOT)
        except (OSError, config.NoPerson) as exc:
            raise ValueError("The server task folder is unavailable.") from exc
        return status()
