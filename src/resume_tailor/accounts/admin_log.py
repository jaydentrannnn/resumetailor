"""What the admins did, one line each: who, what, to whom, when. Lines are only added."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from resume_tailor.accounts import store


@dataclass(frozen=True)
class Entry:
    id: int
    at: str
    admin_name: str
    action: str
    person_id: str
    person_name: str
    detail: str


def add(admin: store.Person, action: str, person: store.Person | None = None,
        detail: str = "") -> None:
    """Never put a key, a code, a link or someone's words in ``detail``."""
    with store._changing() as conn:
        conn.execute(
            "INSERT INTO admin_log(at, admin_id, admin_name, action, person_id, person_name,"
            " detail) VALUES(?,?,?,?,?,?,?)",
            (datetime.now(UTC).isoformat(timespec="seconds"), admin.id, admin.name, action,
             person.id if person else "", person.name if person else "", detail),
        )


def entries(limit: int = 200, before: int | None = None) -> list[Entry]:
    """Newest first."""
    with store._open() as conn:
        rows = conn.execute(
            "SELECT id, at, admin_name, action, person_id, person_name, detail FROM admin_log"
            " WHERE ? IS NULL OR id < ? ORDER BY id DESC LIMIT ?", (before, before, limit),
        ).fetchall()
    return [Entry(**dict(row)) for row in rows]
