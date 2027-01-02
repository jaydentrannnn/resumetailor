"""SQLite database for a workspace's mutable records.

One file per workspace data directory (``<DATA_DIR>/app.db``), next to the JSON files
it replaces. Callers pass the path, derived from the config global they already use
(``config.APPLICATIONS_PATH.parent``, ``config.MASTER_RESUME_PATH.parent``), so a
workspace switch or a test's monkeypatched path lands in the right file with no extra
plumbing. Documents stay Pydantic models serialised to JSON in a ``doc`` column; the
other columns are copies for filtering and sorting. No ORM.

Connections are per thread and per path (`connect`), opened in autocommit mode with
WAL, foreign keys and a 5 s busy timeout; `transaction` issues ``BEGIN IMMEDIATE`` so a
read-modify-write holds the write lock from its first read. A thread's connections are
closed when the thread ends.

`generation(conn, name)` / `bump(conn, name)` is a per-table change counter. A process
caches parsed rows and re-reads only when the counter moved, which also picks up writes
from another process (the nightly CLI run next to the server).

Files (.docx, PDFs, JD text, screenshots, caches, templates) stay on disk.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import weakref
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DB_NAME = "app.db"

#: Ordered schema migrations; index + 1 is the version recorded in `schema_migrations`.
#: Append only. A released entry is never edited: add a new one instead.
MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE meta(name TEXT PRIMARY KEY, value INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE applications(
        key TEXT PRIMARY KEY,
        revision INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        company TEXT, role TEXT, location TEXT, ats TEXT,
        discovered_at TEXT, archived_at TEXT, group_key TEXT, job_id TEXT,
        doc TEXT NOT NULL
    );
    CREATE INDEX ix_app_status ON applications(status, archived_at);
    CREATE INDEX ix_app_group ON applications(group_key);
    CREATE TABLE resume_versions(
        version INTEGER PRIMARY KEY,
        saved_at TEXT NOT NULL,
        digest TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        doc TEXT NOT NULL
    );
    CREATE TABLE kv(name TEXT PRIMARY KEY, doc TEXT NOT NULL, updated_at TEXT NOT NULL);
    """,
    # 2: answers the student corrected during review, reused by later fills
    # (`apply/answer_memory.py`).
    """
    CREATE TABLE answer_memory(
        id INTEGER PRIMARY KEY,
        label_norm TEXT NOT NULL,
        ats TEXT NOT NULL DEFAULT '',
        label TEXT NOT NULL,
        answer TEXT NOT NULL,
        company TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'correction',
        uses INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(label_norm, ats)
    );
    """,
    # 3: the Answer book (`apply/answers/answer_book.py`): the same table also holds the
    # autofill model's dropdown picks (source 'ai', ``options_digest`` = the resolver's
    # choice key), custom answers (source 'custom'), answers typed on the page (source
    # 'page') and question types the classifier learned (kind 'type').
    """
    CREATE TABLE answer_book(
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL DEFAULT 'answer',
        label_norm TEXT NOT NULL,
        ats TEXT NOT NULL DEFAULT '',
        options_digest TEXT NOT NULL DEFAULT '',
        label TEXT NOT NULL,
        answer TEXT NOT NULL,
        action TEXT NOT NULL DEFAULT '',
        canonical_key TEXT NOT NULL DEFAULT '',
        options TEXT NOT NULL DEFAULT '[]',
        profile_digest TEXT NOT NULL DEFAULT '',
        company TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'correction',
        uses INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(kind, label_norm, ats, options_digest)
    );
    INSERT INTO answer_book(id, label_norm, ats, label, answer, company, source, uses,
        created_at, updated_at)
        SELECT id, label_norm, ats, label, answer, company, source, uses, created_at,
        updated_at FROM answer_memory;
    DROP TABLE answer_memory;
    ALTER TABLE answer_book RENAME TO answer_memory;
    """,
    # 4: job email kept on this computer (`apply/funnel/mail_store.py`): the guarded text
    # of hiring mail the mailbox check or Claude Desktop read, for agents and action items.
    """
    CREATE TABLE mail_messages(
        id TEXT PRIMARY KEY,
        message_id TEXT NOT NULL,
        received_on TEXT,
        sender TEXT NOT NULL DEFAULT '',
        from_domain TEXT NOT NULL DEFAULT '',
        subject TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL DEFAULT '',
        signal TEXT,
        app_id TEXT,
        company TEXT NOT NULL DEFAULT '',
        role TEXT NOT NULL DEFAULT '',
        saved_at TEXT NOT NULL
    );
    CREATE INDEX ix_mail_received ON mail_messages(received_on);
    """,
)

SCHEMA_VERSION = len(MIGRATIONS)


