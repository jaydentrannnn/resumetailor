"""The people on a server and their sign-ins: ``<DATA_ROOT>/server/accounts.db``.

`permissions`, `spending`, `archive` and `admin_log` keep their tables in the same file.

A token is 32 random bytes, and only its SHA-256 is stored, so a copy of this file signs
nobody in. Each kind works in one place only (`web/security.py`):

- ``browser``: the session cookie.
- ``laptop``: the connection code of a laptop app, sent in a header.
- ``signin``: a link that works once and becomes a browser session.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from resume_tailor import config
from resume_tailor.accounts import fence

if TYPE_CHECKING:
    from resume_tailor.accounts.archive import Archive

Role = Literal["admin", "member"]
Status = Literal["active", "paused"]
Kind = Literal["browser", "laptop", "signin"]

FILENAME = "accounts.db"
NAME_MAX = 60
_EMAIL = re.compile(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+")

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
    # Money is whole millionths of a dollar. `spend` and `admin_log` outlive the person, so
    # a removal leaves the month's total and the log as they were.
    """
    ALTER TABLE people ADD COLUMN email TEXT;
    ALTER TABLE people ADD COLUMN signed_out_at TEXT;
    ALTER TABLE people ADD COLUMN notice_at TEXT;
    ALTER TABLE people ADD COLUMN seen_at TEXT;
    CREATE UNIQUE INDEX ux_people_email ON people(email) WHERE email IS NOT NULL;
    CREATE TABLE permissions(
        person_id TEXT PRIMARY KEY REFERENCES people(id) ON DELETE CASCADE,
        doc TEXT NOT NULL
    );
    CREATE TABLE server_settings(
        id INTEGER PRIMARY KEY CHECK(id = 1),
        doc TEXT NOT NULL
    );
    CREATE TABLE spend(
        id INTEGER PRIMARY KEY,
        person_id TEXT NOT NULL,
        month TEXT NOT NULL,
        at TEXT NOT NULL,
        model TEXT NOT NULL,
        set_aside INTEGER NOT NULL,
        cost INTEGER,
        input_tokens INTEGER,
        output_tokens INTEGER
    );
    CREATE INDEX ix_spend_month ON spend(month, person_id);
    CREATE TABLE archives(
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        removed_at TEXT NOT NULL,
        delete_on TEXT NOT NULL,
        size INTEGER NOT NULL
    );
    CREATE TABLE admin_log(
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        admin_id TEXT NOT NULL,
        admin_name TEXT NOT NULL,
        action TEXT NOT NULL,
        person_id TEXT NOT NULL DEFAULT '',
        person_name TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT ''
    );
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
    #: The address they sign in with at Cloudflare, in small letters.
    email: str | None = None
    #: When their sign-ins were last ended: an older Cloudflare sign-in no longer counts.
    signed_out_at: str | None = None
    #: When they agreed that the owner can see their work. An admin is not asked.
    notice_at: str | None = None

    @property
    def active(self) -> bool:
        return self.status == "active"

    @property
    def notice_needed(self) -> bool:
        return self.role != "admin" and self.notice_at is None


def path() -> Path:
    return config.shared_dir() / FILENAME


#: Lets a block use the shared files nobody else may open (`accounts.fence`).
private_files = fence.accounts_open

#: Databases this process has brought up to date.
_migrated: set[Path] = set()

#: Seconds SQLite waits for another process's change (the owner's command).
_BUSY_S = 5.0
#: This process's changes take turns here, however long that is. Left to SQLite, one of
#: many at once can run out of time, and an AI answer that was paid for would be lost.
_TURN = threading.RLock()


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    """A connection for one read, or one change through `_changing`."""
    file = path()
    with fence.accounts_open():
        file.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(file, timeout=_BUSY_S, isolation_level=None)) as conn:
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
    with _TURN, _open() as conn, _transaction(conn):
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
    return Person(**{field.name: row[field.name] for field in fields(Person)})


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---- People --------------------------------------------------------------------------


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name or len(name) > NAME_MAX:
        raise AccountError(f"A name needs 1 to {NAME_MAX} characters.")
    return name


def _clean_email(email: str | None) -> str | None:
    email = (email or "").strip().lower()
    if email and (len(email) > 254 or not _EMAIL.fullmatch(email)):
        raise AccountError("That is not an email address.")
    return email or None


def _check_free(conn: sqlite3.Connection, name: str, email: str | None, but: str = "") -> None:
    """Refuse a name or email another account has."""
    if conn.execute("SELECT 1 FROM people WHERE name=? AND id<>?", (name, but)).fetchone():
        raise AccountError(f"There is already an account called {name}.")
    if email and conn.execute(
        "SELECT 1 FROM people WHERE email=? AND id<>?", (email, but)
    ).fetchone():
        raise AccountError(f"Another account already uses {email}.")


