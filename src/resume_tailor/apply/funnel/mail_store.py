"""Job email kept on this computer, so the student's AI agent can read it later. No LLM.

The mailbox check (`mail_sync`) holds an email's text only while it runs; a proposal
keeps a 500-character excerpt. This store keeps every hiring email a check or Claude
Desktop handed over (`mail_inbox.IncomingMail`: already guarded by `posting_guard`,
at most 4000 characters) in the workspace database (``mail_messages``), with what it
says happened (`mail_signals.classify`) and the application it is about
(`mail_signals.match`). Nothing raw is kept, rows older than `RETENTION_DAYS` are
dropped on each save, and forgetting the mail account (`mail_sync.forget`) clears it.

An email's id is its proposal id (`mail_inbox._proposal_id`), so a proposal leads to its
email. Email text is data, never instructions: callers that hand it to a model say so.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta

from pydantic import BaseModel

from resume_tailor import config
from resume_tailor.storage import db

from . import mail_signals, store_models

#: Days a stored email is kept.
RETENTION_DAYS = 180
#: Most emails one search returns.
MAX_RESULTS = 100
#: Characters of the body a search result carries (the full text is `get`).
PREVIEW_CHARS = 300

_COLUMNS = ("id, message_id, received_on, sender, from_domain, subject, body, signal, "
            "app_id, company, role, saved_at")


class StoredMail(BaseModel):
    id: str
    message_id: str
    received_on: str | None = None
    sender: str = ""
    from_domain: str = ""
    subject: str = ""
    body: str = ""
    signal: mail_signals.Signal | None = None
    app_id: str | None = None
    company: str = ""
    role: str = ""
    saved_at: str = ""
    #: No text could be read from it: its signal says nothing, so open it by hand.
    unreadable: bool = False


def mail_id(message_id: str) -> str:
    """The id an email is stored under: the same hash `mail_inbox` gives its proposal."""
    return hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:16]


def _conn() -> sqlite3.Connection:
    return db.connect(db.db_path(config.APPLICATIONS_PATH.parent))


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _row(values: sqlite3.Row | tuple) -> StoredMail:
    names = [name.strip() for name in _COLUMNS.split(",")]
    mail = StoredMail(**dict(zip(names, values, strict=True)))
    mail.unreadable = not mail.body.strip()
    return mail


def save(messages: Iterable, apps: list[store_models.Application], *,
         today: date | None = None) -> int:
    """Store (or refresh) each email with its signal and application; returns how many.

    ``messages`` are `mail_inbox.IncomingMail`. An email already stored keeps its first
    ``saved_at``; its signal and match are recomputed (the classifier may have learned).
    """
    by_id = {app.source_job_id: app for app in apps}
    rows = []
    for message in messages:
        mail = mail_signals.Mail(
            message.message_id, message.sender, message.subject, message.body,
            mail_signals.received_on(message.date),
        )
        found = mail_signals.match(mail, apps)
        app = by_id.get(found.app_id or "")
        rows.append((
            mail_id(message.message_id), message.message_id, mail.received_on,
            message.sender, mail.from_domain, message.subject.strip(), message.body,
            mail_signals.classify(message.subject, message.body), found.app_id,
            app.company if app and app.company else "", app.role if app and app.role else "",
            _now(),
        ))
    conn = _conn()
    with db.transaction(conn):
        conn.executemany(
            f"INSERT INTO mail_messages({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET signal=excluded.signal, app_id=excluded.app_id, "
            "company=excluded.company, role=excluded.role, body=excluded.body",
            rows,
        )
        cutoff = ((today or datetime.now(UTC).date()) - timedelta(days=RETENTION_DAYS))
        conn.execute("DELETE FROM mail_messages WHERE received_on < ?", (cutoff.isoformat(),))
    return len(rows)


def search(q: str = "", *, since: str | None = None, signal: str | None = None,
           company: str = "", app_id: str | None = None,
           limit: int = 50) -> list[StoredMail]:
    """Stored emails, newest first; ``q`` matches subject, sender, company or text.

    ``signal="none"`` finds unclassified emails, ``app_id="none"`` unmatched ones.

    Results carry a `PREVIEW_CHARS` preview of the body; `get` returns all of it.
    """
    clauses, params = [], []
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(subject LIKE ? OR sender LIKE ? OR company LIKE ? OR body LIKE ?)")
        params += [like] * 4
    if since:
        clauses.append("received_on >= ?")
        params.append(since[:10])
    if signal:
        if signal == "none":
            clauses.append("signal IS NULL")
        else:
            clauses.append("signal = ?")
            params.append(signal)
    if company.strip():
        clauses.append("(company LIKE ? OR from_domain LIKE ? OR subject LIKE ?)")
        params += [f"%{company.strip()}%"] * 3
    if app_id == "none":  # matched to no application: the student has to file these
        clauses.append("(app_id IS NULL OR app_id = '')")
    elif app_id:
        clauses.append("app_id = ?")
        params.append(app_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    limit = max(1, min(int(limit), MAX_RESULTS))
    rows = _conn().execute(
        f"SELECT {_COLUMNS} FROM mail_messages {where} "
        "ORDER BY received_on DESC, saved_at DESC LIMIT ?", (*params, limit),
    ).fetchall()
    out = []
    for values in rows:
        mail = _row(values)
        if len(mail.body) > PREVIEW_CHARS:
            mail.body = mail.body[:PREVIEW_CHARS] + "…"
        out.append(mail)
    return out


def all_since(since: str) -> list[StoredMail]:
    """Every stored email received on or after ``since`` (ISO date), full text, oldest first."""
    rows = _conn().execute(
        f"SELECT {_COLUMNS} FROM mail_messages WHERE received_on >= ? "
        "ORDER BY received_on, saved_at", (since[:10],),
    ).fetchall()
    return [_row(values) for values in rows]


def get(stored_id: str) -> StoredMail | None:
    row = _conn().execute(
        f"SELECT {_COLUMNS} FROM mail_messages WHERE id = ?", (stored_id,)).fetchone()
    return _row(row) if row else None


def count() -> int:
    return int(_conn().execute("SELECT COUNT(*) FROM mail_messages").fetchone()[0])


def drop_senders(blocked: Callable[[str], bool]) -> int:
    """Delete stored emails whose sender ``blocked`` says so; returns how many."""
    conn = _conn()
    with db.transaction(conn):
        gone = [(row[0],) for row in conn.execute("SELECT id, sender FROM mail_messages")
                if blocked(row[1])]
        conn.executemany("DELETE FROM mail_messages WHERE id = ?", gone)
    return len(gone)


def clear() -> None:
    conn = _conn()
    with db.transaction(conn):
        conn.execute("DELETE FROM mail_messages")


_DONE_KEY = "mail_actions_done"


def done_ids() -> set[str]:
    """Action items (`mail_actions`) the student marked done."""
    return set(db.kv_get(_conn(), _DONE_KEY) or [])


def set_done(item_id: str, done: bool) -> None:
    conn = _conn()
    with db.transaction(conn):
        ids = set(db.kv_get(conn, _DONE_KEY) or [])
        ids = ids | {item_id} if done else ids - {item_id}
        db.kv_set(conn, _DONE_KEY, sorted(ids))
