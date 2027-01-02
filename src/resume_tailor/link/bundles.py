"""Read a ready application into private staging, then publish the whole run at once."""

from __future__ import annotations

import hashlib
import io
import ntpath
import stat
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from pydantic import BaseModel

from resume_tailor.apply.funnel import daily_rows, operations, packet, store
from resume_tailor.apply.funnel.store_models import (
    REVIEW_STATUSES,
    TERMINAL_STATUSES,
    Application,
    LinkState,
)
from resume_tailor.infra import atomic, run_lock
from resume_tailor.pipeline import runs

from . import models
from .remote import Problem, Remote, application_path


class _Run(BaseModel):
    job_id: str = ""
    report: dict | None = None
    metadata: dict | None = None


def _check_name(entry: ZipInfo) -> None:
    name = entry.orig_filename
    parts = name.split("/")
    kind = stat.S_IFMT(entry.external_attr >> 16)
    if (
        name != entry.filename
        or kind not in {0, stat.S_IFREG}
        or entry.external_attr & 0x400  # Windows reparse point
        or any(
            not p or p in {".", ".."} or "\\" in p or ":" in p or ntpath.isreserved(p)
            for p in parts
        )
    ):
        raise Problem()
    if name in {models.BUNDLE_MANIFEST, models.BUNDLE_JD}:
        return
    if not name.startswith(models.BUNDLE_RUN) or parts[-1].lower() in models.BUNDLE_SKIP:
        raise Problem()


def _unpack(data: bytes, folder: Path, ready: models.ReadyApplication) -> Application:
    hashes = {}
    seen = set()
    remaining = models.MAX_BUNDLE_BYTES
    with ZipFile(io.BytesIO(data)) as archive:
        for entry in archive.infolist():
            _check_name(entry)
            name = entry.filename
            # The limit is on the run's files; the manifest and the JD come on top.
            if len(seen) >= models.MAX_BUNDLE_FILES + 2 or name.casefold() in seen:
                raise Problem()
            seen.add(name.casefold())
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(entry) as source, target.open("xb") as output:
                while chunk := source.read(64 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise Problem()
                    digest.update(chunk)
                    output.write(chunk)
            if name != models.BUNDLE_MANIFEST:
                hashes[name] = digest.hexdigest()

    manifest = models.BundleManifest.model_validate_json(
        (folder / models.BUNDLE_MANIFEST).read_bytes()
    )
    if (
        "link_version" not in manifest.model_fields_set
        or manifest.link_version != models.LINK_VERSION
    ):
        raise Problem("version")
    if (
        manifest.server_id != ready.server_id
        or manifest.run_id != ready.run_id
        or hashes != manifest.files
        or models.BUNDLE_JD not in hashes
    ):
        raise Problem()
    run = _Run.model_validate_json((folder / models.BUNDLE_RUN / "run.json").read_bytes())
    if run.job_id and run.job_id != ready.run_id:
        raise Problem()
    posting = Application.model_validate(
        {k: v for k, v in manifest.row.items() if k in models.ROW_FIELDS}
    )
    if posting.source_job_id != ready.server_id:
        raise Problem()
    return posting


def match(ready: models.ReadyApplication, canonical: str) -> Application | None:
    rows = store.rows_view().values()
    for row in rows:
        if row.link and row.link.server_id == ready.server_id:
            return store.get(row.source_job_id)
    return (store.get(canonical) if canonical else None) or store.get(ready.server_id)


def link_row(row: Application, server_id: str, status: str) -> None:
    """Remember the server's copy of ``row``. Its history is sent when the two differ."""
    row.link = row.link or LinkState()
    row.link.server_id = server_id
    row.link.other_status = status
    row.link.sent_changes = len(row.status_history) if row.status == status else 0


def protected(row: Application) -> bool:
    return bool(
        row.archived_at
        or row.status == "filling"
        or row.status in REVIEW_STATUSES
        or row.status in TERMINAL_STATUSES
    )


def _publish(staged: Path, destination: Path, *, edited: bool) -> None:
    """Move the run into place. ``edited``: it is the run this row has, changed since."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        staged.rename(destination)
        return
    # A crash after the rename but before the row write, or a shared run. Never
    # overwrite a different local run just because the server picked the same id.
    if destination.is_symlink() or destination.is_junction():
        raise Problem()
    for path in staged.rglob("*"):
        other = destination / path.relative_to(staged)
        if other.is_symlink() or other.is_junction():
            raise Problem()
        if not path.is_file() or (other.is_file() and other.read_bytes() == path.read_bytes()):
            continue
        if not edited:
            raise Problem()
        other.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace_with_retry(path, other)


def _install(ready: models.ReadyApplication, folder: Path, destination: Path, data: bytes) -> bool:
    incoming = _unpack(data, folder, ready)
    jd = (folder / models.BUNDLE_JD).read_text("utf-8")
    row = match(ready, incoming.canonical_key) or incoming
    if protected(row):
        return False
    with ExitStack() as stack:
        try:
            stack.enter_context(operations.rows_idle([row.source_job_id]))
        except RuntimeError:
            return False
        else:
            row = store.get(row.source_job_id) or incoming
            if protected(row):
                return False
            with run_lock.of(destination):  # a fill may be reading it
                _publish(
                    folder / models.BUNDLE_RUN, destination, edited=row.job_id == ready.run_id
                )
                packet.write_packet(ready.run_id)
            daily_rows.save_jd(row, jd, incoming.posting_guard)
            row.capture_stub = False
            row.job_id = ready.run_id
            row.reused_from_job_id = None
            row.error = None
            row.screen = incoming.screen or row.screen
            row.resume_ack_revision = incoming.resume_ack_revision
            row.resume_ack_at = incoming.resume_ack_at
            daily_rows.adopt_run_coverage(row, daily_rows.run_coverage(ready.run_id))
            row.link = row.link or LinkState()
            row.link.server_id = ready.server_id
            row.link.run_id, row.link.run_revision = ready.run_id, ready.revision
            row.link.other_status = "ready"
            row.link.requested_at = row.link.problem = ""
            store.set_status(row, "ready", "Received from your home server")
            store.upsert(row)
    return True


def take(remote: Remote, ready: models.ReadyApplication) -> bool:
    path = application_path(ready.server_id)
    taken = models.TakenRequest(run_id=ready.run_id, revision=ready.revision)
    destination = runs.run_dir(ready.run_id)
    row = match(ready, ready.canonical_key)
    if row and not (row.link and row.link.server_id):
        # Even when the run is not wanted: the server must hear it was finished here.
        link_row(row, ready.server_id, "ready")
        store.upsert(row)
    if (
        row and row.job_id == ready.run_id and (destination / "run.json").is_file()
        and row.link.run_revision == ready.revision
    ):
        if row.link.run_id != ready.run_id:
            row.link.run_id = ready.run_id
            store.upsert(row)
    else:
        if row and (protected(row) or operations.row_busy(row.source_job_id)):
            return False
        destination.parent.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination.parent.parent) as work:
            folder = Path(work)
            if not _install(ready, folder, destination, remote.read(f"{path}/bundle.zip")):
                return False
    remote.read(f"{path}/taken", taken)
    return True