def add_person(name: str, role: Role = "member", email: str | None = None) -> Person:
    """A new account. Its folder appears the first time it is used."""
    name, email = _clean_name(name), _clean_email(email)
    person = Person(secrets.token_hex(8), name, role, "active", _now().isoformat(), email)
    with _changing() as conn:
        _check_free(conn, name, email)
        conn.execute(
            "INSERT INTO people(id, name, role, status, created_at, email) VALUES(?,?,?,?,?,?)",
            (person.id, person.name, person.role, person.status, person.created_at, email),
        )
    return person


def change_person(person_id: str, name: str, email: str | None, role: Role) -> Person:
    """Save a person's name, email and role. The last active admin stays one."""
    name, email = _clean_name(name), _clean_email(email)
    with _changing() as conn:
        _check_free(conn, name, email, but=person_id)
        if role != "admin":
            _keep_an_admin(conn, person_id)
        conn.execute(
            "UPDATE people SET name=?, email=?, role=? WHERE id=?", (name, email, role, person_id)
        )
    return find(person_id)


def _keep_an_admin(conn: sqlite3.Connection, without: str) -> None:
    others = conn.execute(
        "SELECT 1 FROM people WHERE role='admin' AND status='active' AND id<>?", (without,)
    ).fetchone()
    mine = conn.execute("SELECT role FROM people WHERE id=?", (without,)).fetchone()
    if mine and mine["role"] == "admin" and others is None:
        raise AccountError("The server needs at least one active admin.")


def delete_person(person_id: str, archive: Archive) -> None:
    """Forget the account, its sign-ins and its permissions, and note where its work
    went. For `accounts.archive.remove`, which then deletes the folders."""
    with _changing() as conn:
        _keep_an_admin(conn, person_id)
        conn.execute("DELETE FROM people WHERE id=?", (person_id,))
        conn.execute("INSERT INTO archives(id, name, removed_at, delete_on, size)"
                     " VALUES(:id, :name, :removed_at, :delete_on, :size)", asdict(archive))


def accept_notice(person_id: str) -> None:
    with _changing() as conn:
        conn.execute(
            "UPDATE people SET notice_at=? WHERE id=? AND notice_at IS NULL",
            (_now().isoformat(), person_id),
        )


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
        if status != "active":
            _keep_an_admin(conn, person_id)
        conn.execute("UPDATE people SET status=? WHERE id=?", (status, person_id))


def by_email(email: str) -> Person | None:
    """Whose account this Cloudflare sign-in is for."""
    with _open() as conn:
        row = conn.execute(
            "SELECT * FROM people WHERE email=?", (email.strip().lower(),)
        ).fetchone()
    return _person(row) if row else None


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
    used = use(token, kind)
    return used[0] if used else None


def use(token: str, kind: Kind) -> tuple[Person, bool] | None:
    """`who`, and whether the token's lifetime began again with this use: every ten
    minutes at most, and then the browser's cookie has to be renewed too."""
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
        renewed = (row["last_used_at"] or "") < (now - _TOUCH_EVERY).isoformat()
        if renewed:
            life = LIFETIME[kind]
            with _TURN:
                conn.execute(
                    "UPDATE tokens SET last_used_at=?, expires_at=? WHERE hash=?",
                    (now.isoformat(), (now + life).isoformat() if life else None, row["hash"]),
                )
    return _person(row), renewed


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


def saw(person_id: str) -> None:
    """Somebody signed in by Cloudflare is here; those have no token of ours to mark."""
    now = _now()
    with _TURN, _open() as conn:
        conn.execute(
            "UPDATE people SET seen_at=? WHERE id=? AND COALESCE(seen_at, '') < ?",
            (now.isoformat(), person_id, (now - _TOUCH_EVERY).isoformat()),
        )


def last_seen(person_id: str) -> str | None:
    """When they were last here, to within ten minutes."""
    with _open() as conn:
        return conn.execute(
            "SELECT MAX(at) FROM (SELECT last_used_at AS at FROM tokens WHERE person_id=?"
            " UNION ALL SELECT seen_at FROM people WHERE id=?)", (person_id, person_id),
        ).fetchone()[0]


def end_session(token: str) -> None:
    """Sign one browser out."""
    with _changing() as conn:
        conn.execute("DELETE FROM tokens WHERE hash=? AND kind='browser'", (_digest(token),))


def sign_out(person_id: str, kind: Kind | None = None) -> int:
    """End a person's sign-ins: all of them, or one kind. Returns how many.

    Ending the browsers also ends unused links and the Cloudflare sign-ins made up to
    now."""
    with _changing() as conn:
        if kind != "laptop":
            conn.execute(
                "UPDATE people SET signed_out_at=? WHERE id=?", (_now().isoformat(), person_id)
            )
        done = conn.execute(
            "DELETE FROM tokens WHERE person_id=? AND (? IS NULL OR kind=?"
            " OR (?='browser' AND kind='signin'))", (person_id, kind, kind, kind),
        )
        return done.rowcount
