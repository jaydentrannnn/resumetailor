"""Send laptop changes before asking which work is still open on the server.

A problem with one application never holds up the others: it is counted, kept on that row
(`_miss`), and tried again on the next pass. Only a problem with the connection itself
(`Problem.ends_pass`) ends a pass.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import batched
from pathlib import Path

from pydantic import BaseModel

from resume_tailor.apply.funnel import operations, store
from resume_tailor.apply.funnel.store_models import (
    REVIEW_STATUSES,
    TERMINAL_STATUSES,
    Application,
    LinkState,
    _now_iso,
)

from . import bundles, models
from .remote import Problem, Remote

_ROW_PROBLEM = "This application couldn’t be synced. We’ll try again."
_NO_DESCRIPTION = "Open the job with the browser extension first, so its description is saved."
_FINISHED = "It is already finished."
_IN_REVIEW = "Finish or skip the form that is waiting for your review first."


def missed_message(count: int) -> str:
    if not count:
        return ""
    return f"{count} application{'s' if count > 1 else ''} couldn’t be synced. We’ll try again."


def _miss(remote: Remote, row_id: str, message: str = _ROW_PROBLEM) -> None:
    remote.missed.add(row_id)
    row = store.get(row_id)
    if row and (row.link or LinkState()).problem != message:
        row.link = row.link or LinkState()
        row.link.problem = message
        store.upsert(row)


def _ask[T: BaseModel](remote: Remote, path: str, model: type[T], body: BaseModel) -> T | None:
    """The answer about one batch, or None when the server could not handle that batch."""
    try:
        return remote.request(path, model, body)
    except Problem as exc:
        if exc.ends_pass:
            raise
        return None


def _each[T, R](
    remote: Remote, rows: list[T], row_id: Callable[[T], str], make: Callable[[T], R]
) -> list[tuple[T, R]]:
    """``make(row)`` for the rows where it works; the others are missed."""
    made = []
    for row in rows:
        try:
            made.append((row, make(row)))
        except Exception:  # noqa: BLE001 - a missing file or an unreadable field
            _miss(remote, row_id(row))
    return made


def _key(row: Application) -> str:
    """The store's own key: looking a row up by its source id scans every row."""
    return row.canonical_key or row.source_job_id


def pending(row: Application) -> int:
    if not row.link or not row.link.server_id:
        return 0
    return max(0, len(row.status_history) - row.link.sent_changes)


def match(remote: Remote) -> None:
    """Link the applications both sides already had, e.g. because the server started from a
    copy of this laptop's data."""
    keys = {
        r.source_job_id: _key(r)
        for r in store.rows_view().values()
        if not (r.link and r.link.server_id)
    }
    for batch in batched(keys, models.MAX_ROWS, strict=False):
        answer = _ask(
            remote, "check", models.RowsResponse, models.CheckRequest(server_ids=list(batch))
        )
        known = {r.server_id: r for r in answer.rows if r.known} if answer else {}

        def link(row: Application, known: dict = known) -> None:
            bundles.link_row(row, row.source_job_id, known[row.source_job_id].status or "")

        store.update_many([keys[i] for i in batch if i in known], link)


def _record(remote: Remote, row_id: str, reply: models.ServerRow, sent: int | None = None) -> None:
    """Keep the server's answer about one row; ``sent`` is how much of its history it has."""
    row = store.get(row_id)
    if not row or not row.link or row.link.server_id != reply.server_id:
        return
    link = row.link
    before = link.model_copy()
    if sent is not None:
        link.sent_changes = sent
    link.other_status = reply.status or ""
    link.problem = remote.safe_text(reply.error)
    if not reply.known:
        link.server_id = ""
        link.sent_changes = 0
    if link != before:
        store.upsert(row)
    if reply.known and reply.status and _says_more(row, reply.status):
        _close(row_id, reply.status)


