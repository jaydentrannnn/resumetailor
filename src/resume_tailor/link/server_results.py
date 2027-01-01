"""What happened on the laptop, applied to the server's row.

The laptop sends its status timeline; each entry is applied once (`LinkState.received`),
so a batch sent again after a lost answer changes nothing. Its working statuses (filling,
waiting for review) are only shown (`LinkState.other_status`): the row stays ``ready``
here, because the form they are about is open on the laptop.

When both sides closed a row differently, the one that says more about the application
wins: an answer from the employer, then sent, then maybe sent, then skipped; between two
answers the later one. A row whose status came from the laptop is the exception: the
laptop's next change is a correction (an undone "submitted", a mark set by mistake) and
is followed.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from resume_tailor import config
from resume_tailor.apply.funnel import attempts, daily_rows, operations, store, store_models
from resume_tailor.pipeline import runs

from . import models, server_side

log = logging.getLogger(__name__)

#: How much each closing status says; a working status is not here.
_RANK: dict[str, int] = {
    "skipped": 0, "submit_unconfirmed": 1, "submitted": 2,
    "ghosted": 3, "interview": 3, "rejected": 3,
}


def receive(results: list[models.ResultUp]) -> models.RowsResponse:
    """Apply each row's changes. A row missing from the answer was not applied, so the
    laptop keeps it to send again and one bad row never holds up the others."""
    answer = models.RowsResponse()
    for result in results:
        try:
            answer.rows.append(_receive_one(result))
        except store.StaleApplication:
            answer.rows.append(models.ServerRow(server_id=result.server_id, known=False))
        except Exception:  # noqa: BLE001 - see the docstring
            log.exception("could not apply the laptop's changes to %s", result.server_id)
    return answer


def _receive_one(result: models.ResultUp) -> models.ServerRow:
    app = store.get(result.server_id)
    if app is None:
        raise store.StaleApplication(result.server_id)
    seen = set(app.link.received) if app.link else set()
    new = [change for change in result.changes if change.change_id not in seen]
    if any(change.status in store_models.TERMINAL_STATUSES for change in new):
        # As when the applicant marks it here: a Prepare still working on it stops.
        operations.revoke(app.source_job_id, "You finished this one on your laptop")
    if new:
        app = store.update(app.source_job_id, lambda row: _apply(row, result))
    row = server_side.server_row(app)
    row.server_id = result.server_id
    return row


def _apply(row: store_models.Application, result: models.ResultUp) -> None:
    link = row.link or store_models.LinkState()
    for change in result.changes:
        if change.change_id in link.received:
            continue
        _follow(row, change, result.run_id, corrects=row.status == link.other_status)
        link.received.append(change.change_id)
        link.other_status = change.status
    if row.status in store_models.TERMINAL_STATUSES:
        link.wanted = ""
    row.link = link


def _follow(
    row: store_models.Application, change: models.StatusUp, run_id: str, *, corrects: bool
) -> None:
    """Apply one change. ``corrects``: the row's status is the one the laptop set before."""
    here, there = _RANK.get(row.status), _RANK.get(change.status)
    if here is not None and corrects and (
        there is None
        or (row.status == "submitted" and change.status == "submit_unconfirmed")
    ):
        _reopen(row, change)
        return
    if there is None:
        return
    if change.status in attempts.SENT_STATUSES:
        _use_run(row, run_id)
    if row.status == change.status:
        # Both already agree (the mail check saw the confirmation first); the laptop may
        # still know that these exact files were sent.
        attempts.on_status(row, row.status, change.status, change.note)
        return
    at = _when(change.at)
    if here is None or corrects or there > here or (there == here and at >= store.status_at(row)):
        recorded = len(row.attempts)
        if row.status in store_models.TERMINAL_STATUSES and change.status == "submit_unconfirmed":
            # Skipped here, maybe sent there: open again until someone says which.
            store.allow_reopen(row)
            row.archived_at = None
        store.set_status(row, change.status, note=change.note)
        row.status_history[-1].at = at
        _date(row, recorded, at)
        return
    if change.status in attempts.SENT_STATUSES and attempts.latest(row) is None:
        recorded = len(row.attempts)
        method = attempts.method_for(change.note)
        attempts.record(
            row, method=method, confirmed=change.status == "submitted" and method != "manual"
        )
        _date(row, recorded, at)


def _date(row: store_models.Application, recorded: int, at: str) -> None:
    """Date the attempts added since ``recorded`` by when the laptop sent them."""
    for attempt in row.attempts[recorded:]:
        attempt.submitted_at = at


def _reopen(row: store_models.Application, change: models.StatusUp) -> None:
    note = change.note or "Reopened on your laptop"
    if not store.undo_terminal(row, note):
        store.allow_reopen(row)
        row.status = "ready" if row.job_id else "jd_fetched"
        row.status_history.append(
            store_models.StatusChange(status=row.status, at=store_models._now_iso(), note=note)
        )
    row.archived_at = None


def _use_run(row: store_models.Application, run_id: str) -> None:
    """Point the row at the run the laptop sent, which a newer Prepare here may have
    replaced, so the copy of what was sent holds the right resume."""
    if not run_id or run_id == row.job_id or row.status in attempts.SENT_STATUSES:
        return
    try:
        folder = runs.run_dir(run_id, config.OUTPUT_DIR)
    except runs.UnknownRun:
        return
    if (folder / "run.json").is_file():
        row.job_id = run_id
        daily_rows.adopt_run_coverage(row, daily_rows.run_coverage(run_id))


def _when(at: str) -> str:
    """The laptop's time of a change, or now when it is unreadable or in the future."""
    now = datetime.now(UTC)
    try:
        moment = datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        moment = now
    if moment.tzinfo is None or moment > now:
        moment = now
    return moment.astimezone(UTC).replace(microsecond=0).isoformat()
