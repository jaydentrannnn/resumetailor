"""The admin page's routes: who gets in, what changes, what is logged, what never leaves."""

import json

import pytest
from fastapi.testclient import TestClient

from resume_tailor import accounts, config, workspace
from resume_tailor.accounts import admin_log, ai_access, archive, host, permissions, store
from resume_tailor.apply.funnel import mail_sync
from resume_tailor.apply.funnel import store as applications
from resume_tailor.apply.funnel.store_models import Application
from resume_tailor.infra import secret_store
from resume_tailor.link import settings as link_settings
from resume_tailor.web import app as web_app
from resume_tailor.web import jobs, template_ops
from resume_tailor.web.admin_schemas import HostStatus
from resume_tailor.web.routes import admin as admin_routes
from resume_tailor.web.routes import admin_server
from resume_tailor.web.schemas import JobSettings

SECRET = "sk-never-shown-again"


def browser(person_id):
    made = TestClient(web_app.app, base_url="http://localhost")
    made.cookies.set("rt_session", store.issue(person_id, "browser"))
    return made


@pytest.fixture
def ann(on_server):
    return browser(on_server.id)


@pytest.fixture
def bea(on_server):
    person = store.add_person("Bea", email="bea@example.com")
    store.accept_notice(person.id)
    return person


@pytest.fixture
def queue(monkeypatch):
    """A queue where nothing starts."""
    made = jobs.JobQueue()
    monkeypatch.setattr(made, "_ensure_worker", lambda: None)
    monkeypatch.setattr(jobs, "queue_singleton", made)
    return made


def ok(answer):
    assert answer.status_code == 200, answer.text
    return answer.json()


def log():
    return [(entry.action, entry.person_name, entry.detail) for entry in admin_log.entries()]


ADMIN_ROUTES = [
    (method.upper(), path.format(
        person_id="x", name="x", archive_id="x", provider="x", profile="x", run="x",
        file="resume.pdf",
    ))
    for path, methods in web_app.app.openapi()["paths"].items()
    if path.startswith("/api/admin") for method in methods
]


def test_only_an_admins_browser_gets_in(ann, bea, on_server):
    """Not a member, and not the admin's own laptop code."""
    member, outside = browser(bea.id), TestClient(web_app.app, base_url="http://localhost")
    assert len(ADMIN_ROUTES) > 20
    for method, path in ADMIN_ROUTES:
        assert member.request(method, path).status_code == 404, path
        assert outside.request(method, path).status_code == 401, path
        assert outside.request(method, path, headers=on_server.headers).status_code == 404, path
    assert ok(ann.get("/api/admin/people"))[1]["name"] == "Bea"


def test_a_desktop_has_no_admin_page():
    desktop = TestClient(web_app.app, base_url="http://localhost")
    for method, path in ADMIN_ROUTES:
        assert desktop.request(method, path).status_code == 404, path
    assert ok(desktop.get("/api/account"))["server"] is False


def test_people_come_and_change(ann, on_server, bea):
    added = ok(ann.post("/api/admin/people", json={"name": "Cy", "email": "Cy@Example.com"}))
    assert (added["email"], added["role"], added["browsers"]) == ("cy@example.com", "member", 0)
    where = f"/api/admin/people/{added['id']}"
    assert ann.post("/api/admin/people", json={"name": "cy"}).status_code == 409
    assert ann.patch(where, json={"email": "bea@example.com"}).status_code == 409
    changed = ok(ann.patch(where, json={"name": "Cyrus"}))
    assert (changed["name"], changed["email"]) == ("Cyrus", "cy@example.com")
    assert ok(ann.patch(where, json={"email": None}))["email"] is None
    assert ok(ann.patch(where, json={"status": "paused"}))["status"] == "paused"
    for body in ({"status": "paused"}, {"role": "member"}):
        assert ann.patch(f"/api/admin/people/{on_server.id}", json=body).status_code == 409
    assert ann.patch("/api/admin/people/Cyrus", json={}).status_code == 404  # by id only
    assert log()[:3] == [("paused", "Cyrus", ""), ("changed", "Cyrus", "email"),
                         ("changed", "Cyrus", "name")]


def test_permissions_are_checked_and_logged(ann, bea):
    where = f"/api/admin/people/{bea.id}"
    wanted = permissions.Permissions().model_dump() | {"ai": "granted", "nightly_limit": 3}
    assert ann.patch(where, json={"permissions": wanted}).status_code == 409  # no model
    wanted |= {"models": ["gemini-4-hydrogen"], "monthly_usd": 5}
    assert ok(ann.patch(where, json={"permissions": wanted}))["permissions"] == wanted
    action, name, detail = log()[0]
    assert (action, name) == ("changed permissions", "Bea")
    assert detail == "AI: my key; Models: gemini-4-hydrogen; Resumes per night: 3"
    wanted |= {"mail": True, "monthly_usd": 7.5, "storage_mb": 500}
    ok(ann.patch(where, json={"permissions": wanted}))
    assert log()[0][2] == "Monthly limit: $7.50; Email checks: on; Storage: 500 MB"
    assert set(permissions._LABELS) == set(permissions.Permissions.model_fields)


