"""Send laptop changes before asking which work is still open on the server."""

from __future__ import annotations

from itertools import batched
from pathlib import Path

from resume_tailor.apply.funnel import operations, store
from resume_tailor.apply.funnel.store_models import (
    TERMINAL_STATUSES,
    Application,
    LinkState,
    _now_iso,
)

from . import bundles, models
from .remote import Problem, Remote


def pending(row: Application) -> int:
    if not row.link or not row.link.server_id:
        return 0
    return max(0, len(row.status_history) - row.link.sent_changes)


def _record(remote: Remote, row: Application, reply: models.ServerRow, sent: int = 0) -> None:
    link = row.link
    if not link or link.server_id != reply.server_id:
        raise Problem()
    before = link.model_copy()
    link.sent_changes += sent
    link.other_status = reply.status or ""
    link.problem = remote.safe_text(reply.error)
    if not reply.known:
        link.server_id = ""
        link.sent_changes = 0
    elif (
        (reply.status in TERMINAL_STATUSES or reply.status == "screened_out")
        and (
            not bundles.protected(row)
            or (reply.status == "submitted" and row.status in TERMINAL_STATUSES)
        )
        and row.status != reply.status
        and not pending(row)
    ):
        if not operations.row_busy(row.source_job_id):
            store.set_status(row, reply.status, "Updated on your home server")
            row.archived_at = row.archived_at or _now_iso()
            link.requested_at = ""
            link.sent_changes = len(row.status_history)
    if link != before:
        store.upsert(row)


def results(remote: Remote) -> None:
    # A retry uses the very same indices even if a new change landed during the call.
    rows = [r for r in store.rows_view().values() if pending(r)]
    while rows:
        again = []
        # Bound even a long timeline with many full-length notes below the API's 10 MB.
        for batch in batched(rows, min(16, models.MAX_ROWS), strict=False):
            outgoing = []
            for row in batch:
                first = row.link.sent_changes
                changes = [
                    models.StatusUp(
                        change_id=models.change_id(i, entry.status, entry.at),
                        status=entry.status,
                        at=entry.at,
                        note=entry.note[:2000],
                    )
                    for i, entry in enumerate(row.status_history[first : first + 40], first)
                ]
                outgoing.append(
                    models.ResultUp(
                        server_id=row.link.server_id,
                        run_id=row.link.run_id,
                        changes=changes,
                    )
                )
            answer = remote.request(
                "results", models.RowsResponse, models.ResultsRequest(results=outgoing)
            )
            replies = {item.server_id: item for item in answer.rows}
            for old, sent in zip(batch, outgoing, strict=True):
                reply = replies.get(sent.server_id)
                if not reply:
                    raise Problem()
                row = store.get(old.source_job_id)
                if not row or not row.link or row.link.server_id != sent.server_id:
                    continue
                _record(remote, row, reply, len(sent.changes))
                if pending(row):
                    again.append(row)
        rows = again


def _posting(row: Application, prepare: bool, force: bool) -> models.PostingUp:
    jd = Path(row.jd_text_path).read_text("utf-8") if row.jd_text_path else ""
    return models.PostingUp(
        laptop_id=row.source_job_id,
        row=row.model_dump(mode="json", include=set(models.ROW_FIELDS)),
        jd_text=jd,
        prepare=prepare,
        force=force,
    )


def postings(remote: Remote, ids: list[str] | None = None, *, force: bool = False) -> int:
    prepare = ids is not None
    if ids is None:
        rows = [
            r
            for r in store.rows_view().values()
            if not (r.link and r.link.server_id)
            and (r.source == "extension" or any(s.source == "extension" for s in r.source_refs))
        ]
    else:
        rows = [r for key in ids if (r := store.get(key)) is not None]
    sent = 0
    # The web API caps a request at 10 MB. A full JD may be 200,000 characters.
    for batch in batched(
        (r for r in rows if not r.capture_stub), min(10, models.MAX_ROWS), strict=False
    ):
        body = models.PostingsRequest(postings=[_posting(r, prepare, force) for r in batch])
        answer = remote.request("postings", models.PostingsResponse, body)
        replies = {item.laptop_id: item for item in answer.results}
        for old in batch:
            reply = replies.get(old.source_job_id)
            if not reply:
                raise Problem()
            row = store.get(old.source_job_id)
            if not row:
                continue
            link = row.link or LinkState()
            link.problem = remote.safe_text(reply.error)
            link.other_status = reply.status or ""
            if prepare:
                link.requested_at = _now_iso()
            if reply.server_id:
                link.server_id = reply.server_id
                sent += 1
            row.link = link
            store.upsert(row)
    return sent


def check(remote: Remote) -> None:
    rows = [
        r
        for r in store.rows_view().values()
        if r.link and r.link.server_id and r.status not in TERMINAL_STATUSES
    ]
    for batch in batched(rows, models.MAX_ROWS, strict=False):
        body = models.CheckRequest(server_ids=[r.link.server_id for r in batch])
        answer = remote.request("check", models.RowsResponse, body)
        replies = {item.server_id: item for item in answer.rows}
        for old in batch:
            reply = replies.get(old.link.server_id)
            if not reply:
                raise Problem()
            if row := store.get(old.source_job_id):
                _record(remote, row, reply)


def receive(remote: Remote) -> None:
    seen = set()
    while True:
        page = remote.request("ready", models.ReadyResponse)
        if len(page.applications) > models.MAX_ROWS:
            raise Problem()
        advanced = False
        for ready in page.applications:
            key = (ready.server_id, ready.run_id)
            if key not in seen:
                seen.add(key)
                advanced |= bundles.take(remote, ready)
        if not page.more or not advanced:
            return
