"""What each person on a server may use, set on the admin page and enforced here.

`current()` is the one question the rest of the app asks: the limits of the person this
work is for, or None on a desktop, where there are none. Changes take effect on the next
question; nothing keeps a copy.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from resume_tailor import config
from resume_tailor.accounts import store

#: own: a key they enter themselves. granted: the owner's key, for `models` and up to
#: `monthly_usd`. none: no AI at all.
AiAccess = Literal["own", "granted", "none"]


class Permissions(BaseModel):
    """One person's permissions. The defaults are what a new account gets."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    ai: AiAccess = "own"
    #: The models they may use with the owner's key; the first is used when they chose none
    #: of these.
    models: tuple[str, ...] = ()
    monthly_usd: float = Field(5.0, ge=0, le=1000)
    #: The nightly run, and how many of its best fits it tailors.
    nightly: bool = True
    nightly_limit: int = Field(10, ge=0, le=50)
    jobs_at_once: int = Field(1, ge=1, le=8)
    #: May store a mailbox password and have the server read the mailbox.
    mail: bool = False
    job_search: bool = True
    storage_mb: int = Field(2048, ge=100, le=100_000)


_LABELS = {
    "ai": "AI", "models": "Models", "monthly_usd": "Monthly limit", "nightly": "Nightly run",
    "nightly_limit": "Resumes per night", "jobs_at_once": "Jobs at once",
    "mail": "Email checks", "job_search": "Job search", "storage_mb": "Storage",
}
_AI_WORDS = {"own": "their own key", "granted": "my key", "none": "none"}


def changes(before: Permissions, after: Permissions) -> str:
    """What differs, in the admin page's own words, for its log."""
    words = {
        "ai": _AI_WORDS[after.ai], "models": ", ".join(after.models) or "none",
        "monthly_usd": f"${after.monthly_usd:,.2f}", "storage_mb": f"{after.storage_mb} MB",
    }
    old, parts = before.model_dump(), []
    for name, value in after.model_dump().items():
        if value != old[name]:
            plain = ("on" if value else "off") if isinstance(value, bool) else str(value)
            parts.append(f"{_LABELS[name]}: {words.get(name, plain)}")
    return "; ".join(parts)


class ServerSettings(BaseModel):
    """Limits for the whole server."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    jobs_at_once: int = Field(3, ge=1, le=8)


class NotAllowed(RuntimeError):
    """The owner has not allowed this; the message is for the person."""


def _read[M: BaseModel](model: type[M], row: sqlite3.Row | None) -> M:
    try:
        return model.model_validate_json(row["doc"]) if row else model()
    except ValidationError:  # written by another version: never more than the defaults
        return model()


def of(person_id: str) -> Permissions:
    with store._open() as conn:
        row = conn.execute(
            "SELECT doc FROM permissions WHERE person_id=?", (person_id,)
        ).fetchone()
    return _read(Permissions, row)


def current() -> Permissions | None:
    """The limits of the person this work is for. None on a desktop: no limits."""
    return of(config.current_person()) if config.is_server() else None


_WORDS = {
    "mail": "Reading email is not turned on for this account.",
    "job_search": "Finding jobs is not turned on for this account.",
}


def check(what: Literal["mail", "job_search"]) -> None:
    """Raise `NotAllowed` unless the person this work is for may use ``what``."""
    allowed = current()
    if allowed is not None and not getattr(allowed, what):
        raise NotAllowed(f"{_WORDS[what]} Ask whoever runs the server.")


def save(person_id: str, permissions: Permissions) -> None:
    from resume_tailor.accounts import ai_access

    if permissions.ai == "granted":
        ai_access.check_grant(permissions)
    with store._changing() as conn:
        conn.execute(
            "INSERT INTO permissions(person_id, doc) VALUES(?,?)"
            " ON CONFLICT(person_id) DO UPDATE SET doc=excluded.doc",
            (person_id, permissions.model_dump_json()),
        )


def server() -> ServerSettings:
    with store._open() as conn:
        row = conn.execute("SELECT doc FROM server_settings WHERE id=1").fetchone()
    return _read(ServerSettings, row)


def save_server(settings: ServerSettings) -> None:
    with store._changing() as conn:
        conn.execute(
            "INSERT INTO server_settings(id, doc) VALUES(1,?)"
            " ON CONFLICT(id) DO UPDATE SET doc=excluded.doc",
            (settings.model_dump_json(),),
        )
