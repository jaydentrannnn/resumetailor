"""Stored job email and action items over HTTP (`routes/mail_messages.py`)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from resume_tailor.apply.funnel import (
    mail_imap,
    mail_inbox,
    mail_store,
    mail_sync,
    store_models,
)
from resume_tailor.apply.funnel import store as apply_store


def _row(key, company):
    history = [store_models.StatusChange(status="submitted", at="2026-09-20T12:00:00+00:00")]
    return store_models.Application(source="t", source_job_id=key, company=company,
                                    role="Data Engineer Intern", status="submitted",
                                    status_history=history)


def _recent(days_ago=1):
    return (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%a, %d %b %Y 09:00:00 +0000")


def _seed():
    apps = [_row("acme", "Acme")]
    apply_store.save_all({"acme": apps[0]})
    mail_store.save([
        mail_inbox.IncomingMail(message_id="inv", sender="Acme <talent@acme.com>",
                                subject="Data Engineer Intern opportunity", date=_recent(),
                                body="You have not yet submitted your on-demand responses."),
        mail_inbox.IncomingMail(message_id="news", sender="hi@shop.example", subject="Sale",
                                date=_recent(2), body="20% off"),
    ], apps)


def test_messages_are_searchable_and_readable(client):
    c, _q = client
    _seed()
    listed = c.get("/api/mail/messages", params={"q": "on-demand"}).json()
    assert listed["total_stored"] == 2
    [hit] = listed["messages"]
    assert (hit["signal"], hit["company"]) == ("assessment", "Acme")
    assert c.get(f"/api/mail/messages/{hit['id']}").json()["subject"].startswith("Data Engineer")
    assert c.get("/api/mail/messages/nope").status_code == 404


def test_action_items_list_mark_done_and_reopen(client):
    c, _q = client
    _seed()
    [item] = c.get("/api/mail/action-items").json()["items"]
    assert (item["kind"], item["state"], item["company"]) == ("assessment", "open", "Acme")
    assert c.post(f"/api/mail/action-items/{item['id']}/done").json()["items"] == []
    assert c.get("/api/mail/action-items", params={"include_done": True}).json()["items"][0][
        "state"] == "done"
    assert len(c.post(f"/api/mail/action-items/{item['id']}/reopen").json()["items"]) == 1
    assert c.post("/api/mail/action-items/nope/done").status_code == 404


def test_the_mailbox_is_listed_and_opened_live_and_never_saved(client, monkeypatch):
    c, _q = client
    assert c.get("/api/mail/mailbox").status_code == 409  # no account
    c.put("/api/mail/account", json={"host": "mail.example.com", "username": "me@example.com",
                                     "password": "pw", "blocked_senders": ["Bank.example"]})
    asked = {}

    def listed(_account, _password, **kwargs):
        asked.update(kwargs)
        return mail_imap.HeaderList(messages=[mail_imap.HeaderMail(id="x", subject="Hi")], total=1)

    def opened(_account, _password, listed_id, **_kwargs):
        if listed_id != "x":
            raise mail_imap.MailNotFound("That email is no longer there.")
        return mail_imap.OpenedMail(id="x", subject="Hi", body="Hello")
    monkeypatch.setattr(mail_sync.mail_imap, "list_headers", listed)
    monkeypatch.setattr(mail_sync.mail_imap, "read_one", opened)

    assert c.get("/api/mail/mailbox", params={"since": "2020-01-01"}).json()["total"] == 1
    oldest = datetime.now(UTC).date() - timedelta(days=mail_store.RETENTION_DAYS)
    assert (asked["since"], asked["block"]) == (oldest, ["bank.example"])
    assert c.get("/api/mail/mailbox/x").json()["body"] == "Hello"
    assert c.get("/api/mail/mailbox/gone").status_code == 404
    assert mail_store.count() == 0
