"""The old image must be able to read every database, including uncheckpointed changes."""

import sqlite3
from contextlib import closing

import pytest

from deploy.check_rollback import check_data


def test_rollback_checks_accounts_and_profiles(tmp_path):
    accounts = tmp_path / "server"
    accounts.mkdir()
    with closing(sqlite3.connect(accounts / "accounts.db")) as db:
        db.execute("PRAGMA user_version=2")
    profile = tmp_path / "people/member/workspaces/other"
    profile.mkdir(parents=True)
    with closing(sqlite3.connect(profile / "app.db")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE schema_migrations(version TEXT PRIMARY KEY)")
        db.executemany("INSERT INTO schema_migrations VALUES (?)", [("4",), ("cleanup",)])
        db.commit()
        check_data(tmp_path, 2, 4)
        with pytest.raises(ValueError):
            check_data(tmp_path, 1, 4)
        db.execute("INSERT INTO schema_migrations VALUES ('10')")
        db.commit()
        with pytest.raises(ValueError):
            check_data(tmp_path, 2, 4)
    (profile / "app.db").write_bytes(b"unreadable")
    with pytest.raises(sqlite3.DatabaseError):
        check_data(tmp_path, 2, 4)