def test_sign_ins_are_made_and_ended(ann, bea, monkeypatch):
    where = f"/api/admin/people/{bea.id}"
    made = ok(ann.post(f"{where}/sign-in-link", headers={"X-Forwarded-Proto": "https"}))
    assert made["url"].startswith("https://localhost/?t=")
    token = made["url"].partition("?t=")[2]
    code = ok(ann.post(f"{where}/laptop-code"))["code"]
    assert store.who(link_settings.read_code(code).token, "laptop").id == bea.id
    ended = ok(ann.post(f"{where}/sign-out", json={"kind": "browser"}))
    assert ended["laptop"] and store.redeem(token) is None
    assert not ok(ann.post(f"{where}/sign-out", json={}))["laptop"]
    assert token not in str(log()) and code not in str(log())

    for name, value in {"PUBLIC_ADDRESS": "https://public.test/", "ACCESS_CLIENT_ID": "id",
                        "ACCESS_CLIENT_SECRET": "secret"}.items():
        monkeypatch.setenv(f"RESUME_TAILOR_{name}", value)
    found = link_settings.read_code(ok(ann.post(f"{where}/laptop-code"))["code"])
    assert (found.url, found.access_id, found.access_secret) == (
        "https://public.test", "id", "secret",
    )


def test_a_key_can_be_replaced_and_never_read(ann, bea):
    where = f"/api/admin/people/{bea.id}/keys"
    saved = ann.put(f"{where}/GEMINI_API_KEY", json={"value": SECRET})
    states = {key["name"]: key["set"] for key in ok(saved)["keys"]}
    assert states == {"GEMINI_API_KEY": True, "OPENAI_API_KEY": False,
                      "ANTHROPIC_API_KEY": False, "OLLAMA_API_KEY": False}
    with accounts.acting_as(bea.id):
        assert secret_store.get("api_key:GEMINI_API_KEY") == SECRET
    assert secret_store.get("api_key:GEMINI_API_KEY") is None  # Ann's own
    assert SECRET not in saved.text + ann.get("/api/admin/people").text + str(log())
    assert ann.put(f"{where}/ANYTHING", json={"value": "x"}).status_code == 404
    assert not any(key["set"] for key in ok(ann.delete(f"{where}/GEMINI_API_KEY"))["keys"])


def test_my_own_key_is_granted_and_never_read(ann):
    assert ok(ann.get("/api/admin/shared-keys"))[0]["set"] is False
    saved = ann.put("/api/admin/shared-keys/gemini", json={"value": SECRET})
    assert ok(saved) == [{"provider": "gemini", "label": "Gemini", "set": True}]
    assert SECRET not in saved.text + str(log())
    assert ann.put("/api/admin/shared-keys/openai", json={"value": "x"}).status_code == 404
    assert ok(ann.delete("/api/admin/shared-keys/gemini"))[0]["set"] is False
    assert {model["id"] for model in ok(ann.get("/api/admin/models"))} == set(ai_access.PRICES)


def test_a_mailbox_is_forgotten_in_every_profile(ann, bea):
    with accounts.acting_as(bea.id):
        workspace.create("First")
        other = workspace.create("Second")
        with config.use_context(config.context_for_workspace(other.id)):
            secret_store.set(mail_sync._secret_name(), SECRET)
    assert next(p for p in ok(ann.get("/api/admin/people")) if p["name"] == "Bea")["mailbox"]
    assert not ok(ann.delete(f"/api/admin/people/{bea.id}/mailbox"))["mailbox"]


def test_removing_someone_stops_their_work_first(ann, on_server, bea, queue, monkeypatch):
    with accounts.acting_as(bea.id):
        queue.submit("A job", JobSettings())
    where = f"/api/admin/people/{bea.id}"
    assert ann.request("DELETE", where, json={"confirm": "Ann"}).status_code == 422
    me = f"/api/admin/people/{on_server.id}"
    assert ann.request("DELETE", me, json={"confirm": "Ann"}).status_code == 409

    with monkeypatch.context() as patch:
        patch.setattr(admin_routes, "_STOP_S", 0.0)
        patch.setattr(mail_sync, "running", lambda: True)
        assert ann.request("DELETE", where, json={"confirm": "bea"}).status_code == 409
        patch.setattr(mail_sync, "running", lambda: False)
        with accounts.acting_as(bea.id), template_ops.LOCK:
            assert ann.request("DELETE", where, json={"confirm": "bea"}).status_code == 409
    assert store.get(bea.id).status == "paused" and not queue.everyones()

    kept = ok(ann.request("DELETE", where, json={"confirm": " bea "}))
    assert kept["name"] == "Bea" and store.get(bea.id) is None
    assert ok(ann.get("/api/admin/archives")) == [kept]
    assert ok(ann.delete(f"/api/admin/archives/{kept['id']}")) == [] and not archive.archives()
    assert [entry[0] for entry in log()] == ["deleted an archive", "removed"]


# ---- Their work ------------------------------------------------------------------------


