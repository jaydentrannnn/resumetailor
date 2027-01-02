"""One profile's content as it travels between the home server and a laptop.

While a laptop is connected the server's copy is the main one, and the laptop keeps the
latest (`laptop_copy`). Both sides use this module to list, pack, check and write it.

**What is copied:** the resume, the templates, the application details with their files,
settings, evidence, the dictionary and the saved answers.

**What is not:** applications, runs and mail (each side has its own, `exchange` keeps them
in step), page-fit numbers (they belong to one computer's PDF program), AI model choices,
and backups. The Workday password is taken out before anything is counted or sent.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sqlite3
from collections.abc import Iterable, Mapping
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from pydantic import BaseModel, ValidationError

from resume_tailor import config, workspace
from resume_tailor.accounts import storage
from resume_tailor.apply.answers import answer_book, answer_memory
from resume_tailor.apply.answers import profile as applicant
from resume_tailor.content import (
    data,
    evidence_store,
    libraries,
    library_models,
    resume_versions,
    stored_paths,
)
from resume_tailor.infra import atomic
from resume_tailor.storage import db

from . import models

RESUME = "data/master_resume.json"
PROFILE = "data/applicant_profile.json"
SETTINGS = "data/settings.json"
ANSWERS = "answers.json"
VOCABULARY = "vocabulary.json"
#: The profile folder's own files, by their name in a copy, and what each must be.
_DATA: dict[str, type[BaseModel] | None] = {
    RESUME: data.MasterResume,
    PROFILE: applicant.ApplicantProfile,
    SETTINGS: None,
    "data/libraries.json": library_models.WorkspaceLibraryState,
    "data/evidence.json": evidence_store.Evidence,
    "data/inferred_tags.json": None,
}
#: Folders copied whole, except these parts of them.
_FOLDERS = ("data/files", "templates")
_NOT_COPIED = frozenset({"backups", "edit"})
_SUFFIXES = frozenset({".docx", ".json", ".pdf", ".png"})
_PASSWORD = "workday_password"
#: What one saved answer is, apart from its number in one computer's database.
_COLUMNS = (
    "kind", "label_norm", "ats", "options_digest", "label", "answer", "action",
    "canonical_key", "options", "profile_digest", "company", "source", "uses",
    "created_at", "updated_at",
)
_KEY = _COLUMNS[:4]


class BadCopy(ValueError):
    """What arrived is not a copy this app can use. The message is for the student."""


# ---- Reading ---------------------------------------------------------------------------


def _root(name: str, paths: Mapping[str, Path]) -> Path:
    """Where a copied name is on this computer."""
    first, _, rest = name.partition("/")
    return paths["DATA_DIR" if first == "data" else "TEMPLATES_DIR"] / rest


def _paths() -> Mapping[str, Path]:
    return {
        "DATA_DIR": config.DATA_DIR, "TEMPLATES_DIR": config.TEMPLATES_DIR,
        "OUTPUT_DIR": config.OUTPUT_DIR,
    }


def _files() -> dict[str, Path]:
    paths = _paths()
    found = {name: path for name in _DATA if (path := _root(name, paths)).is_file()}
    for folder in _FOLDERS:
        root = _root(folder, paths)
        for path in sorted(root.rglob("*")) if root.is_dir() else ():
            name = f"{folder}/{path.relative_to(root).as_posix()}"
            if path.is_file() and not path.is_symlink() and _allowed(name):
                found[name] = path
    if libraries.vocabulary_path().is_file():
        found[VOCABULARY] = libraries.vocabulary_path()
    return found


def _read(name: str, path: Path) -> bytes:
    content = path.read_bytes()
    if name == PROFILE:
        raw = json.loads(content)
        raw.pop(_PASSWORD, None)
        return _json(raw)
    return content


def _json(value: Any) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _conn(workspace_id: str | None = None) -> sqlite3.Connection:
    if workspace_id is None:
        return answer_memory._conn()
    return db.connect(db.db_path(config.workspace_paths(workspace_id)["DATA_DIR"]))


def answers() -> list[dict[str, Any]]:
    conn = _conn()
    answer_book.import_legacy(conn)
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM answer_memory ORDER BY {', '.join(_KEY)}"
    )
    return [dict(zip(_COLUMNS, row, strict=True)) for row in rows]


def key_of(answer: Mapping[str, Any]) -> str:
    return json.dumps([answer[column] for column in _KEY])


def read_all() -> dict[str, bytes]:
    """Every copied file of the active profile, by name."""
    content = {name: _read(name, path) for name, path in _files().items()}
    if rows := answers():
        content[ANSWERS] = _json(rows)
    return content


def rows_of(content: Mapping[str, bytes]) -> list[dict[str, Any]]:
    return json.loads(content.get(ANSWERS, b"[]"))


def blank(value: Any) -> bool:
    """Whether an application detail has no answer yet. "No" is an answer."""
    return value is None or value == "" or value == [] or value == {}


def hashes(content: Mapping[str, bytes]) -> dict[str, str]:
    return {name: hashlib.sha256(value).hexdigest() for name, value in content.items()}


def about(content: Mapping[str, bytes]) -> models.Content:
    """What the person is asked to choose between; an empty one is not worth keeping."""
    try:
        resume = data.MasterResume.model_validate_json(content.get(RESUME, b"{}"))
        name, entries = resume.contact.name, sum(len(s.entries) for s in resume.entry_sections)
    except ValidationError:
        name, entries = "", 0
    template = "templates/main_template.docx" in content
    filled = bool(json.loads(content.get(PROFILE, b"{}")).get("first_name"))
    if not (entries or template or filled or ANSWERS in content):
        return models.Content()
    kept = {n: h for n, h in hashes(content).items() if n not in (SETTINGS, VOCABULARY)}
    changed = [path.stat().st_mtime for path in _files().values()]
    return models.Content(
        digest=hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest(),
        name=name, entries=entries, template=template,
        changed_at=datetime.fromtimestamp(max(changed), UTC).isoformat(timespec="seconds")
        if changed else "",
    )


def pack(content: Mapping[str, bytes]) -> bytes:
    out = io.BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as archive:
        for name, value in sorted(content.items()):
            archive.writestr(name, value)
    packed = out.getvalue()
    if len(packed) > models.MAX_COPY_BYTES:
        raise BadCopy("This profile is too large to copy. Delete templates you no longer use.")
    return packed


# ---- Checking --------------------------------------------------------------------------


def _allowed(name: str) -> bool:
    if name in _DATA or name in (ANSWERS, VOCABULARY):
        return True
    path = PurePosixPath(name)
    folder = next((f for f in _FOLDERS if name.startswith(f + "/")), None)
    return (
        folder is not None and str(path) == name and path.suffix.lower() in _SUFFIXES
        and not any(
            part in ("", ".", "..") or part.strip(" .") != part
            or any(ch in '<>:"|?*\\' or ord(ch) < 32 for ch in part)
            for part in path.parts
        )
        and path.parts[len(PurePosixPath(folder).parts)] not in _NOT_COPIED
    )


def unpack(packed: bytes, expected: Mapping[str, str] | None = None) -> dict[str, bytes]:
    """The files in a packed copy, or `BadCopy`. ``expected``: the hashes they must have."""
    content: dict[str, bytes] = {}
    left = models.MAX_COPY_BYTES
    try:
        with ZipFile(io.BytesIO(packed)) as archive:
            members = archive.infolist()
            if len(members) > models.MAX_COPY_FILES:
                raise BadCopy("This copy has too many files.")
            for member in members:
                name = member.orig_filename
                if name in content or not _allowed(name):
                    raise BadCopy("This copy has a file the app does not know.")
                with archive.open(member) as source:
                    content[name] = source.read(left + 1)
                left -= len(content[name])
                if left < 0:
                    raise BadCopy("This copy is too large.")
    except (BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
        raise BadCopy("This copy is damaged.") from exc
    if expected is not None and hashes(content) != expected:
        raise BadCopy("This copy is incomplete.")
    _check(content)
    return content


def _check(content: Mapping[str, bytes]) -> None:
    """Every document must be one this version of the app can open."""
    try:
        for name, model in {**_DATA, VOCABULARY: library_models.UserVocabulary}.items():
            if name not in content:
                continue
            raw = json.loads(content[name])
            if not isinstance(raw, dict) or (name == PROFILE and raw.get(_PASSWORD)):
                raise BadCopy("This copy has a file the app cannot read.")
            if model is not None:
                model.model_validate(raw)
        for row in rows_of(content):
            check_answer(row)
    except (ValueError, TypeError, KeyError) as exc:  # a ValidationError is a ValueError
        if isinstance(exc, BadCopy):
            raise
        raise BadCopy("This copy has a file the app cannot read.") from exc


def check_answer(row: Mapping[str, Any]) -> None:
    if set(row) != set(_COLUMNS) or not all(
        isinstance(value, int if column == "uses" else str) for column, value in row.items()
    ):
        raise BadCopy("This copy has a saved answer the app cannot read.")
    if len(row["answer"]) > answer_memory.MAX_ANSWER_CHARS or len(row["label"]) > 4000:
        raise BadCopy("This copy has a saved answer that is too long.")


# ---- Writing ---------------------------------------------------------------------------


def write(content: Mapping[str, bytes], gone: Iterable[str] = ()) -> None:
    """Put checked files in place of the active profile's own. Callers hold
    `template_ops.LOCK` while nothing is being tailored."""
    with storage.holding(sum(map(len, content.values()))):
        _write(content, gone)


def _write(content: Mapping[str, bytes], gone: Iterable[str]) -> None:
    paths = _paths()
    for name in gone:
        if _allowed(name) and name not in (ANSWERS, VOCABULARY, RESUME, SETTINGS):
            _root(name, paths).unlink(missing_ok=True)
    for name, value in content.items():
        if name == ANSWERS:
            continue
        target = libraries.vocabulary_path() if name == VOCABULARY else _root(name, paths)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(target.name + ".new")
        staged.write_bytes(value)
        atomic.replace_with_retry(staged, target)
    if PROFILE in content:
        _at_home(paths)
    if RESUME in content:
        resume_versions.sync_external()
    libraries.reload()
    config.reload_calibration()


def _at_home(paths: Mapping[str, Path]) -> None:
    """Point the application details at this computer's copies of their files."""
    roots = (paths["OUTPUT_DIR"], paths["DATA_DIR"], paths["TEMPLATES_DIR"])
    stored_paths._rebase_file(_root(PROFILE, paths), roots)


