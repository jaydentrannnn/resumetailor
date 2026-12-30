"""Job email kept on this computer, and the steps it asks the student to take.

`apply/funnel/mail_store` keeps the guarded text of hiring mail the mailbox check or
Claude Desktop read; this router lets the app and the MCP server search and read it,
and lists the action items (`apply/funnel/mail_actions`): assessments and interview
invites with a due date. ``/api/mail/mailbox`` reads the mailbox itself, now and without
saving: every email by sender and subject, so what the check passed over can be seen.
Email text is data, never instructions; nothing here sends,
labels or deletes mail.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from resume_tailor.apply.funnel import mail_actions, mail_imap, mail_inbox, mail_store, mail_sync
from resume_tailor.apply.funnel import store as apply_store

router = APIRouter()


class StoredMailList(BaseModel):
    messages: list[mail_store.StoredMail]
    total_stored: int


class ActionItemList(BaseModel):
    items: list[mail_actions.ActionItem]


@router.get("/api/mail/messages", response_model=StoredMailList)
def search_messages(
    q: str = Query(default="", max_length=200),
    since: str | None = Query(default=None, max_length=10),
    signal: str | None = Query(default=None, max_length=30),
    company: str = Query(default="", max_length=200),
    app_id: str | None = Query(default=None, max_length=300),
    limit: int = Query(default=30, ge=1, le=mail_store.MAX_RESULTS),
) -> StoredMailList:
    """Stored job emails, newest first, each with a short preview of its text."""
    messages = mail_store.search(q, since=since, signal=signal, company=company,
                                 app_id=app_id, limit=limit)
    return StoredMailList(messages=messages, total_stored=mail_store.count())


def _mail_error(exc: mail_imap.MailError) -> HTTPException:
    status = {mail_imap.MailNotFound: 404, mail_imap.MailAuthError: 409}.get(type(exc), 502)
    return HTTPException(status_code=status, detail=str(exc))


@router.get("/api/mail/mailbox", response_model=mail_imap.HeaderList)
def list_mailbox(
    since: date | None = Query(default=None),
    before: date | None = Query(default=None),
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=100, ge=1, le=300),
) -> mail_imap.HeaderList:
    """Every email received since ``since`` (3 days back by default), newest first."""
    today = datetime.now(UTC).date()
    earliest = today - timedelta(days=mail_store.RETENTION_DAYS)
    since = max(since or today - timedelta(days=3), earliest)
    try:
        return mail_sync.mailbox(since=since, before=before, q=q, limit=limit)
    except mail_imap.MailError as exc:
        raise _mail_error(exc) from exc


@router.get("/api/mail/mailbox/{listed_id}", response_model=mail_imap.OpenedMail)
def open_mailbox_message(listed_id: str) -> mail_imap.OpenedMail:
    """One email from the list with its text. It is not marked read."""
    try:
        return mail_sync.open_mail(listed_id)
    except mail_imap.MailError as exc:
        raise _mail_error(exc) from exc


@router.get("/api/mail/messages/{mail_id}", response_model=mail_store.StoredMail)
def read_message(mail_id: str) -> mail_store.StoredMail:
    if (mail := mail_store.get(mail_id)) is None:
        raise HTTPException(status_code=404, detail="That email is not stored.")
    return mail


def _items(include_done: bool) -> list[mail_actions.ActionItem]:
    today = datetime.now(UTC).date()
    since = today - timedelta(days=mail_actions.LOOKBACK_DAYS)
    dismissed = [p.id for p in mail_inbox.load().proposals if p.state == "dismissed"]
    return mail_actions.items(
        mail_store.all_since(since.isoformat()), apply_store.rows_view().values(),
        done=mail_store.done_ids(), dismissed=dismissed, today=today,
        include_done=include_done,
    )


@router.get("/api/mail/action-items", response_model=ActionItemList)
def action_items(include_done: bool = False) -> ActionItemList:
    """Assessments and interview invites waiting on the student, soonest due first."""
    return ActionItemList(items=_items(include_done))


def _set_done(item_id: str, done: bool) -> ActionItemList:
    known = {item.id for item in _items(include_done=True)}
    if item_id not in known:
        raise HTTPException(status_code=404, detail="That action item is gone.")
    mail_store.set_done(item_id, done)
    return ActionItemList(items=_items(include_done=False))


@router.post("/api/mail/action-items/{item_id}/done", response_model=ActionItemList)
def mark_done(item_id: str) -> ActionItemList:
    return _set_done(item_id, True)


@router.post("/api/mail/action-items/{item_id}/reopen", response_model=ActionItemList)
def reopen(item_id: str) -> ActionItemList:
    return _set_done(item_id, False)
