"""Job emails the student must act on before a deadline. Pure, no LLM.

An assessment or interview invite (`mail_signals` signal ``assessment`` or
``interview_invited``) stored by `mail_store` becomes an action item. Emails about the
same step (the invite and its reminders) group into one item: by application when the
email matched one, else by company or sender domain.

The due date is the latest deadline the emails state ("within 3 days", "by December 5",
"expires on 12/05/2026"), else the newest email's date plus `DEFAULT_DAYS`: invites
seldom stay open long, and three of the owner's expired unseen. An item is done when
the student marks it, dismisses all its email proposals, or the application moved past
that step (a later stage or a closing event, or a rejection email, dated on or after
the invite). An email saying the invite expired marks it expired. Overdue and expired
items stay listed for `KEEP_DAYS` (the student can still ask to have it reopened).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from . import mail_signals, outcomes, store_models
from .mail_store import StoredMail

Kind = Literal["assessment", "interview"]
State = Literal["open", "overdue", "expired", "done"]

#: Days an invite is assumed to stay open when no email states a deadline.
DEFAULT_DAYS = 3
#: Days an overdue or expired item stays listed after its due date.
KEEP_DAYS = 14
#: Days back invites are looked for.
LOOKBACK_DAYS = 60

_KIND: dict[str, Kind] = {"assessment": "assessment", "interview_invited": "interview"}
#: Event types that move an application past each kind of step.
_PAST_ASSESSMENT = frozenset({
    "interview_invited", "interview_scheduled", "interview_completed", "offer", "hired",
})
_PAST_INTERVIEW = frozenset({"interview_scheduled", "interview_completed", "offer", "hired"})

_MONTHS = {
    name: number for number, names in enumerate((
        ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"),
        ("may",), ("june", "jun"), ("july", "jul"), ("august", "aug"),
        ("september", "sept", "sep"), ("october", "oct"), ("november", "nov"),
        ("december", "dec"),
    ), start=1) for name in names
}
_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fourteen": 14}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE = (
    rf"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)\w*,?\s+)?"
    rf"(?:(?P<month>{_MONTH_RE})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<year>\d{{4}}))?"
    rf"|(?P<m2>\d{{1,2}})/(?P<d2>\d{{1,2}})(?:/(?P<y2>\d{{2,4}}))?"
    rf"|(?P<y3>\d{{4}})-(?P<m3>\d{{2}})-(?P<d3>\d{{2}}))"
)
_CUE = (r"(?:expires?|expiring|expiration(?: date)?|deadline|due|"
        r"(?:complete|submit|finish)\w*(?: \w+){0,4}? (?:by|before)|by|before|no later than)")
_STATED_DATE = re.compile(rf"\b{_CUE}\s*(?:on\s+|is\s+|:\s*)?{_DATE}", re.I)
_WITHIN = re.compile(
    r"\bwithin (?:the next )?(?P<n>\d{1,2}|" + "|".join(_WORD_NUMBERS)
    + r")\s+(?P<business>business |working )?(?P<unit>day|hour)s?\b", re.I)
_EXPIRED = re.compile(
    r"\b(?:has expired|have expired|is expired|invitation expired|link (?:has )?expired|"
    r"no longer (?:available|active|valid)|request from .{1,40} has expired)\b", re.I)


class ActionItem(BaseModel):
    id: str
    kind: Kind
    state: State
    company: str = ""
    role: str = ""
    app_id: str | None = None
    subject: str = ""
    from_domain: str = ""
    received_on: str
    due_on: str
    #: True when an email stated the deadline; False when it is the default guess.
    due_stated: bool = False
    days_left: int = 0
    mail_ids: list[str] = Field(default_factory=list)


def _date(match: re.Match[str], received: date) -> date | None:
    parts = match.groupdict()
    try:
        if parts["month"]:
            month, day = _MONTHS[parts["month"].lower()], int(parts["day"])
            year = int(parts["year"]) if parts["year"] else received.year
        elif parts["m2"]:
            month, day = int(parts["m2"]), int(parts["d2"])
            year = int(parts["y2"]) if parts["y2"] else received.year
            year += 2000 if year < 100 else 0
        else:
            year, month, day = int(parts["y3"]), int(parts["m3"]), int(parts["d3"])
        found = date(year, month, day)
    except (ValueError, KeyError):
        return None
    if not (parts["year"] or parts["y2"] or parts["y3"]) and found < received - timedelta(days=7):
        found = found.replace(year=found.year + 1)  # "by January 5" written in December
    return found


def _add_business_days(start: date, days: int) -> date:
    current = start
    while days > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            days -= 1
    return current


def deadline(text: str, received: date) -> date | None:
    """The latest deadline ``text`` states, counted from ``received``; None if none."""
    text = mail_signals.normalize(text)
    found: list[date] = []
    for match in _STATED_DATE.finditer(text):
        if (day := _date(match, received)) is not None and day >= received:
            found.append(day)
    for match in _WITHIN.finditer(text):
        raw = match.group("n").lower()
        n = int(raw) if raw.isdigit() else _WORD_NUMBERS[raw]
        if match.group("unit").lower() == "hour":
            found.append(received + timedelta(days=max(1, -(-n // 24))))
        elif match.group("business"):
            found.append(_add_business_days(received, n))
        else:
            found.append(received + timedelta(days=n))
    return max(found) if found else None


def _company_key(mail: StoredMail) -> str:
    return (mail.company or mail.from_domain or mail.sender).casefold().strip()


def _group_key(mail: StoredMail, kind: Kind) -> str:
    return f"{mail.app_id or _company_key(mail)}|{kind}"


def _past_step(kind: Kind, app: store_models.Application | None, since: str) -> bool:
    if app is None:
        return False
    past = _PAST_ASSESSMENT if kind == "assessment" else _PAST_INTERVIEW
    for event in outcomes.live_events(app):
        when = event.occurred_on or event.recorded_at[:10]
        if when >= since and (event.type in past or event.type in outcomes.CLOSING):
            return True
    return False


def _rejected_after(group: list[StoredMail], mails: list[StoredMail], since: str) -> bool:
    first = group[0]
    for mail in mails:
        if mail.signal != "rejected" or (mail.received_on or "") < since:
            continue
        if (first.app_id and mail.app_id == first.app_id) or (
                not first.app_id and _company_key(mail) == _company_key(first)):
            return True
    return False


def items(
    mails: Iterable[StoredMail],
    apps: Iterable[store_models.Application],
    *,
    done: Iterable[str] = (),
    dismissed: Iterable[str] = (),
    today: date,
    include_done: bool = False,
) -> list[ActionItem]:
    """Action items from stored email, open ones first by due date.

    ``done`` holds item ids the student marked done; ``dismissed`` the ids of email
    proposals they dismissed (an email's id is its proposal id).
    """
    mails = sorted((m for m in mails if m.received_on), key=lambda m: m.received_on or "")
    by_app = {app.source_job_id: app for app in apps}
    done_ids, dismissed_ids = set(done), set(dismissed)
    cutoff = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    groups: dict[str, list[StoredMail]] = {}
    for mail in mails:
        kind = _KIND.get(mail.signal or "")
        if kind and (mail.received_on or "") >= cutoff:
            groups.setdefault(_group_key(mail, kind), []).append(mail)
    out: list[ActionItem] = []
    for key, group in groups.items():
        kind: Kind = key.rsplit("|", 1)[1]  # type: ignore[assignment]
        first, last = group[0], group[-1]
        since = first.received_on or ""
        stated = [d for m in group
                  if (d := deadline(f"{m.subject}. {m.body}",
                                    date.fromisoformat(m.received_on or since)))]
        due = max(stated) if stated else (
            date.fromisoformat(last.received_on or since) + timedelta(days=DEFAULT_DAYS))
        app = by_app.get(first.app_id or "")
        item = ActionItem(
            id=first.id, kind=kind, state="open",
            company=first.company or (app.company if app else ""),
            role=first.role or (app.role if app else ""), app_id=first.app_id,
            subject=first.subject, from_domain=first.from_domain, received_on=since,
            due_on=due.isoformat(), due_stated=bool(stated), days_left=(due - today).days,
            mail_ids=[m.id for m in group],
        )
        if (item.id in done_ids or all(m.id in dismissed_ids for m in group)
                or _past_step(kind, app, since) or _rejected_after(group, mails, since)):
            item.state = "done"
        elif any(_EXPIRED.search(mail_signals.normalize(f"{m.subject} {m.body[:600]}"))
                 for m in group):
            item.state = "expired"
        elif due < today:
            item.state = "overdue"
        if item.state != "done" and due < today - timedelta(days=KEEP_DAYS):
            continue
        if item.state == "done" and not include_done:
            continue
        out.append(item)
    order = {"open": 0, "overdue": 1, "expired": 2, "done": 3}
    return sorted(out, key=lambda i: (order[i.state], i.due_on, i.company.casefold()))