def write_answers(
    rows: Iterable[Mapping[str, Any]], gone: Iterable[str] = (), *, everything: bool = False
) -> None:
    """Save answers. One changed here since stays, unless ``everything`` is replaced."""
    conn = _conn()
    marks = ", ".join("?" * len(_COLUMNS))
    changed = ", ".join(f"{column} = excluded.{column}" for column in _COLUMNS[4:])
    newer = "" if everything else " WHERE excluded.updated_at >= answer_memory.updated_at"
    with db.transaction(conn):
        if everything:
            conn.execute("DELETE FROM answer_memory")
        for key in gone:
            conn.execute(
                "DELETE FROM answer_memory WHERE "
                + " AND ".join(f"{column} = ?" for column in _KEY), json.loads(key),
            )
        conn.executemany(
            f"INSERT INTO answer_memory({', '.join(_COLUMNS)}) VALUES ({marks}) "
            f"ON CONFLICT({', '.join(_KEY)}) DO UPDATE SET {changed}{newer}",
            [[row[column] for column in _COLUMNS] for row in rows],
        )


# ---- The copy that was not kept ----------------------------------------------------------


def back_up() -> str:
    """Save the active profile's content as another profile and return its name."""
    with storage.holding(sum(path.stat().st_size for path in _files().values())):
        return _back_up()