def _says_more(row: Application, status: str) -> bool:
    """Whether the server's status closes this row here."""
    if row.status in {"filling", status} or pending(row):
        return False
    if models.CLOSING_RANK.get(status, 0) >= models.CLOSING_RANK["submitted"]:
        # A fact, e.g. from a confirmation email. Nothing is pending, so the server has
        # weighed this row's own answer already: of two employer's answers its one is the later.
        return models.CLOSING_RANK[status] >= models.CLOSING_RANK.get(row.status, -1)
    # A screened-out posting stays so on the server until the Prepare asked for starts.
    return (
        status == "skipped" or (status == "screened_out" and not row.link.requested_at)
    ) and not bundles.protected(row)


def _close(row_id: str, status: str) -> None:
    try:
        with operations.rows_idle([row_id]):
            row = store.get(row_id)
            if not row or not row.link or not _says_more(row, status):
                return
            was_open = row.status not in TERMINAL_STATUSES
            # Sent back like any other change, so that undoing it here counts there too.
            store.set_status(row, status, "Updated on your home server")
            if was_open:
                row.archived_at = row.archived_at or _now_iso()
            row.link.requested_at = ""
            store.upsert(row)
    except RuntimeError:  # An Apply task has the row: the next pass closes it.
        return


def _result(row: Application) -> models.ResultUp:
    first = row.link.sent_changes
    return models.ResultUp(
        server_id=row.link.server_id,
        run_id=row.link.run_id,
        changes=[
            models.StatusUp(
                change_id=models.change_id(i, entry.status, entry.at),
                status=entry.status,
                at=entry.at,
                note=entry.note[:2000],
            )
            for i, entry in enumerate(row.status_history[first : first + 40], first)
        ],
    )


def results(remote: Remote) -> None:
    # A retry uses the very same indices even if a new change landed during the call.
    rows = [r for r in store.rows_view().values() if pending(r)]
    while rows:
        again = []
        # Bound even a long timeline with many full-length notes below the API's 10 MB.
        for batch in batched(rows, min(16, models.MAX_ROWS), strict=False):
            outgoing = _each(remote, batch, _key, _result)
            if not outgoing:
                continue
            body = models.ResultsRequest(results=[sent for _, sent in outgoing])
            answer = _ask(remote, "results", models.RowsResponse, body)
            replies = {item.server_id: item for item in answer.rows} if answer else {}
            for old, sent in outgoing:
                reply = replies.get(sent.server_id)
                if not reply:  # The server could not apply it, so nothing was sent.
                    _miss(remote, _key(old))
                    continue
                _record(remote, _key(old), reply, old.link.sent_changes + len(sent.changes))
                row = store.get(_key(old))
                if row and pending(row):
                    again.append(row)
        rows = again


def _unasked(row: Application) -> bool:
    """Whether the server should hear of this row by itself: a capture, which it prepares at
    night, and anything sent, since the server reads the job mail about it."""
    if row.capture_stub or (row.link and row.link.server_id):
        return False
    return (
        _was_sent(row)
        or row.source == "extension"
        or any(ref.source == "extension" for ref in row.source_refs)
    )


def _was_sent(row: Application) -> bool:
    return models.CLOSING_RANK.get(row.status, 0) >= models.CLOSING_RANK["submit_unconfirmed"]


def _posting(row: Application, prepare: bool, force: bool) -> models.PostingUp:
    path = Path(row.jd_text_path) if row.jd_text_path else None
    # An old application is worth sending without its description, a new one is not.
    jd = path.read_text("utf-8") if path and (path.is_file() or not _was_sent(row)) else ""
    return models.PostingUp(
        laptop_id=row.source_job_id,
        row=row.model_dump(mode="json", include=set(models.ROW_FIELDS)),
        jd_text=jd,
        prepare=prepare,
        force=force,
    )


def _not_sendable(row: Application) -> str:
    """Why the server cannot prepare this row for us ("" = it can)."""
    if row.capture_stub:
        return _NO_DESCRIPTION
    if row.status in TERMINAL_STATUSES:
        return _FINISHED
    # Its new resume could not replace the one in the open form.
    return _IN_REVIEW if row.status in REVIEW_STATUSES else ""


