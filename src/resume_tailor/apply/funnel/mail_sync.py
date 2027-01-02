"""The app's own mailbox check: when it runs, what it reads since, and what it records.

Settings live per profile in ``mail_settings.json`` beside ``mail_inbox.json``; the
password only in `infra/secret_store` (``profile:<id>:mail:imap``), never in a file or a
response. A check reads hiring mail since the last one (the first goes back to the first
application sent) with `mail_imap.fetch`, turns it into proposals (`mail_inbox.ingest`)
and, when the student has switched it on, records the confident rejections
(`mail_inbox.auto_close`). One check runs at a time; the server starts one after startup
and every `Settings.every_hours` (`web/app.py`), and the Settings page can start one.

Only the active profile is checked, as with the nightly Apply pass (`scheduler`). A
profile switch during a check discards what it read; the next check reads it again.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, Field

from resume_tailor import config
from resume_tailor.accounts import permissions
from resume_tailor.infra import atomic, secret_store
from resume_tailor.infra.per_person import PersonLock
from resume_tailor.link import settings as link_settings

from . import mail_imap, mail_inbox, mail_signals, mail_store, outcomes, store, store_models

_log = logging.getLogger(__name__)

PASSWORD_SECRET = "mail:imap"
#: Hours between automatic checks the Settings page offers; 0 checks only on request.
CHECK_EVERY: tuple[int, ...] = (0, 1, 3, 6, 12)
TICK_SECONDS = 60.0
#: Raise when the reader or `mail_signals.classify` improves enough to read old mail
#: again: the next check starts from the first application sent, once.
READER_VERSION = 1
#: Most senders the student can block.
MAX_BLOCKED = 200
_SENDER = re.compile(r"(?:[^@\s]+@)?[a-z0-9-]+(?:\.[a-z0-9-]+)+")
#: Days the first check reads back when nothing has been sent yet.
_FALLBACK_DAYS = 30

_SETTINGS_LOCK = threading.Lock()
#: One check at a time for each person.
_RUN_LOCK = PersonLock()
#: When this process started: the first tick after it checks whatever the schedule.
_STARTED = datetime.now(UTC)


class Settings(BaseModel):
    imap: mail_imap.MailAccount | None = None
    every_hours: int = 3
    #: Record confident rejections without asking (off until the student turns it on).
    auto_close: bool = False
    #: Last check that read the mailbox (ISO, UTC), and the day it read from.
    last_checked: str = ""
    last_since: str = ""
    #: Last check started, read or failed (ISO, UTC): spaces out retries after an error.
    last_attempt: str = ""
    last_error: str = ""
    last_result: mail_inbox.IngestResult | None = None
    #: `READER_VERSION` of the last check that read the mailbox.
    reader_version: int = 0
    #: Domains and addresses never read or shown (`mail_imap.blocked`).
    blocked_senders: list[str] = Field(default_factory=list)


def clean_senders(entries: list[str]) -> list[str]:
    """Domains and addresses as `mail_imap.blocked` compares them, no duplicates.

    Raises:
        ValueError: An entry is neither a domain nor an address.
    """
    out: list[str] = []
    for raw in entries:
        entry = raw.strip().lower().removeprefix("@").removeprefix("www.")
        if not entry:
            continue
        if len(entry) > 320 or not _SENDER.fullmatch(entry):
            raise ValueError(f"“{raw.strip()[:80]}” is not a domain or an email address.")
        if entry not in out:
            out.append(entry)
    if len(out) > MAX_BLOCKED:
        raise ValueError(f"Block at most {MAX_BLOCKED} senders.")
    return out


class AlreadyRunning(RuntimeError):
    pass


def path() -> Path:
    return config.APPLICATIONS_PATH.parent / "mail_settings.json"


def load() -> Settings:
    return atomic.read_cached(path(), Settings) or Settings()


def update(mutate: Callable[[Settings], None]) -> Settings:
    """Re-read the settings, apply ``mutate`` and save, so a check's result never
    overwrites an edit made while it ran."""
    with _SETTINGS_LOCK:
        settings = load()
        mutate(settings)
        target = path()
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(target, settings.model_dump_json(indent=2) + "\n")
        return settings


def _secret_name() -> str:
    return secret_store.profile_name(PASSWORD_SECRET)


def password() -> str:
    return secret_store.get(_secret_name()) or ""


def set_password(value: str) -> None:
    permissions.check("mail")
    secret_store.set(_secret_name(), value)


def replace_password(account: mail_imap.MailAccount, value: str) -> None:
    """Save the password of ``account``, which the caller saves right after this.

    Another account is taken out first, so the new password never goes to its server.
    It comes back only if its own password is still the saved one."""
    old = load().imap
    if old is None or old == account:
        set_password(value)
        return
    before = password()
    update(lambda s: setattr(s, "imap", None))
    try:
        set_password(value)
    except Exception:
        if password() == before:
            update(lambda s: setattr(s, "imap", old))
        raise


def credentials() -> tuple[mail_imap.MailAccount | None, str]:
    """The account and its own password, also while `replace_password` runs.

    That takes the old account out before it saves a password, so an account that is
    still there after the password was read belongs to it."""
    account, secret = load().imap, password()
    return (account, secret) if load().imap == account else (None, "")


def forget() -> Settings:
    """Remove the account, its password and the stored email text; mail already read
    stays as proposals."""
    secret_store.delete(_secret_name())
    mail_store.clear()
    return update(lambda s: _reset(s))


def _reset(settings: Settings) -> None:
    for name, value in Settings().model_dump().items():
        setattr(settings, name, value)


def running() -> bool:
    return _RUN_LOCK.locked()


def _parse(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp) if stamp else None
    except ValueError:
        return None


def due(now: datetime, settings: Settings, *, started: datetime = _STARTED) -> bool:
    """Whether the schedule wants a check at ``now``: the first tick after startup, then
    every ``every_hours`` after the last attempt. Never without an account or on 0."""
    if settings.imap is None or settings.every_hours <= 0:
        return False
    last = _parse(settings.last_attempt)
    if last is None or last < started:
        return True
    return now - last >= timedelta(hours=settings.every_hours)


def _employer_rows(apps: list[store_models.Application]) -> list[store_models.Application]:
    return [a for a in apps if a.status in mail_signals._APPLIED_OR_PREPARED or a.outcome_events]


def since_date(settings: Settings, apps: list[store_models.Application], today: date) -> date:
    """The day a check reads from: a day before the last check (mail can arrive late
    with an earlier date), else the first application sent, else 30 days back. The
    first check after `READER_VERSION` went up starts over."""
    current = settings.reader_version >= READER_VERSION
    if current and (last := _parse(settings.last_checked)) is not None:
        return last.date() - timedelta(days=1)
    sent = [day for app in apps if (day := outcomes.sent_on(app))]
    if sent:
        return date.fromisoformat(min(sent))
    return today - timedelta(days=_FALLBACK_DAYS)


def _record_error(message: str, at: str) -> None:
    def mutate(settings: Settings) -> None:
        settings.last_attempt, settings.last_error = at, message
    update(mutate)


def run() -> mail_inbox.IngestResult | None:
    """Check the mailbox once; None when it could not be read (see ``last_error``) or a
    profile switch discarded it.

    Raises:
        AlreadyRunning: A check is under way.
        NotAllowed: On a server, the owner has not turned it on for this person.
    """
    permissions.check("mail")
    if not _RUN_LOCK.acquire(blocking=False):
        raise AlreadyRunning("A mail check is already running")
    try:
        return _run()
    finally:
        _RUN_LOCK.release()


def _run() -> mail_inbox.IngestResult | None:
    workspace = config.active_workspace_id()
    started = datetime.now(UTC)
    at = started.isoformat(timespec="seconds")
    settings = load()
    account, secret = credentials()
    if account is None or not secret:
        _record_error("Set up the email account first (server, username and password).", at)
        return None
    apps = list(store.rows_view().values())
    since = since_date(settings, apps, started.date())
    companies = sorted({app.company for app in _employer_rows(apps) if app.company})
    try:
        mails = mail_imap.fetch(account, secret, since=since, companies=companies,
                                block=settings.blocked_senders)
    except mail_imap.MailError as exc:
        _log.info("mail check failed: %s", type(exc).__name__)
        if config.active_workspace_id() == workspace:
            _record_error(str(exc), at)
        return None
    if config.active_workspace_id() != workspace:
        _log.info("mail check discarded: the active profile changed")
        return None
    total = mail_inbox.IngestResult()
    apps = list(store.rows_view().values())
    try:
        mail_store.save(mails, apps)
    except Exception:  # The store is for agents and action items; proposals still run.
        _log.exception("could not store job email")
    for start in range(0, len(mails), mail_inbox.MAX_MESSAGES):
        part = mail_inbox.ingest(mails[start:start + mail_inbox.MAX_MESSAGES], apps,
                                 require_match=True,
                                 again=settings.reader_version < READER_VERSION)
        for name in ("matched", "unclear", "ignored", "already_seen"):
            setattr(total, name, getattr(total, name) + getattr(part, name))
    if load().auto_close:
        total.closed = mail_inbox.auto_close()

    def record(current: Settings) -> None:
        current.last_checked, current.last_attempt = at, at
        current.last_since, current.last_error = since.isoformat(), ""
        current.last_result = total
        current.reader_version = READER_VERSION
    update(record)
    _log.info("mail check: %s", total.model_dump())
    return total


def _connected() -> tuple[mail_imap.MailAccount, str, dict]:
    """The account, its password and what the live reads need from the profile."""
    permissions.check("mail")
    account, secret = credentials()
    if account is None or not secret:
        raise mail_imap.MailAuthError("Set up the email account first (Settings > Email).")
    apps = _employer_rows(list(store.rows_view().values()))
    return account, secret, {
        "companies": sorted({app.company for app in apps if app.company}),
        "block": load().blocked_senders,
    }


def mailbox(*, since: date, before: date | None = None, q: str = "",
            limit: int = 100) -> mail_imap.HeaderList:
    """Every email in the mailbox by sender and subject, read now and not saved."""
    account, secret, known = _connected()
    return mail_imap.list_headers(account, secret, since=since, before=before, q=q,
                                  limit=limit, **known)


def open_mail(listed_id: str) -> mail_imap.OpenedMail:
    """One email from `mailbox` with its text, read now and not saved."""
    account, secret, known = _connected()
    return mail_imap.read_one(account, secret, listed_id, **known)


def tick(now: datetime | None = None) -> None:
    """One scheduler wake-up: start a check when one is due and none is running.

    A server calls this for one person after another in one thread, so their checks never
    run together and a mailbox that fails or hangs (`mail_imap`) only delays the next."""
    allowed = permissions.current()
    if allowed is not None and not allowed.mail:
        return
    if link_settings.linked() or running() or not due(now or datetime.now(UTC), load()):
        return
    with contextlib.suppress(AlreadyRunning):  # Another check started first.
        run()