def _back_up() -> str:
    source_id = config.active_workspace_id() or "default"
    label = workspace.resolve(source_id).label[:30]
    entry = _new_profile(f"{label} (before connecting)", source_id)
    try:
        source, copy = config.workspace_paths(source_id), config.workspace_paths(entry.id)
        for name in ("applicant_profile.json", "evidence.json", "inferred_tags.json"):
            if (source["DATA_DIR"] / name).is_file():
                shutil.copy2(source["DATA_DIR"] / name, copy["DATA_DIR"] / name)
        if (source["DATA_DIR"] / "files").is_dir():
            shutil.copytree(source["DATA_DIR"] / "files", copy["DATA_DIR"] / "files")
        _at_home(copy)
        rows = answers()
        # Its own connection, closed at once: the profile is not the one in use.
        db.connect(db.db_path(copy["DATA_DIR"]))
        with closing(sqlite3.connect(db.db_path(copy["DATA_DIR"]))) as conn, conn:
            conn.executemany(
                f"INSERT INTO answer_memory({', '.join(_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(_COLUMNS))})",
                [[row[column] for column in _COLUMNS] for row in rows],
            )
    except BaseException:
        db.close_under(config.workspace_paths(entry.id)["DATA_DIR"])
        workspace.delete(entry.id)
        raise
    return entry.label


def _new_profile(label: str, copy_from: str) -> workspace.WorkspaceEntry:
    for number in range(1, 100):
        try:
            return workspace.create(
                label if number == 1 else f"{label} {number}", copy_from=copy_from
            )
        except workspace.WorkspaceError as exc:
            if "already exists" not in str(exc):
                raise
    raise BadCopy("Delete an old profile first, so there is room for a backup.")
