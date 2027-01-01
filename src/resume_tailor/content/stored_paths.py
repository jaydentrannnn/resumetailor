"""Repair the file paths a profile stores, after its folders moved.

Applications and run files name files by their full path (``C:\\Users\\...\\jd.txt``), so a
profile imported from an export, or copied to another computer, points at folders that
are not there. `rebase` rewrites each such path to the same file under the profile's
folders as they are now. Only a path whose file is really there is changed, so running it
again, or on a profile that never moved, changes nothing.

After copying a data folder to another computer, with the app there stopped::

    python -m resume_tailor.content.stored_paths
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

from resume_tailor import config, workspace
from resume_tailor.infra import atomic
from resume_tailor.storage import db

#: Folders inside a profile's output folder; older paths have no profile folder above.
_OUTPUT_FOLDERS = ("applications", "jobs")
_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|/|\\\\)")


def rebase(workspace_id: str) -> int:
    """Rewrite one profile's stored paths; returns how many changed."""
    paths = config.workspace_paths(workspace_id)
    roots = (paths["OUTPUT_DIR"], paths["DATA_DIR"], paths["TEMPLATES_DIR"])
    changed = _rebase_rows(db.db_path(paths["DATA_DIR"]), roots)
    data_files = (paths["APPLICANT_PROFILE_PATH"], paths["APPLICATIONS_PATH"])
    for path in _files(paths["OUTPUT_DIR"], data_files):
        changed += _rebase_file(path, roots)
    return changed


def _files(output: Path, data_files: tuple[Path, ...]) -> Iterator[Path]:
    """The JSON files that store paths (``applications.json`` is there only in a profile
    not opened since rows moved to the database). Not the copies of what was sent
    (``attempts/``, ``fills/``): those are kept exactly as they were, with their hashes."""
    yield from output.glob("jobs/*/run.json")
    yield from output.glob("jobs/*/packet.json")
    yield from output.glob("applications/*/fill.json")
    yield from output.glob("applications/_by_id/*/fill.json")
    yield from (path for path in data_files if path.is_file())


def _rebase_rows(db_file: Path, roots: tuple[Path, ...]) -> int:
    if not db_file.is_file():
        return 0
    changed = 0
    # Its own connection, closed at once: this is often not the profile in use, and an
    # open file could not be moved or deleted later on Windows.
    with (
        closing(sqlite3.connect(db_file, timeout=5.0, isolation_level=None)) as conn,
        db.transaction(conn),
    ):
        for (key,) in conn.execute("SELECT key FROM applications").fetchall():
            (doc,) = conn.execute("SELECT doc FROM applications WHERE key = ?", (key,)).fetchone()
            row, count = _rebased(json.loads(doc), roots)
            if count:
                doc = json.dumps(row)
                conn.execute("UPDATE applications SET doc = ? WHERE key = ?", (doc, key))
                changed += count
        if changed:
            db.bump(conn, "applications")
    return changed


def _rebase_file(path: Path, roots: tuple[Path, ...]) -> int:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0  # unreadable before the move too; nothing to repair
    content, count = _rebased(content, roots)
    if count:
        atomic.write_text(path, json.dumps(content, indent=2, ensure_ascii=False) + "\n")
    return count


def _rebased(value: Any, roots: tuple[Path, ...]) -> tuple[Any, int]:
    """``value`` with every path in it repaired, and how many were."""
    if isinstance(value, str):
        moved = _moved(value, roots)
        return (moved, 1) if moved and moved != value else (value, 0)
    if isinstance(value, dict):
        pairs = {key: _rebased(item, roots) for key, item in value.items()}
        return {key: item for key, (item, _) in pairs.items()}, sum(n for _, n in pairs.values())
    if isinstance(value, list):
        items = [_rebased(item, roots) for item in value]
        return [item for item, _ in items], sum(n for _, n in items)
    return value, 0


def _moved(value: str, roots: tuple[Path, ...]) -> str | None:
    """Where the file ``value`` names is now, or None when it is no stored path or the
    file did not come along."""
    if len(value) > 1000 or not _PATH.match(value):
        return None
    parts = [part for part in re.split(r"[\\/]+", value) if part]
    if ".." in parts:
        return None
    for index, part in enumerate(parts):
        rest = parts[index + 2:] if part == config.WORKSPACES_DIRNAME else []
        for root in roots if rest else ():
            if root.joinpath(*rest).exists():
                return str(root.joinpath(*rest))
    for index, part in enumerate(parts[:-1]):
        if part in _OUTPUT_FOLDERS and roots[0].joinpath(*parts[index:]).exists():
            return str(roots[0].joinpath(*parts[index:]))
    return None


def main() -> None:
    for entry in workspace.list_workspaces():
        print(f"{entry.label}: {rebase(entry.id)} file paths updated")


if __name__ == "__main__":
    main()