def postings(
    remote: Remote, ids: list[str] | None = None, *, force: bool = False
) -> tuple[int, str]:
    """Send what the server does not know (`_unasked`), or with ``ids`` ask it to prepare
    these rows.

    Returns how many it accepted and why it did not take one of the others.
    """
    prepare = ids is not None
    reasons: list[str] = []
    if ids is None:
        rows = [r for r in store.rows_view().values() if _unasked(r)]
    else:
        chosen = [r for key in ids if (r := store.get(key)) is not None]
        reasons += [reason for r in chosen if (reason := _not_sendable(r))]
        rows = [r for r in chosen if not _not_sendable(r)]
    sent = 0
    # The web API caps a request at 10 MB. A full JD may be 200,000 characters.
    for batch in batched(rows, min(10, models.MAX_ROWS), strict=False):
        outgoing = _each(remote, batch, _key, lambda r: _posting(r, prepare, force))
        if not outgoing:
            continue
        body = models.PostingsRequest(postings=[posting for _, posting in outgoing])
        answer = _ask(remote, "postings", models.PostingsResponse, body)
        replies = {item.laptop_id: item for item in answer.results} if answer else {}
        for old, _ in outgoing:
            reply = replies.get(old.source_job_id)
            if not reply:
                _miss(remote, _key(old))
                continue
            _accepted(remote, _key(old), reply, prepare)
            sent += bool(reply.server_id)
            if not reply.server_id:
                reasons.append(remote.safe_text(reply.error))
    return sent, next(filter(None, reasons), _ROW_PROBLEM)


def _accepted(remote: Remote, row_id: str, reply: models.PostingResult, prepare: bool) -> None:
    row = store.get(row_id)
    if not row:
        return
    link = (row.link or LinkState()).model_copy()
    link.problem = remote.safe_text(reply.error)
    link.other_status = reply.status or ""
    if reply.server_id:
        link.server_id = reply.server_id
        if prepare:
            link.requested_at = _now_iso()
    if link != row.link:
        row.link = link
        store.upsert(row)


def check(remote: Remote) -> None:
    """How the server sees the open rows, and the sent ones: it reads the job mail."""
    rows = [
        r
        for r in store.rows_view().values()
        if r.link
        and r.link.server_id
        and r.status != "skipped"
    ]
    for batch in batched(rows, models.MAX_ROWS, strict=False):
        body = models.CheckRequest(server_ids=[r.link.server_id for r in batch])
        answer = _ask(remote, "check", models.RowsResponse, body)
        replies = {item.server_id: item for item in answer.rows} if answer else {}
        for old in batch:
            if reply := replies.get(old.link.server_id):
                _record(remote, _key(old), reply)
            else:
                _miss(remote, _key(old))


def receive(remote: Remote, waiting: Callable[[int], None]) -> None:
    """Take what is ready. ``waiting`` hears how many are still on the server."""
    seen = set()
    while True:
        page = remote.request("ready", models.ReadyResponse)
        left = len(page.applications)
        waiting(left)
        advanced = False
        for ready in page.applications[: models.MAX_ROWS]:
            key = (ready.server_id, ready.run_id)
            if key in seen:
                continue
            seen.add(key)
            try:
                if bundles.take(remote, ready):
                    advanced = True
                    left -= 1
            except Exception as exc:  # noqa: BLE001 - a broken bundle can fail in many ways
                if isinstance(exc, Problem) and exc.ends_pass:
                    raise
                row = bundles.match(ready, ready.canonical_key)
                _miss(remote, _key(row) if row else ready.server_id)
        if not page.more or not advanced:
            waiting(left)
            return


def forget_requests() -> None:
    """After a disconnect nothing is being prepared elsewhere any more."""
    for old in list(store.rows_view().values()):
        if old.link and old.link.requested_at and (row := store.get(_key(old))) and row.link:
            row.link.requested_at = ""
            store.upsert(row)
