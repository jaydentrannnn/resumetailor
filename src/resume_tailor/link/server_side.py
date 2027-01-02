"""The home server's half of the link: what the laptop may take and what it sends.

Used by `web/routes/link.py` only. The laptop always makes the call, so nothing here
knows where the laptop is. Results are in `server_results`.

A ready application is offered until the laptop says it has that run (`take`); a newer run
of the same row is offered again. Nothing else on the row changes when it is taken: it
stays ``ready`` here until the laptop reports what happened to it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import tempfile
import zipfile
from collections.abc import Iterator
from itertools import batched
from pathlib import Path

from pydantic import ValidationError

from resume_tailor import config, workspace
from resume_tailor.accounts import ai_access
from resume_tailor.apply.funnel import daily_rows, operations, preparation, store, store_models
from resume_tailor.infra import run_lock
from resume_tailor.pipeline import jd_input, runs
from resume_tailor.web import job_routing
from resume_tailor.web.schemas import ApplyOperationRequest, JobSettings

from . import copies, models

log = logging.getLogger(__name__)

#: A resume with warnings to read first is offered too: the laptop asks for that review.
_LAPTOP_SETTLES = frozenset({"resume_quality_ack_required"})
#: `run.json` report fields that name, or quote, a file on this computer.
_REPORT_PATHS = ("out_path", "calibration_source", "calibration_rejection", "warnings")
#: The folders of an absolute path in running text (never a URL's).
_FOLDERS = re.compile(
    r'(?<!\w)[A-Za-z]:[\\/](?:[^\\/:*?"<>|\r\n]+[\\/])*|(?<![\w:/])/(?:[^/\s:]+/)+'
)
#: Most rows one Prepare takes (`ApplyOperationRequest.application_ids`).
_MAX_PREPARE = 500


class CannotSend(RuntimeError):
    """This application has no finished run to send (message is for the laptop's log)."""


def status(app_version: str, *, content: bool = False) -> models.LinkStatus:
    workspace_id = config.active_workspace_id()
    return models.LinkStatus(
        app_version=app_version,
        workspace_id=workspace_id,
        workspace_label=workspace.resolve(workspace_id).label,
        content=copies.about(copies.read_all()) if content else None,
        ai=_ai(),
    )


def _ai() -> dict[models.Role, models.AiRoute]:
    """The model each of the laptop's requests would get, where this account has one."""
    found: dict[models.Role, models.AiRoute] = {}
    for role, purpose in (("light", "extract"), ("heavy", "answer")):
        try:
            with job_routing.pinned_role(role):
                backend = config.backend_for(purpose)
                if ai_access.refusal(backend):
                    continue
                if backend.credential_ref != ai_access.GRANTED and not config.api_key_for(purpose):
                    continue
        except (ValueError, RuntimeError):
            continue
        found[role] = models.AiRoute(
            provider=backend.origin or backend.provider, model=backend.model,
            effort=backend.effort,
        )
    return found


def _waiting() -> Iterator[store_models.Application]:
    """Ready rows whose run the laptop lacks or has as it was before an edit, newest first.
    The cheap half of `ready`: whether the run's files are complete is checked only for rows
    about to be offered."""
    rows = [
        app for app in store.rows_view().values()
        if app.status == "ready" and app.job_id and not app.archived_at
        and (
            app.link is None or app.link.run_id != app.job_id
            or app.link.run_revision != _revision(app.job_id)
        )
    ]
    yield from sorted(rows, key=store.status_at, reverse=True)


def _revision(run_id: str) -> str:
    """Names the run's files as they are now, without reading them."""
    try:
        folder = runs.run_dir(run_id)
        found = [
            (path.relative_to(folder).as_posix(), path.stat()) for path in folder.rglob("*")
            if path.name not in models.BUNDLE_SKIP and path.suffix != ".tmp"
        ]
    except (OSError, runs.UnknownRun):
        return ""
    state = sorted((name, stat.st_size, stat.st_mtime_ns) for name, stat in found)
    return hashlib.sha256(repr(state).encode()).hexdigest()[:32]


def _sendable(app: store_models.Application) -> bool:
    return set(preparation.check(app).reasons) <= _LAPTOP_SETTLES


def ready() -> models.ReadyResponse:
    answer = models.ReadyResponse()
    for app in _waiting():
        if not _sendable(app):
            continue
        if len(answer.applications) == models.MAX_ROWS:
            answer.more = True
            break
        answer.applications.append(models.ReadyApplication(
            server_id=app.source_job_id, run_id=app.job_id or "",
            revision=_revision(app.job_id or ""),
            canonical_key=app.canonical_key, company=app.company, role=app.role,
        ))
    return answer


def _run_files(run_dir: Path) -> dict[str, bytes]:
    """The run folder's files by their name in the zip, without this computer's paths."""
    files: dict[str, bytes] = {}
    total = 0
    for path in sorted(run_dir.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        name = path.relative_to(run_dir).as_posix()
        if name in models.BUNDLE_SKIP or path.suffix == ".tmp":
            continue
        content = path.read_bytes()
        if name == "run.json":
            content = _without_paths(content)
        files[models.BUNDLE_RUN + name] = content
        total += len(content)
        if total > models.MAX_BUNDLE_BYTES or len(files) > models.MAX_BUNDLE_FILES:
            raise CannotSend(f"run {run_dir.name} is too large to send")
    return files


def _without_paths(run_json: bytes) -> bytes:
    """The run record with file names only, where its report names files here."""

    def strip(value: object) -> object:
        if isinstance(value, list):
            return [strip(item) for item in value]
        return _FOLDERS.sub("", value) if isinstance(value, str) else value

    run = json.loads(run_json)
    report = run.get("report")
    for name in _REPORT_PATHS if isinstance(report, dict) else ():
        if name in report:
            report[name] = strip(report[name])
    return json.dumps(run, indent=2, ensure_ascii=False).encode()


def write_bundle(app: store_models.Application) -> Path:
    """``bundle.zip`` for the row's current run, in a temporary file the caller deletes."""
    if app.status != "ready" or not app.job_id or not _sendable(app):
        raise CannotSend("this application has no finished resume to send")
    run_dir = runs.run_dir(app.job_id)
    with run_lock.of(run_dir):  # never half of a re-rendered resume
        files = _run_files(run_dir)
    jd = Path(app.jd_text_path) if app.jd_text_path else run_dir / "jd.txt"
    files[models.BUNDLE_JD] = jd.read_bytes() if jd.is_file() else b""
    manifest = models.BundleManifest(
        server_id=app.source_job_id,
        run_id=app.job_id,
        row=app.model_dump(mode="json", include=set(models.ROW_FIELDS)),
        files={name: hashlib.sha256(content).hexdigest() for name, content in files.items()},
    )
    with tempfile.NamedTemporaryFile(prefix="rt-bundle-", suffix=".zip", delete=False) as tmp:
        target = Path(tmp.name)
    try:
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(models.BUNDLE_MANIFEST, manifest.model_dump_json(indent=2))
            for name, content in files.items():
                archive.writestr(name, content)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def take(server_id: str, run_id: str, revision: str = "") -> models.ServerRow:
    """The laptop has ``run_id`` on its disk, as it was at ``revision``.

    Raises:
        store.StaleApplication: When the server has no such row.
    """

    def taken(app: store_models.Application) -> None:
        link = app.link or store_models.LinkState()
        link.run_id, link.run_revision = run_id, revision
        link.taken_at = store_models._now_iso()
        app.link = link

    return server_row(store.update(server_id, taken))


def server_row(app: store_models.Application) -> models.ServerRow:
    return models.ServerRow(
        server_id=app.source_job_id,
        status=app.status,
        run_id=app.job_id or "",
        error=(app.error or "")[:500],
        note=app.status_history[-1].note[:500] if app.status_history else "",
    )


def check(server_ids: list[str]) -> models.RowsResponse:
    answer = models.RowsResponse()
    # One pass over the rows: the laptop asks about all its open rows every minute, and
    # when it connects about many this server never had.
    rows = store.rows_view()
    index = store.build_index(rows)
    known = {ref[1]: index.by_canonical[key] for ref, key in reversed(index.by_source_ref.items())}
    known.update(index.by_canonical)
    known.update(rows)
    known.update({app.source_job_id: app for app in rows.values()})
    for server_id in server_ids:
        app = known.get(server_id)
        row = server_row(app) if app else models.ServerRow(server_id=server_id, known=False)
        row.server_id = server_id  # the id it asked for, whatever alias it is
        answer.rows.append(row)
    return answer


# --- Postings captured on the laptop ---------------------------------------------------


def receive_postings(postings: list[models.PostingUp]) -> models.PostingsResponse:
    """Track each posting, then start Prepare for those that asked for it."""
    results: dict[str, models.PostingResult] = {}
    for posting in postings:
        result = results[posting.laptop_id] = models.PostingResult(laptop_id=posting.laptop_id)
        try:
            app = _track(posting)
        except ValidationError:
            result.error = "The server could not read this posting."
            continue
        except jd_input.JdInputError as exc:
            result.error = str(exc)
            continue
        result.server_id, result.status = app.source_job_id, app.status
    start_wanted()
    return models.PostingsResponse(results=list(results.values()))


def _track(posting: models.PostingUp) -> store_models.Application:
    """The server's row for this posting: the one it already has, or a new one."""
    sent = store_models.Application.model_validate(
        {name: value for name, value in posting.row.items() if name in models.ROW_FIELDS}
    )
    text = jd_input.from_text(posting.jd_text, "laptop") if posting.jd_text.strip() else None
    # Found by the laptop's id too from now on; a description it read itself is used as it
    # is (`daily_rows._captured_jd`), since this server may not be able to open the page.
    refs = [*sent.source_refs, _ref(sent, sent.source), *([_ref(sent, "laptop")] if text else [])]
    existing = _find(sent)
    if existing is None:
        new = sent.model_copy(deep=True)
        for ref in refs:
            store.add_source_ref(new, ref)
        _want(new, posting)
        _add_jd(new, text)
        store.set_status(new, "jd_fetched" if text else "discovered", note="sent from the laptop")
        if store.add(new):
            return new

    def add(app: store_models.Application) -> None:
        for ref in refs:
            store.add_source_ref(app, ref)
        if app.status in store_models.SETTLED_STATUSES:
            return
        if text is not None and (posting.prepare or not app.jd_text_path):
            app.posting_guard = sent.posting_guard
            _add_jd(app, text)
            app.capture_stub = False
        # Asking for a resume is a decision about this job: it undoes the server's own
        # screen-out, as Prepare after Restore does in the app.
        if posting.prepare:
            app.archived_at = None
            _want(app, posting)

    key = existing.source_job_id if existing else store_models._registry_key(sent)
    return store.update(key, add)


def _ref(sent: store_models.Application, source: str) -> store_models.SourceRef:
    return store_models.SourceRef(source=source, source_job_id=sent.source_job_id)


def _find(sent: store_models.Application) -> store_models.Application | None:
    """By the posting's own key, else by where it was seen: a source's id alone (often a
    short number) could name another source's job. The extension is the exception: it notes
    the employer's page of a job-board posting by that page's own key."""
    index = store.build_index(store.rows_view())
    seen = [(ref.source, ref.source_job_id) for ref in (sent, *sent.source_refs)]
    keys = [
        store_models._registry_key(sent),
        *(source_job_id for source, source_job_id in seen if source == "extension"),
        *(index.by_source_ref.get(ref, "") for ref in seen),
    ]
    return next((index.by_canonical[key] for key in keys if key in index.by_canonical), None)


def _add_jd(app: store_models.Application, text: jd_input.JdText | None) -> None:
    """Save the description. It was cleaned once on the laptop, so what the guard found
    then is on the row; cleaning it again here finds only what was left in."""
    if text is not None:
        daily_rows.save_jd(app, text.text, app.posting_guard or text.guard)


def _want(app: store_models.Application, posting: models.PostingUp) -> None:
    """Remember the Prepare the laptop asked for, until it starts: the laptop may be closed
    by the time the server is free. A finished resume is offered by `ready` as it is."""
    if not posting.prepare or (app.status == "ready" and not posting.force and _sendable(app)):
        return
    app.link = app.link or store_models.LinkState()
    app.link.wanted = "force" if posting.force else "prepare"


def start_wanted() -> None:
    """Start the Prepares the laptop asked for. What cannot start now (the nightly run is
    busy, the row is in another task) waits for the scheduler's next call."""
    for wanted in ("prepare", "force"):
        rows = [
            app.source_job_id for app in store.rows_view().values()
            if app.link and app.link.wanted == wanted and not app.archived_at
            and app.status not in store_models.SETTLED_STATUSES
        ]
        free = [server_id for server_id in rows if not operations.row_busy(server_id)]
        for batch in batched(free, _MAX_PREPARE, strict=False):
            if not _start_prepare(list(batch), force=wanted == "force"):
                return
            for server_id in batch:
                store.update(server_id, _started)


def _started(app: store_models.Application) -> None:
    if app.link:
        app.link.wanted = ""


def _start_prepare(server_ids: list[str], *, force: bool) -> bool:
    saved = JobSettings.model_validate(workspace.load_settings()["defaults"]).apply
    try:
        operations.start(ApplyOperationRequest(
            action="prepare",
            application_ids=server_ids,
            force_prepare=force,
            model_provider=saved.model_provider,
            model_name=saved.model_name,
            model_selection=saved.model_selection,
        ), replace_taken=True)
    except RuntimeError as exc:
        log.info("the laptop's Prepare waits: %s", exc)
        return False
    except ValueError as exc:  # every row was closed or archived since: nothing to do
        log.info("the laptop's Prepare was dropped: %s", exc)
    return True
