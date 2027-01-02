"""Run in the app's image on a private copy of its folders (see common.sh)."""

import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

#: The end of a journal that names another file. SQLite would delete that file, also when
#: it is somebody else's in this copy. The app never writes such a journal.
NAMES_A_FILE = bytes.fromhex("d9d505f920a163d7")


def drop_hostile_journals(root):
    for path in list(root.rglob("*-journal")):
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - len(NAMES_A_FILE)))
            hostile = stream.read() == NAMES_A_FILE
        if hostile:
            path.unlink()


def healthy(path):
    try:
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            # Opening replays committed WAL frames; this writes them into the one file.
            busy = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
            return not busy and db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    except sqlite3.Error:
        return False


def main(root):
    """Print the accounts with a damaged database. Any other damaged one is an error."""
    drop_hostile_journals(root)
    damaged = set()
    for path in sorted(p for p in root.rglob("*.db") if p.is_file()):
        if healthy(path):
            continue
        owner = re.match(r"[a-z]+/people/([0-9a-f]{16})/", path.relative_to(root).as_posix())
        if not owner:
            sys.exit(f"Database check failed: {ascii(str(path))}")
        damaged.add(owner[1])
    print(*sorted(damaged))


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "/check"))
