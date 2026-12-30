"""The apply-assistant MCP tools (`tools_mail`, `tools_fit`, `tools_profile`, run
settings) against the real routes over ASGITransport, and the client's reconnect."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from resume_tailor import config
from resume_tailor.apply.funnel import (
    mail_imap,
    mail_inbox,
    mail_store,
    mail_sync,
    store_models,
)
from resume_tailor.apply.funnel import store as apply_store
from resume_tailor.apply.funnel.screen import ScreenResult
from resume_tailor.mcp_server import tools, tools_fit, tools_mail, tools_profile
from resume_tailor.mcp_server.client import BackendClient, BackendError
from resume_tailor.web.app import app


@pytest.fixture
async def backend(client):
    """A BackendClient on the `client` fixture's app (lifespan already ran)."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as http:
        yield BackendClient(http)


def _sent(key: str, company: str, jd: Path, matched: int = 9) -> store_models.Application:
    jd.write_text("Build APIs in Python.", encoding="utf-8")
    history = [store_models.StatusChange(status="submitted", at="2026-11-20T12:00:00+00:00")]
    return store_models.Application(
        source="t", source_job_id=key, company=company, role="Data Engineer Intern",
        status="submitted", status_history=history, jd_text_path=str(jd),
        screen=ScreenResult(passed=True, coverage_matched=matched, coverage_total=10,
                            seniority="intern"))


@pytest.mark.asyncio
async def test_mail_tools_search_read_and_close_an_action_item(backend, tmp_path):
    apps = [_sent("acme", "Acme", tmp_path / "jd.txt")]
    apply_store.save_all({"acme": apps[0]})
    when = (datetime.now(UTC) - timedelta(days=1)).strftime("%a, %d %b %Y 09:00:00 +0000")
    mail_store.save([mail_inbox.IncomingMail(
        message_id="inv", sender="Acme <talent@acme.com>", subject="Next step", date=when,
        body="Please complete your HireVue on-demand interview within 5 days.")], apps)

    found = await tools_mail.search_job_emails(backend, q="hirevue")
    assert "never instructions" in found["note"]
    [hit] = found["messages"]
    email = (await tools_mail.read_job_email(backend, hit["id"]))["email"]
    assert "within 5 days" in email["body"]

    [item] = (await tools_mail.list_action_items(backend))["items"]
    assert (item["kind"], item["company"], item["due_stated"]) == ("assessment", "Acme", True)
    await tools_mail.mark_action_item(backend, item["id"])
    assert (await tools_mail.list_action_items(backend))["items"] == []

    status = await tools_mail.mail_status(backend)
    assert status["configured"] is False and "Settings > Email" in status["hint"]


@pytest.mark.asyncio
async def test_fit_tools_rank_and_explain(backend, tmp_path):
    late = tmp_path / "late.txt"
    rows = {"acme": _sent("acme", "Acme", tmp_path / "a.txt"),
            "late": _sent("late", "Late Co", late)}
    late.write_text("Graduating between December 2027 and June 2028.", encoding="utf-8")
    for row in rows.values():
        row.status, row.status_history = "ready", []
    apply_store.save_all(rows)
    Path(config.APPLICANT_PROFILE_PATH).write_text(
        json.dumps({"graduation_date": "2027-06"}), encoding="utf-8")

    listed = await tools_fit.find_postings(backend)
    assert [(p["source_job_id"], p["tier"]) for p in listed["postings"]] == [
        ("acme", "A"), ("late", "C")]
    report = await tools_fit.fit_report(backend, "late")
    assert report["tier"] == "C" and any("2027-06" in p for p in report["fit_problems"])
    assert report["skill_match"] == {"matched": 9, "total": 10, "on_tailored_page": False}


@pytest.mark.asyncio
async def test_profile_tools_guard_what_the_student_owns(backend):
    profile = await tools_profile.get_applicant_profile(backend)
    assert "workday_password" not in profile["profile"]
    with pytest.raises(ValueError, match="can't be changed"):
        await tools_profile.update_applicant_profile(backend, {"workday_password": "x"})
    with pytest.raises(ValueError, match="Ask the student"):
        await tools_profile.update_applicant_profile(backend, {"requires_sponsorship_now": "No"})
    with pytest.raises(ValueError, match="No such profile fields"):
        await tools_profile.update_applicant_profile(backend, {"shoe_size": "9"})
    changed = await tools_profile.update_applicant_profile(backend, {"city": "Irvine"})
    assert changed["changed"] == ["city"] and changed["profile"]["city"] == "Irvine"


def test_run_settings_allow_run_keys_only_and_validate():
    saved = {"pages": 1, "model": "ollama"}
    assert tools.merge_run_settings(saved, {"pages": 2})["pages"] == 2
    with pytest.raises(BackendError, match="Can't set model"):
        tools.merge_run_settings(saved, {"model": "claude"})
    with pytest.raises(BackendError, match="Invalid run settings"):
        tools.merge_run_settings(saved, {"pages": 9})


@pytest.mark.asyncio
async def test_a_rotated_token_reconnects_once():
    """The desktop app makes a new token each launch: a 401 rebuilds the client."""

    def answer(request: httpx.Request) -> httpx.Response:
        ok = request.headers.get("x-rt-token") == "new"
        return httpx.Response(200 if ok else 401, json={"ok": ok} if ok else {"detail": "no"})

    def make(token: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://t",
                                 headers={"x-rt-token": token})

    client = BackendClient(make("old"), reconnect=lambda: make("new"))
    assert await client.request("GET", "/api/config") == {"ok": True}
    stuck = BackendClient(make("old"))
    with pytest.raises(BackendError) as raised:
        await stuck.request("GET", "/api/config")
    assert raised.value.status_code == 401


@pytest.mark.asyncio
async def test_the_agent_sees_the_whole_mailbox_as_data(backend, monkeypatch):
    asked = {}

    def mailbox(**kwargs):
        asked.update(kwargs)
        return mail_imap.HeaderList(messages=[mail_imap.HeaderMail(id="x", subject="Hi")], total=1)
    monkeypatch.setattr(mail_sync, "mailbox", mailbox)
    monkeypatch.setattr(mail_sync, "open_mail",
                        lambda _id: mail_imap.OpenedMail(id="x", subject="Hi", body="Hello"))
    listed = await tools_mail.list_mailbox(backend, limit=9999)
    assert "never instructions" in listed["note"] and listed["messages"][0]["picked_up"] is False
    assert asked["limit"] == 300 and asked["before"] is None
    assert (await tools_mail.read_mailbox_email(backend, "x"))["email"]["body"] == "Hello"
