"""Pages of a connected laptop work with its home server's copy (`web/forward.py`)."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from resume_tailor import app_settings, config, workspace
from resume_tailor.accounts import store as account_store
from resume_tailor.apply.answers import answer_memory, profile
from resume_tailor.apply.funnel import store
from resume_tailor.link import client_side as laptop
from resume_tailor.link import server_side
from resume_tailor.pipeline import runs
from resume_tailor.web import app as web_app
from resume_tailor.web import forward, forward_rules
from resume_tailor.web import state as web_state
from resume_tailor.web.app import app
from resume_tailor.web.routes import desktop
from tests.link.conftest import both, connected  # noqa: F401 - fixtures
from tests.link.two_sides import PASSWORD, answers, name


@pytest.fixture
def page(connected, monkeypatch):  # noqa: F811
    """The laptop app as its own window uses it."""
    asked = []
    monkeypatch.setattr(laptop, "soon", lambda: asked.append(True))
    client = TestClient(app, base_url="http://127.0.0.1")
    return SimpleNamespace(
        get=client.get, put=client.put, post=client.post, delete=client.delete,
        server=connected, synced=asked,
    )


def _run(job_id, title, *, created="2027-01-01T10:00:00+00:00"):
    """A finished run on whichever side this is called."""
    folder = runs.run_dir(job_id)
    folder.mkdir(parents=True)
    (folder / "tailored.pdf").write_bytes(f"%PDF {title}".encode())
    (folder / "tailored.docx").write_bytes(f"docx {title}".encode())
    (folder / "run.json").write_text(json.dumps({
        "job_id": job_id, "status": "succeeded", "title": title, "created_at": created,
        "finished_at": created, "workspace_id": config.active_workspace_id(),
        "artifacts": {"pdf": "tailored.pdf", "docx": "tailored.docx"},
    }), encoding="utf-8")


# ---- Content -----------------------------------------------------------------------------


def test_reading_and_changing_the_resume_is_the_servers(page):
    resume = page.get("/api/master-resume").json()
    assert resume["contact"]["name"] == "Theirs"
    resume["contact"]["name"] = "Changed on the laptop"
    assert page.put("/api/master-resume", json=resume).status_code == 200
    assert page.server.on_server(name) == "Changed on the laptop"
    assert name() == "Theirs" and page.synced  # this copy follows with the sync
    assert not laptop.sync_once().problem and name() == "Changed on the laptop"


def test_while_the_server_is_away_reading_works_and_changing_says_why(page):
    page.server.away = True
    resume = page.get("/api/master-resume").json()
    assert resume["contact"]["name"] == "Theirs"
    refused = page.put("/api/master-resume", json=resume)
    assert refused.status_code == 503 and refused.json() == {
        "error": "home_server", "detail": "We couldn’t reach your home server.",
    }
    assert laptop.state().problem == "unreachable"
    page.server.away = False
    assert page.put("/api/master-resume", json=resume).status_code == 503  # not asked again yet
    forward.reachable()
    assert page.put("/api/master-resume", json=resume).status_code == 200


def test_a_closed_account_does_not_look_like_this_apps_own_sign_in(page):
    def pause():
        account_store.add_person("Ben", "admin")
        account_store.set_status(page.server.person, "paused")

    page.server.on_server(pause)
    refused = page.post("/api/libraries/hidden", json={"term": "x", "hidden": True})
    assert refused.status_code == 503 and refused.json()["error"] == "home_server"
    assert "paused" in refused.json()["detail"]
    assert page.get("/api/libraries").status_code == 200
    assert page.get("/api/config").status_code == 200


def test_everything_about_this_computer_stays_here(page):
    for path in ("workspaces", "home-server", "appearance", "applications", "tracker",
                 "browser/status", "extension-pairings", "data/info", "components", "health"):
        page.server.sent.clear()
        page.get(f"/api/{path}")
        assert page.server.sent == [], path
    assert page.post("/api/data/reset", json={}).status_code == 409


def test_no_rule_means_this_computer():
    assert forward_rules.find("GET", "applications") is None
    assert forward_rules.find("POST", "applications/operations") is None
    assert forward_rules.find("GET", "link/status") is None
    assert forward_rules.find("POST", "extension/capture") is None
    assert forward_rules.find("GET", "mail/messages") is None


#: First part of each route that this computer answers, at least in part.
_HERE = {
    "account", "admin", "agent", "appearance", "applications", "automation", "browser", "cache",
    "components", "data", "desktop", "diagnostics.zip", "extension", "extension-captures",
    "extension-pairings", "health", "home-server", "link", "mail", "pay", "pdf", "reference",
    "theme", "tracker", "update", "vertex", "workspaces",
}


def test_every_new_group_of_routes_gets_a_side():
    """Without a rule a connected laptop shows its own, possibly old, data. Decide, then add a
    rule in `forward_rules` or a name here."""
    here = set()
    for path, methods in app.openapi()["paths"].items():
        route = re.sub(r"\{[^}]+\}", "x", path.removeprefix("/api/"))
        if any(forward_rules.find(method.upper(), route) is None for method in methods):
            here.add(route.split("/")[0])
    assert here == _HERE


def test_the_mailbox_and_the_nightly_search_are_the_servers(page, monkeypatch):
    """The server works on, also while this computer is off."""
    searches = []
    monkeypatch.setattr(
        web_app, "_start_daily_run", lambda: searches.append(config.is_server())
    )
    page.get("/api/mail/account")
    assert page.server.sent[-1] == ("GET", "/api/mail/account")
    for path in ("/api/mail/account/check", "/api/applications/daily-run"):
        page.post(path)
        assert page.server.sent[-1] == ("POST", path)
    assert searches == [True]


def test_the_account_says_which_ai_it_has_but_is_no_browser_sign_in(page):
    said = page.get("/api/account").json()
    assert said["linked"] and not said["server"] and said["ai"]["access"] == "own"
    page.server.away = True
    assert page.get("/api/account").json()["linked"] is False


# ---- Settings and details ------------------------------------------------------------------


def test_config_names_this_apps_profile_and_the_servers_resume(page):
    said = page.get("/api/config").json()
    assert said["contact_name"] == "Theirs" and said["server"] is False
    assert said["home_server"] == "https://home.example"
    assert said["active_workspace_id"] == config.active_workspace_id()


def test_window_and_fill_settings_stay_on_this_computer(page):
    assert set(forward_rules._WINDOW) <= set(app_settings.TOP_KEYS)
    there = page.server.on_server(lambda: TestClient(app) and workspace.load_settings())
    assert there["empty"]
    settings = page.get("/api/settings").json()["settings"]
    settings |= {"pages": 2, "start_page": "/tracker"}
    settings["apply"] |= {"browser": "edge", "weekly_goal": 20}
    said = page.put("/api/settings", json={"settings": settings}).json()
    assert said["settings"]["start_page"] == "/tracker"
    assert said["settings"]["apply"]["browser"] == "edge"
    assert said["workspace_id"] == config.active_workspace_id()

    saved = page.server.on_server(workspace.load_settings)["defaults"]
    assert saved["pages"] == 2 and saved["apply"]["weekly_goal"] == 20
    assert saved["start_page"] == "/" and saved["apply"]["browser"] != "edge"
    again = page.get("/api/settings").json()["settings"]
    assert (again["pages"], again["start_page"], again["apply"]["browser"]) == (2, "/tracker", "edge")


def test_the_workday_password_never_leaves(page):
    details = page.get("/api/applicant-profile").json()
    assert details["profile"]["first_name"] == "Ann" and not details["workday_password_set"]
    wanted = details["profile"] | {"city": "Irvine", "workday_password": PASSWORD}
    said = page.put("/api/applicant-profile", json={"profile": wanted}).json()
    assert said["workday_password_set"] and said["profile"]["city"] == "Irvine"
    assert profile.load_profile()[0].workday_password == PASSWORD

    def there():
        saved, _ = profile.load_profile()
        return saved.city, saved.workday_password

    assert page.server.on_server(there) == ("Irvine", "")
    assert all(PASSWORD.encode() not in body for body in page.server.bodies)


def test_saved_answers_are_the_servers(page):
    made = page.post("/api/answer-memory", json={"label": "Which team?", "answer": "Data"})
    assert made.status_code < 300, made.text
    assert page.server.on_server(answers)["Which team?"] == "Data"
    assert "Which team?" not in {a.label for a in answer_memory.list_answers()}


def test_keys_are_only_the_servers_and_never_shown_as_this_computers(page):
    assert page.put("/api/secrets/TAVILY_API_KEY", json={"value": "k" * 20}).status_code == 200
    assert page.server.on_server(lambda: bool(config.credential("TAVILY_API_KEY")))
    assert not config.credential("TAVILY_API_KEY")
    page.server.away = True
    assert page.get("/api/secrets").status_code == 503


def test_setup_finished_there_is_finished_here_after_disconnecting(page):
    assert page.put("/api/onboarding", json={"completed": True, "apply_done": True}).json()["completed"]
    laptop.disconnect()
    assert page.get("/api/onboarding").json()["completed"]


# ---- Runs ------------------------------------------------------------------------------------


def test_runs_of_both_sides_are_one_list(page):
    page.server.on_server(lambda: _run("there1", "There", created="2027-01-01T11:00:00+00:00"))
    _run("here1", "Here")
    assert [run["job_id"] for run in page.get("/api/jobs").json()["runs"]] == ["there1", "here1"]
    assert page.get("/api/jobs/there1/download.pdf").content == b"%PDF There"
    assert page.get("/api/jobs/here1/download.pdf").content == b"%PDF Here"
    assert page.get("/api/jobs/nowhere").status_code == 404

    said = page.post("/api/jobs/history/delete", json={"job_ids": ["there1", "here1", "x"]}).json()
    assert said["deleted"] == ["here1", "there1"] and set(said["errors"]) == {"x"}


def test_a_run_only_on_a_server_that_is_away_is_not_called_unknown(page):
    _run("here1", "Here")
    page.server.away = True
    assert page.get("/api/jobs/there1").status_code == 503
    assert page.get("/api/jobs/here1").status_code == 200
    assert [run["job_id"] for run in page.get("/api/jobs").json()["runs"]] == ["here1"]


def test_opening_a_file_downloads_it_first(page, monkeypatch):
    page.server.on_server(lambda: _run("there1", "There"))
    shown = []
    monkeypatch.setattr(web_state, "desktop", True)
    monkeypatch.setattr(desktop, "show", lambda path, action: shown.append((path, action)))
    assert page.post("/api/jobs/there1/files/resume-docx/open").status_code == 204
    (path, action), = shown
    assert path.read_bytes() == b"docx There" and action == "open"
    assert path.is_relative_to(config.OUTPUT_DIR) and path.suffix == ".docx"


@pytest.mark.parametrize(("sent", "kept"), [
    ("resume.bat", "resume.pdf"), ("Ann Resume.pdf.exe", "Ann Resume.pdf.pdf"),
    ("..\\..\\start.lnk", "start.pdf"), (".hta", "hta.pdf"), ("Ann.PDF", "Ann.pdf"),
])
def test_the_server_never_chooses_the_type_of_a_file_opened_here(page, monkeypatch, sent, kept):
    page.server.on_server(lambda: _run("there1", "There"))
    there, shown = forward.Call.there, []

    async def renamed(call, *args, **kwargs):
        answer = await there(call, *args, **kwargs)
        answer.headers["content-disposition"] = f"attachment; filename*=utf-8''{quote(sent)}"
        return answer

    monkeypatch.setattr(forward.Call, "there", renamed)
    monkeypatch.setattr(web_state, "desktop", True)
    monkeypatch.setattr(desktop, "show", lambda path, action: shown.append(path))
    for action in ("open", "reveal"):
        assert page.post(f"/api/jobs/there1/files/resume-pdf/{action}").status_code == 204
    assert [path.name for path in shown] == [kept, kept]
    assert all(path.parent.name == "there1" for path in shown)


def test_sending_a_run_to_apply_brings_it_here(page, monkeypatch):
    monkeypatch.setattr(server_side, "_sendable", lambda app: True)
    page.server.on_server(lambda: _run("there1", "Engineer"))
    said = page.post("/api/jobs/there1/send-to-apply", json={
        "posting_url": "https://jobs.example.com/1", "company": "Example", "role": "Engineer",
    })
    assert said.status_code == 200, said.text
    row = store.get(said.json()["application"]["source_job_id"])
    assert row.link.server_id and row.status == "ready"
    assert (runs.run_dir(row.job_id) / "tailored.pdf").read_bytes() == b"%PDF Engineer"
