"""The MCP process follows the active profile and keeps the two credentials apart."""

import secrets

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import Response

from resume_tailor import config, workspace
from resume_tailor.link import settings
from resume_tailor.mcp_server import tools
from resume_tailor.mcp_server.client import BackendClient, BackendError, endpoint
from resume_tailor.web import security

HOME = "https://home.test"
LOCAL = "http://localhost:8917"


@pytest.fixture
def apps(monkeypatch, tmp_path):
    monkeypatch.delenv("RESUME_TAILOR_API", raising=False)
    monkeypatch.delenv("RESUME_TAILOR_ROLE", raising=False)
    monkeypatch.delenv("RESUME_TAILOR_TOKEN", raising=False)
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(config, "OUTPUT_ROOT", tmp_path / "out")
    monkeypatch.setattr(config, "_DEFAULT", config.default_context())
    security.write_server_url(LOCAL)
    local_secret = secrets.token_urlsafe()
    security.write_token_file(local_secret)
    home = settings.Connection(HOME, secrets.token_urlsafe(), secrets.token_urlsafe(),
                               secrets.token_urlsafe(), workspace_id="linked")
    workspace.write_index({"active_id": "linked", "entries": [{"id": "linked"}]})
    settings.save(home)
    closed = set()

    def fake(name):
        app = FastAPI()

        @app.api_route("/{path:path}", methods=["GET", "POST", "PUT"])
        async def answer(request: Request, path: str):
            if name in closed:
                raise httpx.ConnectError("closed")
            if name == "home":
                assert all(request.headers.get(k) == v for k, v in home.headers().items())
            else:
                assert request.headers.get(settings.TOKEN_HEADER) == local_secret
                assert "CF-Access-Client-Secret" not in request.headers
            if path.endswith("/download.docx"):
                return Response(content=b"file")
            return {"app": name, "path": path}

        return httpx.ASGITransport(app=app)

    transports = {"home.test": fake("home"), "localhost": fake("laptop")}

    class Route(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            return await transports[request.url.host].handle_async_request(request)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=Route(), **kw))
    return closed


@pytest.mark.asyncio
async def test_tools_route_by_area_and_profile(apps):
    client = BackendClient.from_env()
    try:
        assert endpoint()[0] == HOME and config.active_workspace_id() == "linked"
        for path in ("config", "settings", "master-resume", "jobs", "jobs/j/answer",
                     "jobs/j/packet.json", "verify-claim", "applications", "applications/operations",
                     "applications/one/follow-up", "applications/one/interview-prep",
                     "applications/one/company-research", "mail/messages", "mail/action-items"):
            assert (await client.request("GET", "/api/" + path))["app"] == "home"
        for path in ("applicant-profile", "answer-memory", "answer-memory/1", "browser/status",
                     "workspaces", "workspaces/other/activate",
                     "applications/open-tabs", "applications/one/review-tab"):
            assert (await client.request("GET", "/api/" + path))["app"] == "laptop"
        workspace.write_index({"active_id": "other", "entries": [{"id": "other"}]})
        assert (await client.get_config())["app"] == "laptop"
        assert config.active_workspace_id() == "other"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_down_is_specific_and_never_falls_through(apps):
    client = BackendClient.from_env()
    try:
        apps.add("home")
        with pytest.raises(BackendError, match="home server"):
            await client.get_config()
        assert (await client.request("GET", "/api/applicant-profile"))["app"] == "laptop"
        apps.clear()
        apps.add("laptop")
        with pytest.raises(BackendError, match="laptop app"):
            await client.request("GET", "/api/answer-memory")
        assert (await client.list_jobs())["app"] == "home"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_explicit_api_and_unlinked_keep_local_behaviour(apps, monkeypatch):
    for explicit in (True, False):
        if explicit:
            monkeypatch.setenv("RESUME_TAILOR_API", LOCAL)
        else:
            monkeypatch.delenv("RESUME_TAILOR_API")
            settings.forget()
        client = BackendClient.from_env()
        try:
            assert endpoint()[0] == LOCAL
            assert (await client.get_config())["app"] == "laptop"
            assert (await client.request("GET", "/api/applicant-profile"))["app"] == "laptop"
        finally:
            await client.aclose()


@pytest.mark.asyncio
async def test_file_links_never_embed_credentials_or_invent_a_local_copy(apps):
    client = BackendClient.from_env()
    try:
        result = await tools.read_artifact(client, "j", "resume_docx")
        assert result["download_url"] == HOME + "/api/jobs/j/download.docx"
        assert "sign in" in result["message"] and "disk_path" not in result
        local = config.OUTPUT_DIR / "jobs" / "j" / "tailored.docx"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"file")
        assert (await tools.read_artifact(client, "j", "resume_docx"))["disk_path"] == str(local)
    finally:
        await client.aclose()