@pytest.fixture
def work(bea):
    """One tailored resume and one application of Bea's, with a hostile address."""
    with accounts.acting_as(bea.id):
        workspace.activate(workspace.create("First").id)
        folder = config.OUTPUT_DIR / "jobs" / "run1"
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps({
            "status": "succeeded", "created_at": "2027-01-01T00:00:00+00:00",
            "metadata": {"company": "Acme", "role": "Engineer"},
        }), encoding="utf-8")
        (folder / "tailored.pdf").write_bytes(b"%PDF- Bea")
        applications.upsert(Application(
            source="manual", source_job_id="a1", company="Acme", role="Engineer",
            posting_url="javascript:alert(1)", notes="private note",
        ))
        profile = config.active_workspace_id()
    return f"/api/admin/people/{bea.id}/work", profile


def test_their_work_is_read_only_and_every_opening_is_logged(ann, work):
    where, profile = work
    answer = ann.get(where)
    shown = ok(answer)["profiles"][0]
    assert shown["resumes"][0]["files"] == ["resume.pdf"]
    assert shown["applications"][0]["company"] == "Acme"
    assert shown["applications"][0]["posting_url"] == ""  # only a web address is a link
    assert "private note" not in answer.text
    pdf = ann.get(f"{where}/resumes/{profile}/run1/resume.pdf")
    assert pdf.content == b"%PDF- Bea" and pdf.headers["cache-control"] == "no-store"
    assert log() == [("opened a file", "Bea", "resume.pdf, Acme"), ("opened their work", "Bea", "")]


@pytest.mark.parametrize("path", [
    "{profile}/run1/cover.pdf", "{profile}/run2/resume.pdf", "{profile}/run1/run.json",
    "{profile}/../resume.pdf", "{profile}/%2e%2e/resume.pdf", "{profile}/..%5c..%5cx/resume.pdf",
    "nobody/run1/resume.pdf", "%2e%2e/run1/resume.pdf",
])
def test_only_their_finished_files_open(ann, work, path):
    where, profile = work
    answer = ann.get(f"{where}/resumes/{path.format(profile=profile)}")
    assert answer.status_code in (404, 422), answer.text
    assert log() == []


# ---- The server ------------------------------------------------------------------------


def test_the_servers_state_and_limits(ann, bea, queue, monkeypatch):
    monkeypatch.setattr(admin_server, "_pdf_ok", lambda: True)
    with accounts.acting_as(bea.id):
        queue.submit("A job", JobSettings(), priority="background")
    health = ok(ann.put("/api/admin/server/settings", json={"jobs_at_once": 2}))
    assert health["settings"] == {"jobs_at_once": 2} and permissions.server().jobs_at_once == 2
    job = health["jobs"][0]
    assert (job["person"], job["status"], job["nightly"]) == ("Bea", "queued", True)
    assert ok(ann.get("/api/admin/log"))[0]["detail"] == "Jobs at once: 2"


def test_the_computer_under_the_app_is_asked_by_name(ann, monkeypatch):
    monkeypatch.setattr(admin_server, "_pdf_ok", lambda: True)
    asked = []
    monkeypatch.setattr(host, "ask", lambda action: asked.append(action) or HostStatus())
    assert ann.post("/api/admin/server/tasks", json={"action": "backup"}).status_code == 200
    assert ann.post("/api/admin/server/tasks", json={"action": "rm -rf"}).status_code == 422
    assert asked == ["backup"] and log() == [("asked for backup", "", "")]

    def refuse(_action):
        raise ValueError("A server task is already in progress.")

    monkeypatch.setattr(host, "ask", refuse)
    assert ann.post("/api/admin/server/tasks", json={"action": "update"}).status_code == 409


# ---- /api/account ----------------------------------------------------------------------


def test_a_member_reads_the_notice_before_anything_else(on_server):
    cy = store.add_person("Cy")
    web = browser(cy.id)
    permissions.save(cy.id, permissions.Permissions(
        ai="granted", models=("gemini-4-hydrogen",), monthly_usd=5,
    ))
    assert web.get("/api/jobs").json()["error"] == "notice"
    account = ok(web.get("/api/account"))
    assert account["notice_needed"] and not account["admin_page"] and not account["mail_allowed"]
    assert account["ai"] == {"access": "granted", "models": ["gemini-4-hydrogen"],
                             "monthly_usd": 5.0, "used_usd": 0.0}
    assert not ok(web.post("/api/account/accept-notice"))["notice_needed"]
    assert web.get("/api/jobs").status_code == 200
    assert ok(web.post("/api/account/sign-out")) == {"sign_out_url": None}
    assert web.get("/api/account").status_code == 401


def test_a_saved_local_time_gets_its_offset(ann, on_server):
    from datetime import datetime

    from resume_tailor.apply.funnel import scheduler

    scheduler._save_state(last_finished_at="2027-01-02T03:04:05", last_error="No source answered.")
    run = ok(ann.get("/api/admin/people"))[0]["last_nightly"]
    assert datetime.fromisoformat(run["at"]) == datetime(2027, 1, 2, 3, 4, 5).astimezone()
    assert run["error"] == "No source answered."
