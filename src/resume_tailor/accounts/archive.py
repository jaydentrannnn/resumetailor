"""Removing someone from a server: their work is kept for a year, their secrets are not.

`remove` packs their folders into one zip beside the account list, then deletes the
account, its sign-ins and the folders. Keys, the mailbox password and the text of their
emails are deleted first and are never in the zip. Nightly backups made before still hold
everything until they are rotated out.
"""

from __future__ import annotations

import logging
import os
import shutil
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from resume_tailor import config, workspace
from resume_tailor.accounts import acting, storage, store
from resume_tailor.storage import db

_log = logging.getLogger(__name__)

KEEP = timedelta(days=365)
#: The fence keeps every shared name that starts with "accounts" from everyone.
_FOLDER = "accounts_archives"
#: The cache is only answers that can be made again.
_ROOTS = ("DATA_ROOT", "TEMPLATES_ROOT", "OUTPUT_ROOT")
_SECRET_FILES = frozenset({
    "secrets.enc", "secrets.enc.tmp", ".secret_key", ".session_token", "extensions.json",
    "mail_inbox.json",
})


@dataclass(frozen=True)
class Archive:
    id: str
    name: str
    removed_at: str
    delete_on: str
    size: int


def _file(person_id: str) -> Path:
    return config.shared_dir() / _FOLDER / f"{person_id}.zip"


def _folders(person_id: str) -> list[Path]:
    return [Path(root) for root in
            {str(config.person_root(name, person_id)) for name in config._ROOT_NAMES}]


def _forget_secrets(person: store.Person) -> None:
    """Delete their keys and passwords, and the email text every profile keeps."""
    from resume_tailor.apply.funnel import mail_sync

    with acting.acting_as(person.id):
        for entry in workspace.list_workspaces():
            with config.use_context(config.context_for_workspace(entry.id)):
                mail_sync.forget()
                db.drop_deleted(db.connect(db.db_path(config.APPLICATIONS_PATH.parent)))
        db.close_all()
        for root, _, files in os.walk(config.DATA_ROOT):
            for name in _SECRET_FILES.intersection(files):
                (Path(root) / name).unlink()


def _pack(person: store.Person) -> int:
    """Write the zip and return its size. Nothing is deleted yet."""
    target = _file(person.id)
    partial = target.with_suffix(".partial")
    with store.private_files(), config.as_person(person.id):
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in _ROOTS:
                root = config.person_root(name, person.id)
                label = name.split("_")[0].lower()
                for path in sorted(root.rglob("*")) if root.is_dir() else ():
                    if path.is_file() and not path.is_symlink():
                        archive.write(path, f"{label}/{path.relative_to(root).as_posix()}")
        with partial.open("r+b") as done:
            os.fsync(done.fileno())
        partial.replace(target)
        return target.stat().st_size


def _delete_folders(person_id: str) -> None:
    """Delete what can be deleted, then raise the error of what could not."""
    failed = None
    with config.as_person(person_id):
        for folder in _folders(person_id):
            if folder.exists():
                db.close_under(folder)
                try:
                    shutil.rmtree(folder)
                except OSError as exc:
                    failed = exc
    if failed is not None:
        raise failed


def remove(person: store.Person) -> Archive:
    """Archive and delete one person. Nothing of theirs may still be running."""
    _forget_secrets(person)
    size = _pack(person)
    now = datetime.now(UTC)
    kept = Archive(person.id, person.name, now.isoformat(timespec="seconds"),
                   (now + KEEP).date().isoformat(), size)
    store.delete_person(person.id, archive=kept)
    acting.forget(person.id)
    storage.forget(person.id)
    try:
        _delete_folders(person.id)
    except OSError:  # a page that was still reading; `finish` deletes what is left
        _log.warning("some files of a removed person are left for the next clean-up")
    return kept


def finish() -> None:
    """Delete what is left of removed people's folders: the app stopped in the middle, or a
    task of theirs wrote one more file. Only ever those of a person who has an archive."""
    for kept in archives():
        try:
            _delete_folders(kept.id)
        except OSError:
            _log.exception("some files of a removed person could not be deleted")


def archives() -> list[Archive]:
    """Newest first."""
    with store._open() as conn:
        rows = conn.execute("SELECT * FROM archives ORDER BY removed_at DESC").fetchall()
    return [Archive(**dict(row)) for row in rows]


def delete(archive_id: str) -> Archive:
    """Delete one archive for good."""
    kept = next((kept for kept in archives() if kept.id == archive_id), None)
    if kept is None:
        raise store.AccountError("There is no such archive.")
    with store.private_files():
        _file(kept.id).unlink(missing_ok=True)
    try:  # the list entry is how `finish` knows whose folders to delete, so it goes last
        _delete_folders(kept.id)
    except OSError as exc:
        raise store.AccountError("Some of their files could not be deleted. Try again in a "
                                 "minute.") from exc
    with store._changing() as conn:
        conn.execute("DELETE FROM archives WHERE id=?", (kept.id,))
    return kept


def delete_old(today: str | None = None) -> None:
    """Delete the archives whose year is over."""
    today = today or datetime.now(UTC).date().isoformat()
    for kept in archives():
        if kept.delete_on <= today:
            try:
                delete(kept.id)
            except (OSError, store.AccountError):  # the others' year is over too
                _log.exception("could not delete an archive whose year is over")
            else:
                _log.info("deleted an archive whose year was over")
