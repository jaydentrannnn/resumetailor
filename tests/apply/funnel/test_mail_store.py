"""Job email kept on this computer (`mail_store.py`) and the check that fills it."""

from __future__ import annotations

from datetime import date

from resume_tailor.apply.funnel import mail_imap, mail_inbox, mail_store, mail_sync, store_models
from resume_tailor.apply.funnel import store as apply_store

ACCOUNT = mail_imap.MailAccount(host="mail.example.com", username="me@example.com")


def _row(key, company, role="Data Engineer Intern"):
    history = [store_models.StatusChange(status="submitted", at="2026-09-20T12:00:00+00:00")]
    return store_models.Application(source="t", source_job_id=key, company=company, role=role,
                                    status="submitted", status_history=history)


def _mail(message_id, sender, subject, body, day="Tue, 20 Oct 2026 09:15:00 -0700"):
    return mail_inbox.IncomingMail(message_id=message_id, sender=sender, subject=subject,
                                   date=day, body=body)


def test_save_keeps_signal_and_match_and_search_finds_it():
    apps = [_row("acme", "Acme")]
    mail_store.save([
        _mail("a", "Acme <jobs@acme.com>", "Next steps", "Please complete the HackerRank "
              "assessment for the Data Engineer Intern role within 5 days."),
        _mail("b", "news@shop.example", "Sale", "20% off", day="Mon, 19 Oct 2026 08:00:00 -0700"),
    ], apps)
    found = mail_store.search("hackerrank")
    assert [m.message_id for m in found] == ["a"]
    assert (found[0].signal, found[0].app_id, found[0].company) == ("assessment", "acme", "Acme")
    assert [m.message_id for m in mail_store.search()] == ["a", "b"]  # newest first
    assert [m.message_id for m in mail_store.search(signal="none")] == ["b"]
    assert [m.message_id for m in mail_store.search(company="acme")] == ["a"]
    assert [m.message_id for m in mail_store.search(app_id="none")] == ["b"]  # unmatched
    assert [m.message_id for m in mail_store.search(app_id="acme")] == ["a"]
    assert mail_store.search(since="2026-10-21") == []
    # The id is the proposal id, so a proposal leads to its email.
    assert mail_store.get(found[0].id).body.startswith("Please complete")
    assert found[0].id == mail_inbox._proposal_id("a")


def test_an_email_without_text_says_so_and_a_blocked_sender_is_dropped():
    mail_store.save([_mail("blank", "jobs@acme.com", "Your application", " "),
                     _mail("bank", "alerts@bank.example", "Trade offer", "Filled.")], [])
    assert {m.message_id: m.unreadable for m in mail_store.search()} == {
        "blank": True, "bank": False}
    assert mail_store.drop_senders(lambda s: mail_imap.blocked(s, ["bank.example"])) == 1
    assert [m.message_id for m in mail_store.search()] == ["blank"]


def test_search_results_carry_a_preview_and_get_the_full_text():
    body = "Please complete the online assessment. " + "Details. " * 100
    mail_store.save([_mail("long", "jobs@acme.com", "Assessment", body)], [])
    hit = mail_store.search()[0]
    assert len(hit.body) == mail_store.PREVIEW_CHARS + 1 and hit.body.endswith("…")
    assert mail_store.get(hit.id).body == body


def test_saving_again_refreshes_without_duplicating_and_old_mail_is_dropped():
    mail_store.save([_mail("a", "jobs@acme.com", "Update", "Hello")], [])
    mail_store.save([_mail("a", "jobs@acme.com", "Update", "Hello")], [_row("acme", "Acme")])
    assert mail_store.count() == 1
    mail_store.save([], [], today=date(2027, 6, 1))  # 180 days later
    assert mail_store.count() == 0


def test_done_marks_are_kept_and_taken_back():
    mail_store.set_done("x1", True)
    mail_store.set_done("x2", True)
    mail_store.set_done("x1", False)
    assert mail_store.done_ids() == {"x2"}


def test_a_check_stores_every_hiring_email_and_forget_clears_it(monkeypatch):
    apply_store.save_all({"acme": _row("acme", "Acme")})
    mail_sync.set_password("secret")
    mail_sync.update(lambda s: setattr(s, "imap", ACCOUNT))
    reminder = _mail("v", "Acme Talent <talent@acme.com>", "Data Engineer Intern opportunity",
                     "You have not yet submitted your on-demand responses.")
    status = _mail("s", "Acme <jobs@acme.com>", "Status update", "Your status changed.")
    monkeypatch.setattr(mail_sync.mail_imap, "fetch", lambda *a, **k: [reminder, status])

    mail_sync.run()
    stored = {m.message_id: m for m in mail_store.search()}
    assert set(stored) == {"v", "s"}  # unclassified mail is kept too, for agents
    assert stored["v"].signal == "assessment" and stored["s"].signal is None
    mail_sync.forget()
    assert mail_store.count() == 0
