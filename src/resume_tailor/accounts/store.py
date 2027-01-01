"""The people on a server and their sign-ins: ``<DATA_ROOT>/server/accounts.db``.

A token is 32 random bytes, and only its SHA-256 is stored, so a copy of this file signs
nobody in. Each kind works in one place only (`web/security.py`):

- ``browser``: the session cookie.
- ``laptop``: the connection code of a laptop app, sent in a header.
- ``signin``: a link that works once and becomes a browser session.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from resume_tailor import config
from resume_tailor.accounts import fence

Role = Literal["admin", "member"]
Status = Literal["active", "paused"]
Kind = Literal["browser", "laptop", "signin"]

FILENAME = "accounts.db"
NAME_MAX = 60

#: How long each kind lasts unused. None: until it is replaced.
LIFETIME: dict[str, timedelta | None] = {
    "browser": timedelta(days=30),
    "laptop": None,
    "signin": timedelta(hours=1),
}
#: `last_used_at` is for people to recognise a device, so it need not be exact.
_TOUCH_EVERY = timedelta(minutes=10)

#: Ordered schema changes; index + 1 is ``PRAGMA user_version``. Append only.
_MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE people(
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        role TEXT NOT NULL CHECK(role IN ('admin', 'member')),
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'paused')),
        created_at TEXT NOT NULL
    );
    CREATE TABLE tokens(
        hash TEXT PRIMARY KEY,
        person_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK(kind IN ('browser', 'laptop', 'signin')),
        created_at TEXT NOT NULL,
        expires_at TEXT,
        last_used_at TEXT
    );
    CREATE INDEX ix_tokens_person ON tokens(person_id, kind);
    """,
)


class AccountError(ValueError):
    """A name that is taken or unknown; the message is for the person at the terminal."""


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    role: Role
    status: Status
    created_at: str

    @property
    def active(self) -> bool:
        return self.status == "active"


def path() -> Path:
    return config.shared_dir() / FILENAME


