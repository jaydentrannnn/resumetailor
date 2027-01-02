"""Run in the previous image with the stopped app's data mounted read-only."""

import os
import shutil
import sqlite3
import stat
import sys
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory


def check_database(path, limit):
    # SQLite may have to replay a WAL. Give it a writable, private copy.
    with TemporaryDirectory() as directory:
        copy = Path(directory) / path.name
        for suffix in ("", "-wal", "-journal"):
            source = path.with_name(path.name + suffix)
            try:
                mode = source.lstat().st_mode
            except FileNotFoundError:
                if not suffix:
                    raise
                continue
            if not stat.S_ISREG(mode):
                raise ValueError
            shutil.copyfile(source, copy.with_name(copy.name + suffix))
        with closing(sqlite3.connect(copy)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if path.name == "app.db":
                rows = db.execute("SELECT version FROM schema_migrations")
                version = max(version, max(int(v) for v, in rows if v.isdigit()))
            if version > limit:
                raise ValueError


def check_data(root, accounts, profiles):
    if (root / "server").is_symlink():
        raise ValueError
    check_database(root / "server/accounts.db", accounts)
    # Path.rglob can silently skip unreadable directories.
    for folder, dirs, files in os.walk(root, onerror=raise_error):
        base = Path(folder)
        if any((base / name).is_symlink() for name in dirs):
            raise ValueError
        if "app.db" in files:
            check_database(base / "app.db", profiles)


def raise_error(error):
    raise error


if __name__ == "__main__":
    from resume_tailor.accounts import store
    from resume_tailor.storage import db

    if not (find_spec("resume_tailor.web.serve") and find_spec("resume_tailor.office")):
        sys.exit("The previous image cannot run what compose.yaml starts.")
    check_data(Path("/check"), len(store._MIGRATIONS), db.SCHEMA_VERSION)
