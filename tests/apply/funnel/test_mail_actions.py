"""Assessments and interview invites as action items with a due date (`mail_actions.py`)."""

from __future__ import annotations

from datetime import date

import pytest

from resume_tailor.apply.funnel import mail_actions, store_models
from resume_tailor.apply.funnel.mail_store import StoredMail

RECEIVED = date(2026, 11, 12)  # a Thursday


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Please complete the assessment within 5 days.", date(2026, 11, 17)),
        ("Complete it within three business days.", date(2026, 11, 17)),
        ("The link is valid for use within 72 hours.", date(2026, 11, 15)),
        ("This invitation expires on December 5, 2026.", date(2026, 12, 5)),
        ("Please submit your responses by Nov 20.", date(2026, 11, 20)),
        ("Deadline: 11/25/2026", date(2026, 11, 25)),
        ("Please finish the challenge before Monday, January 4.", date(2027, 1, 4)),
        ("You applied on November 1. We will be in touch.", None),
        ("Thanks for applying!", None),
    ],
)
def test_deadline_reads_what_the_email_states(text, expected):
    assert mail_actions.deadline(text, RECEIVED) == expected


def _mail(mid, signal, day, *, subject="Assessment", body="", app_id="acme", company="Acme"):
    return StoredMail(id=mid, message_id=mid, received_on=day, subject=subject, body=body,
                      signal=signal, app_id=app_id, company=company, from_domain="acme.com")


def _app(key="acme", events=()):
    return store_models.Application(
        source="t", source_job_id=key, company="Acme", role="Data Engineer Intern",
        status="submitted", outcome_events=list(events))


def _items(mails, apps=(), today=date(2026, 11, 13), **kwargs):
    return mail_actions.items(mails, apps or [_app()], today=today, **kwargs)


def test_an_invite_and_its_reminders_are_one_item_due_after_the_newest():
    mails = [_mail("m1", "assessment", "2026-11-12"), _mail("m2", "assessment", "2026-11-13")]
    [item] = _items(mails)
    assert (item.id, item.kind, item.state) == ("m1", "assessment", "open")
    assert item.due_on == "2026-11-16" and not item.due_stated and item.days_left == 3
    assert item.mail_ids == ["m1", "m2"]


def test_a_stated_deadline_wins_and_overdue_then_drops_off():
    mails = [_mail("m1", "interview_invited", "2026-11-12", body="Book a time by November 14.")]
    [item] = _items(mails, today=date(2026, 11, 16))
    assert (item.kind, item.state, item.due_on, item.due_stated) == (
        "interview", "overdue", "2026-11-14", True)
    assert _items(mails, today=date(2026, 12, 20)) == []  # past KEEP_DAYS


def test_an_expired_invite_says_so():
    mails = [_mail("m1", "assessment", "2026-11-12"),
             _mail("m2", "assessment", "2026-11-14", subject="Request from Ramp has expired.")]
    assert _items(mails, today=date(2026, 11, 15))[0].state == "expired"


@pytest.mark.parametrize(
    "case", ["marked", "dismissed", "later_stage", "rejected_email"],
)
def test_an_item_is_done_when_the_step_is_behind_the_student(case):
    mails = [_mail("m1", "assessment", "2026-11-12")]
    apps, done, dismissed = [_app()], (), ()
    if case == "marked":
        done = ("m1",)
    elif case == "dismissed":
        dismissed = ("m1",)
    elif case == "later_stage":
        event = store_models.OutcomeEvent(id="e", type="interview_invited",
                                          occurred_on="2026-11-13", recorded_at="2026-11-13T00:00:00")
        apps = [_app(events=[event])]
    else:
        mails.append(_mail("m2", "rejected", "2026-11-13", subject="Update"))
    assert _items(mails, apps, done=done, dismissed=dismissed) == []
    assert _items(mails, apps, done=done, dismissed=dismissed, include_done=True)[0].state == "done"


def test_unmatched_invites_group_by_company_and_others_are_ignored():
    mails = [
        _mail("a", "assessment", "2026-11-12", app_id=None, company="Ramp"),
        _mail("b", "assessment", "2026-11-12", app_id=None, company="Roblox"),
        _mail("c", "rejected", "2026-11-12", app_id=None, company="Globex"),
        _mail("d", None, "2026-11-12", app_id=None, company="Initech"),
    ]
    assert sorted(i.company for i in _items(mails)) == ["Ramp", "Roblox"]