#: Databases this process has brought up to date.
_migrated: set[Path] = set()


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    """A connection for one read, or one change through `_changing`."""
    file = path()
    with fence.accounts_open():
        file.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(file, timeout=5, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            if file not in _migrated:
                conn.execute("PRAGMA journal_mode=WAL")
                with _transaction(conn):
                    _migrate(conn)
                _migrated.add(file)
            yield conn


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


@contextmanager
def _changing() -> Iterator[sqlite3.Connection]:
    """A connection in its own write transaction; commits unless the block raises."""
    with _open() as conn, _transaction(conn):
        yield conn


def _migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(_MIGRATIONS):
        raise AccountError("The account list was written by a newer version of ResumeTailor.")
    for script in _MIGRATIONS[version:]:
        for statement in script.split(";"):
            if statement.strip():
                conn.execute(statement)
    if version < len(_MIGRATIONS):
        conn.execute(f"PRAGMA user_version={len(_MIGRATIONS)}")


def _now() -> datetime:
    return datetime.now(UTC)


def _person(row: sqlite3.Row) -> Person:
    return Person(**{key: row[key] for key in ("id", "name", "role", "status", "created_at")})


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---- People --------------------------------------------------------------------------


def add_person(name: str, role: Role = "member") -> Person:
    """A new account. Its folder appears the first time it is used."""
    name = " ".join(name.split())
    if not name or len(name) > NAME_MAX:
        raise AccountError(f"A name needs 1 to {NAME_MAX} characters.")
    person = Person(secrets.token_hex(8), name, role, "active", _now().isoformat())
    with _changing() as conn:
        if conn.execute("SELECT 1 FROM people WHERE name=?", (name,)).fetchone():
            raise AccountError(f"There is already an account called {name}.")
        conn.execute(
            "INSERT INTO people(id, name, role, status, created_at) VALUES(?,?,?,?,?)",
            (person.id, person.name, person.role, person.status, person.created_at),
        )
    return person


def people() -> list[Person]:
    """Everyone, oldest account first."""
    with _open() as conn:
        return [_person(r) for r in conn.execute("SELECT * FROM people ORDER BY created_at, id")]


def get(person_id: str) -> Person | None:
    with _open() as conn:
        row = conn.execute("SELECT * FROM people WHERE id=?", (person_id,)).fetchone()
    return _person(row) if row else None


def find(ref: str) -> Person:
    """The person with this name or id, or `AccountError`."""
    with _open() as conn:
        row = conn.execute("SELECT * FROM people WHERE id=? OR name=?", (ref, ref)).fetchone()
    if row is None:
        raise AccountError(f"There is no account called {ref}.")
    return _person(row)


def set_status(person_id: str, status: Status) -> None:
    """Pause or resume an account. A paused one cannot sign in and no work runs for it."""
    with _changing() as conn:
        conn.execute("UPDATE people SET status=? WHERE id=?", (status, person_id))


# ---- Sign-ins ------------------------------------------------------------------------


def issue(person_id: str, kind: Kind) -> str:
    """A new token, shown once. A new laptop code replaces the old one."""
    token = secrets.token_hex(32)
    now = _now()
    life = LIFETIME[kind]
    with _changing() as conn:
        conn.execute("DELETE FROM tokens WHERE expires_at < ?", (now.isoformat(),))
        if kind == "laptop":
            conn.execute("DELETE FROM tokens WHERE person_id=? AND kind='laptop'", (person_id,))
        conn.execute(
            "INSERT INTO tokens(hash, person_id, kind, created_at, expires_at) VALUES(?,?,?,?,?)",
            (_digest(token), person_id, kind, now.isoformat(),
             (now + life).isoformat() if life else None),
        )
    return token


def who(token: str, kind: Kind) -> Person | None:
    """Whose token this is, or None. The caller decides what a paused account may do."""
    if not token:
        return None
    now = _now()
    with _open() as conn:
        row = conn.execute(
            "SELECT p.*, t.hash, t.last_used_at FROM tokens t JOIN people p ON p.id=t.person_id"
            " WHERE t.hash=? AND t.kind=? AND (t.expires_at IS NULL OR t.expires_at > ?)",
            (_digest(token), kind, now.isoformat()),
        ).fetchone()
        if row is None:
            return None
        if (row["last_used_at"] or "") < (now - _TOUCH_EVERY).isoformat():
            life = LIFETIME[kind]
            conn.execute(
                "UPDATE tokens SET last_used_at=?, expires_at=? WHERE hash=?",
                (now.isoformat(), (now + life).isoformat() if life else None, row["hash"]),
            )
    return _person(row)


def redeem(token: str) -> tuple[Person, str] | None:
    """Trade a sign-in link for a browser session, once. None when it is used, old or the
    account is paused."""
    now = _now().isoformat()
    with _changing() as conn:
        row = conn.execute(
            "DELETE FROM tokens WHERE hash=? AND kind='signin' AND expires_at > ?"
            " RETURNING person_id", (_digest(token), now),
        ).fetchone()
    person = get(row["person_id"]) if row else None
    if person is None or not person.active:
        return None
    return person, issue(person.id, "browser")


def devices(person_id: str) -> dict[str, int]:
    """How many sign-ins of each kind a person has that still work."""
    with _open() as conn:
        rows = conn.execute(
            "SELECT kind, COUNT(*) AS n FROM tokens WHERE person_id=?"
            " AND (expires_at IS NULL OR expires_at > ?) GROUP BY kind",
            (person_id, _now().isoformat()),
        ).fetchall()
    return {kind: 0 for kind in LIFETIME} | {row["kind"]: row["n"] for row in rows}


def sign_out(person_id: str, kind: Kind | None = None) -> int:
    """End a person's sign-ins: all of them, or one kind. Returns how many."""
    with _changing() as conn:
        done = conn.execute(
            "DELETE FROM tokens WHERE person_id=? AND (? IS NULL OR kind=?)",
            (person_id, kind, kind),
        )
        return done.rowcount