class NewerSchema(RuntimeError):
    """The database was written by a newer version of the app."""


#: Connections kept open per thread. A process normally touches one or two databases;
#: the test suite touches one per test, and must not run out of file handles.
_MAX_OPEN_PER_THREAD = 8

_local = threading.local()
_init_lock = threading.Lock()
_initialised: set[Path] = set()


class _Connection(sqlite3.Connection):
    """A plain connection that a weak reference can point to."""


#: Every thread's open connections and their files, for `close_under`.
_open: weakref.WeakKeyDictionary[sqlite3.Connection, Path] = weakref.WeakKeyDictionary()


def db_path(data_dir: Path) -> Path:
    return data_dir / DB_NAME


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def connect(path: Path) -> sqlite3.Connection:
    """This thread's connection to ``path``, created (and the schema migrated) on first use."""
    path = Path(path)
    conns: OrderedDict[Path, sqlite3.Connection] | None = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = OrderedDict()
    conn = conns.get(path)
    if conn is not None and path.exists():
        conns.move_to_end(path)
        return conn
    if conn is not None:  # the file was deleted underneath us (tests, "delete all data")
        conns.pop(path).close()
        with _init_lock:
            _initialised.discard(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():  # a new (or replaced) file always gets the schema
        with _init_lock:
            _initialised.discard(path)
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None, check_same_thread=False,
                           factory=_Connection)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    with suppress(sqlite3.OperationalError):  # e.g. a filesystem without shared memory
        conn.execute("PRAGMA journal_mode=WAL")
    with _init_lock:
        if path not in _initialised:
            _migrate(conn)
            _initialised.add(path)
        _open[conn] = path
    conns[path] = conn
    while len(conns) > _MAX_OPEN_PER_THREAD:
        conns.popitem(last=False)[1].close()
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations("
            "version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        numeric = [int(v) for v in applied if v.isdigit()]
        if numeric and max(numeric) > SCHEMA_VERSION:
            raise NewerSchema(
                f"This data was saved by a newer ResumeTailor (database schema "
                f"{max(numeric)}, this version reads {SCHEMA_VERSION}). Please update the app."
            )
        for number, script in enumerate(MIGRATIONS, start=1):
            if str(number) in applied:
                continue
            for statement in script.split(";"):
                if statement.strip():
                    conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (str(number), _now_iso()),
            )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """``BEGIN IMMEDIATE`` … ``COMMIT``; nested use joins the outer transaction."""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def generation(conn: sqlite3.Connection, name: str) -> int:
    row = conn.execute("SELECT value FROM meta WHERE name = ?", (name,)).fetchone()
    return int(row[0]) if row else 0


def bump(conn: sqlite3.Connection, name: str) -> int:
    """Advance ``name``'s change counter; call inside the writing transaction."""
    conn.execute(
        "INSERT INTO meta(name, value) VALUES (?, 1) "
        "ON CONFLICT(name) DO UPDATE SET value = value + 1",
        (name,),
    )
    return generation(conn, name)


def marker(conn: sqlite3.Connection, name: str) -> bool:
    """Whether the one-off step ``name`` (e.g. ``json_import:applications``) has run."""
    row = conn.execute("SELECT 1 FROM schema_migrations WHERE version = ?", (name,)).fetchone()
    return row is not None


def set_marker(conn: sqlite3.Connection, name: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
        (name, _now_iso()),
    )


def kv_get(conn: sqlite3.Connection, name: str) -> Any:
    """The JSON document stored under ``name`` in `kv`, or None."""
    row = conn.execute("SELECT doc FROM kv WHERE name = ?", (name,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row[0])
    except json.JSONDecodeError:
        return None


def kv_set(conn: sqlite3.Connection, name: str, doc: Any) -> None:
    conn.execute(
        "INSERT INTO kv(name, doc, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET doc = excluded.doc, updated_at = excluded.updated_at",
        (name, json.dumps(doc), _now_iso()),
    )


def drop_deleted(conn: sqlite3.Connection) -> None:
    """Rewrite the file without what was deleted: a deleted row's text stays in it until
    its space is used again."""
    conn.execute("VACUUM")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def close_under(folder: Path) -> None:
    """Close every thread's connections to the databases inside ``folder``, which is about to
    be deleted: an idle thread would otherwise keep a deleted file's contents on the disk."""
    with _init_lock:
        inside = [conn for conn, path in _open.items() if path.is_relative_to(folder)]
    for conn in inside:
        conn.close()


def close_all() -> None:
    """Close this thread's connections (tests that delete the file, shutdown)."""
    conns = getattr(_local, "conns", None) or {}
    for conn in conns.values():
        conn.close()
    conns.clear()
