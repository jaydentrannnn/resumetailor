"""A home server never opens the browser or handles the Workday password."""

import json
import secrets

import httpx
import pytest

from resume_tailor import config
from resume_tailor.accounts import store as accounts_store
from resume_tailor.apply.answers import profile
from resume_tailor.apply.discovery import fetch_browser, fetch_jd
from resume_tailor.apply.driver import browser, browser_launch
from resume_tailor.apply.funnel import (
    answer_harvest,
    come_back,
    daily_retry,
    operations,
    store_models,
)
from resume_tailor.infra import llm
from resume_tailor.web.schemas import ApplyOperationRequest, ApplySettings

MESSAGE = "Forms are filled in the laptop app."


@pytest.fixture(autouse=True)
def server(on_server, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Tried to reach a browser")

    for module, names in (
        (browser, ("cdp_browser", "async_cdp_browser", "focus_target", "open_target_ids")),
        (browser_launch, ("launch", "launch_status", "ensure_browser")),
        (fetch_browser, ("read",)),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)
    return on_server


@pytest.fixture
def client(server, client):
    client[0].headers.update(server.headers)
    return client


@pytest.mark.parametrize("mode,submit", [
    ("initial", False), ("continue", False), ("reopen", False), ("initial", True),
])
def test_no_fill_or_submit(client, mode, submit):
    request = ApplyOperationRequest(action="fill", fill_mode=mode, auto_submit=submit,
                                    model_provider="ollama", model_name="stub", application_ids=["one"])
    with pytest.raises(RuntimeError, match=MESSAGE):
        operations.start(request)
    with pytest.raises(RuntimeError, match=MESSAGE):
        operations._dispatch_items(None, request, ApplySettings(), None)
    result = client[0].post("/api/applications/operations", json=request.model_dump())
    assert result.status_code == 409 and result.json()["detail"] == MESSAGE


@pytest.mark.parametrize("action,path", [("inspect", "review/refresh"), ("correct", "corrections")])
def test_no_review(client, action, path):
    with pytest.raises(RuntimeError, match=MESSAGE):
        operations.start_review_action("one", action=action)
    correction = dict.fromkeys(["snapshot_id", "field_id", "expected_state_hash", "idempotency_key"], "x")
    result = client[0].post(f"/api/applications/one/{path}", json=correction)
    assert result.status_code == 409 and result.json()["detail"] == MESSAGE


@pytest.mark.parametrize("method,path", [
    ("get", "browser/status"), ("post", "browser/launch"), ("get", "applications/open-tabs"),
    ("post", "applications/one/review-tab"), ("post", "applications/one/keep-tab"),
])
def test_no_browser(client, method, path):
    response = client[0].request(method, "/api/" + path)
    assert response.status_code == 409 and response.json()["detail"] == MESSAGE


def test_no_watcher_or_comeback(monkeypatch):
    monkeypatch.setattr(browser, "open_targets", lambda: pytest.fail("polled open tabs"))
    answer_harvest._tick(answer_harvest._Pass({}, 0))
    fill = store_models.FillResult(status="awaiting_review", browser_target_id="tab")
    assert not come_back.eligible(fill, ApplySettings(), blocker_mode="continue", comebacks=0,
                                  model_unavailable="offline")
    assert operations._settled_while_waiting(None, store_models.Application(
        source="test", company="Example", role="Intern", source_job_id="one",
        status="awaiting_review", fill=fill,
    ), "one", "")


def test_js_shell_needs_browser_without_a_browser_attempt(monkeypatch):
    url = "https://example.test/careers"
    monkeypatch.setattr(fetch_jd.httpx, "get", lambda *a, **kw: httpx.Response(
        200, text="<body>Loading</body>", request=httpx.Request("GET", url)
    ))
    app = store_models.Application(source="test", source_job_id="one", company="Example",
                                   role="Intern", posting_url=url)
    assert daily_retry._retry_fetch(app).status == "needs_browser"


def test_only_the_password_is_refused(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(profile, "_stored_password", lambda: pytest.fail("read a password"))
    data = {"authorized_to_work": True, "workday_password": secrets.token_urlsafe()}
    assert c.put("/api/applicant-profile", json={"profile": data}).status_code == 409
    with pytest.raises(ValueError, match="laptop"):
        profile.save_profile(profile.ApplicantProfile(**data))
    assert not config.APPLICANT_PROFILE_PATH.exists()
    del data["workday_password"]
    assert c.put("/api/applicant-profile", json={"profile": data}).status_code == 200
    assert "workday_password" not in config.APPLICANT_PROFILE_PATH.read_text()
    # A profile file copied from an older laptop app may still hold one in plain text.
    config.APPLICANT_PROFILE_PATH.write_text(json.dumps(
        {"authorized_to_work": True, "workday_password": secrets.token_urlsafe()}
    ))
    response = c.get("/api/applicant-profile").json()
    for saved in config.APPLICANT_PROFILE_PATH.parent.glob("applicant_profile*"):
        assert "workday_password" not in saved.read_text()
    assert response["profile"]["authorized_to_work"] and not response["workday_password_set"]


@pytest.mark.parametrize("scheme,forwarded,secure", [
    ("http", "", False), ("https", "", True), ("http", "https", True),
])
def test_proxy_cookie_and_upload(client, server, monkeypatch, scheme, forwarded, secure):
    c, _ = client
    monkeypatch.setenv("RESUME_TAILOR_ALLOWED_HOSTS", "home.test")
    del c.headers["X-RT-Token"]
    base = f"{scheme}://home.test"
    res = c.get(base + "/", params={"t": accounts_store.issue(server.id, "signin")},
                headers={"X-Forwarded-Proto": forwarded}, follow_redirects=False)
    assert res.status_code == 303 and "t=" not in res.headers["location"]
    assert ("Secure" in res.headers["set-cookie"]) is secure
    origin = "https://home.test" if secure else base
    response = c.post(origin + "/api/applicant-profile/transcript", headers={"Origin": origin},
                      files={"file": ("resume.pdf", b"%PDF-1.4 stub", "application/pdf")})
    assert response.status_code == 200


def test_cloud_picker_and_errors(client, monkeypatch):
    base = "https://ollama.com/v1"
    monkeypatch.setattr(config, "OLLAMA_BASE_URL", base)
    key = secrets.token_urlsafe()
    monkeypatch.setattr(config, "credential", lambda name: key if name == "OLLAMA_API_KEY" else "")

    def models(url, *, headers, timeout):
        assert url == base + "/models" and headers.get("Authorization") == "Bearer " + key
        return httpx.Response(200, json={"data": [{"id": "example"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", models)
    assert client[0].get("/api/models/local").json()["models"] == ["example"]
    model = llm._OpenAICompatClient(base_url=base, api_key="", timeout=1, structured_mode="schema")
    for status in (401, 403, 404):
        with pytest.raises(llm.LLMError, match="Ollama Cloud") as error:
            model._check_status(httpx.Response(status), "missing")
        assert "signin" not in str(error.value)
    monkeypatch.setattr(config, "credential", lambda name: "")
    assert "API key" in client[0].get("/api/models/local").json()["detail"]


def test_no_local_google_sign_in(client):
    assert client[0].post("/api/vertex/auth").status_code == 404
