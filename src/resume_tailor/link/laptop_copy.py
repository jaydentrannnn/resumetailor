"""The latest copy of the server's content on a connected laptop.

It is used to fill forms, to keep working when the server cannot be reached, and after
disconnecting. `connect` settles the first time, `refresh` runs in every sync:

1. What a fill learned here since the last copy (a saved answer, a blank application
   detail) goes to the server first. On the same question the newer answer wins.
2. Files that changed on the server are downloaded and put in place.

What the last copy held is in ``<profile folder>/server_copy.json``, so a change made here
can be told from one made on the server.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from resume_tailor import config, workspace
from resume_tailor.apply.answers import profile as applicant
from resume_tailor.infra import atomic
from resume_tailor.web import template_ops
from resume_tailor.web.jobs import get_queue

from . import copies, models
from .remote import Problem, Remote

FILENAME = "server_copy.json"
Side = Literal["here", "server"]
#: Settings about filling forms in this computer's browser. The server never changes them.
HERE = (
    "browser", "auto_submit_ats", "auto_submit_enabled", "auto_submit_max_per_run",
    "auto_submit_max_per_day", "auto_submit_max_per_company_per_day", "max_parallel_fills",
    "blocker_mode", "come_back_stuck", "come_back_after_min",
)
#: Also kept: whether the nightly search runs on this computer once it is disconnected.
_KEPT = (*HERE, "enabled", "schedule_time")
_FILES_OF_PROFILE = ("transcript_path", "portfolio_path")


class _Last(BaseModel):
    """What the last copy from the server held."""

    files: dict[str, str] = Field(default_factory=dict)
    #: Saved answer -> when it was last changed.
    answers: dict[str, str] = Field(default_factory=dict)
    profile: dict[str, Any] = Field(default_factory=dict)
    at: str = ""


def _path() -> Path:
    return config.DATA_DIR / FILENAME


def _last() -> _Last:
    return atomic.read_cached(_path(), _Last) or _Last()


def copied_at() -> str:
    return _last().at


def forget() -> None:
    """Disconnected: the copy is this computer's own content from now on."""
    _path().unlink(missing_ok=True)


# ---- The first time --------------------------------------------------------------------


def contents_differ(here: models.Content, there: models.Content) -> bool:
    return bool(here.digest and there.digest and here.digest != there.digest)


def connect(remote: Remote, keep: Side | None, there: models.Content) -> str:
    """Make both sides hold one content; returns the name of the backup, if one was made.

    ``keep`` is needed only when both sides hold something and it differs. The copy that is
    not kept is saved as another profile on its own side first."""
    with _idle():
        here = copies.read_all()
        mine = copies.about(here)
        backup = ""
        if keep == "here" or (mine.digest and not there.digest):
            backup = remote.send_copy(copies.pack(here)).backup
        elif contents_differ(mine, there):
            backup = copies.back_up()
        _take(remote, first=True)
    return backup


# ---- Every sync ------------------------------------------------------------------------


def refresh(remote: Remote) -> None:
    """Bring this laptop's copy up to date, unless a resume is being made here now."""
    try:
        with _idle():
            _send_learned(remote)
            _take(remote, first=False)
    except _Busy:
        return


def _send_learned(remote: Remote) -> None:
    last = _last()
    learned = _learned(last)
    if not learned.answers and not learned.profile:
        return
    remote.request("learned", models.Received, learned)
    # The server has the last word on them from here, also on one it did not save.
    last.answers |= {copies.key_of(row): row["updated_at"] for row in learned.answers}
    last.profile |= learned.profile
    _save(last)


def _save(last: _Last) -> None:
    atomic.write_text(_path(), last.model_dump_json(indent=2) + "\n")


class _Busy(Problem):
    def __init__(self) -> None:
        super().__init__("copy", "Wait for the resume being made on this computer first.")


class _idle:  # noqa: N801 - used as `with _idle():`
    """The template lock while nothing is being tailored here."""

    def __enter__(self) -> None:
        if get_queue().busy() or not template_ops.LOCK.acquire(timeout=5):
            raise _Busy()
        if get_queue().busy():
            template_ops.LOCK.release()
            raise _Busy()

    def __exit__(self, *_exc: object) -> None:
        template_ops.LOCK.release()


def _take(remote: Remote, *, first: bool) -> None:
    last = _Last() if first else _last()
    manifest = remote.request("copy", models.CopyManifest)
    now = {name: h for name, h in manifest.files.items() if first or last.files.get(name) != h}
    gone = (copies.hashes(copies.read_all()) if first else last.files).keys() - manifest.files
    if not now and not gone and not first:
        return
    content: dict[str, bytes] = {}
    if now:
        packed = remote.read("copy/files", models.CopyRequest(names=sorted(now)))
        try:
            content = copies.unpack(packed, now)
        except copies.BadCopy:
            raise Problem() from None
    saved = _Last(files=manifest.files, answers=last.answers, profile=last.profile,
                  at=datetime.now(UTC).isoformat(timespec="seconds"))
    if copies.ANSWERS in content or copies.ANSWERS in gone:
        rows = copies.rows_of(content)
        saved.answers = {copies.key_of(row): row["updated_at"] for row in rows}
        copies.write_answers(rows, last.answers.keys() - saved.answers, everything=first)
    if copies.PROFILE in content:
        saved.profile = json.loads(content[copies.PROFILE])
        content[copies.PROFILE] = _with_mine(saved.profile, last, first=first)
    if copies.SETTINGS in content:
        content[copies.SETTINGS] = _with_my_settings(content[copies.SETTINGS])
    copies.write(content, gone)
    _save(saved)


# ---- What stays this computer's ----------------------------------------------------------


def _raw_profile() -> dict[str, Any]:
    try:
        raw = json.loads(config.APPLICANT_PROFILE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _learned(last: _Last) -> models.Learned:
    """Saved answers and blank details filled in here since the last copy."""
    rows = [
        row for row in copies.answers() if last.answers.get(copies.key_of(row)) != row["updated_at"]
    ]
    return models.Learned(answers=rows[:models.MAX_ROWS], profile=_filled_in(last.profile))


def _filled_in(before: Mapping[str, Any]) -> dict[str, Any]:
    """Details that were blank in ``before`` and are not blank here now."""
    if not before:
        return {}
    applicant.load_profile()  # takes an old plain-text password out of the file first
    return {
        name: value for name, value in _raw_profile().items()
        if copies.blank(before.get(name)) and not copies.blank(value)
        and name not in ("workday_password", *_FILES_OF_PROFILE)
    }


def _with_mine(profile: Mapping[str, Any], last: _Last, *, first: bool) -> bytes:
    """The server's application details, with what was learned here while they travelled."""
    mine = {} if first else {
        name: value for name, value in _filled_in(last.profile).items()
        if copies.blank(profile.get(name))
    }
    merged = {**profile, **mine}
    if password := _raw_profile().get("workday_password"):
        merged["workday_password"] = password  # the system's password store refused it
    return copies._json(merged)


def _with_my_settings(content: bytes) -> bytes:
    raw = json.loads(content)
    mine = (workspace.load_settings()["defaults"].get("apply") or {})
    apply = dict((raw.setdefault("defaults", {})).get("apply") or {})
    for name in _KEPT:
        apply.pop(name, None)
        if name in mine:
            apply[name] = mine[name]
    raw["defaults"]["apply"] = apply
    return copies._json(raw)
