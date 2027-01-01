"""HTTP isolation, including live jobs, persisted jobs and all nested archive members."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from resume_tailor import config, workspace
from resume_tailor.apply.funnel import mail_imap
from resume_tailor.document import convert
from resume_tailor.infra import vertex_catalog
from resume_tailor.mcp_server.client import BackendClient, BackendError
from resume_tailor.web import app as web_app
from resume_tailor.web import template_install, template_ops
from resume_tailor.web.routes import discovery, system
from tests.accounts.person_cases import arguments, file_cases, inputs, path_cases
from tests.accounts.two_people import (
    ACCENT,
    KEY,
    PRIVATE,
    check_response,
    private,
    response_bytes,
    snapshot,
)

# These are also an inventory of the seeded data the route sweep can actually reach.
VISIBLE = [
    "master-resume",
    "master-resume/versions",
    "resume-outline",
    "workspaces",
    "settings",
    "model-queue",
    "libraries",
    "applicant-profile",
    "answer-memory",
    "applications",
    "applications/operations",
    "applications/operations/{operation_id}",
    "applications/{source_job_id}",
    "applications/export.csv",
    "applications/report.html",
    "applications/{source_job_id}/company-research",
    "applications/{application_id}/submit-evidence",
    "applications/{application_id}/submit-evidence/{stamp}/{name}",
    "applications/{application_id}/attempts/{number}/files/{name}",
    "jobs",
    "jobs/{job_id}",
    "jobs/{job_id}/preview.pdf",
    "jobs/{job_id}/download.pdf",
    "jobs/{job_id}/download.docx",
    "jobs/{job_id}/cover-letter.docx",
    "jobs/{job_id}/cover-letter.pdf",
    "jobs/{job_id}/cover-letter/preview.pdf",
    "jobs/{job_id}/cover-letter.md",
    "jobs/{job_id}/skills.md",
    "jobs/{job_id}/expansion.md",
    "jobs/{job_id}/packet.json",
    "template/library",
    "template/library/{entry_id}/thumb.png",
    "template/preview.pdf",
    "template/drafts/{sha}",
    "template/adjustments/preview/{key}/{page}.png",
    "cover-letter/settings",
    "diagnostics.zip",
    "data/export.zip",
    "pay/datasets",
    "evidence",
    "tracker",
    "mail/account",
    "mail/messages",
    "mail/messages/{mail_id}",
    "mail/proposals",
    "mail/action-items",
    "link/status",
    "link/ready",
    "link/applications/{server_id}/bundle.zip",
]


def test_positive_controls(server):
    missing = []
    for route in VISIBLE:
        path = route.format(**arguments(server, route))
        response = server.client.get("/api/" + path, headers=server.ann.headers)
        private(response)
        if response.status_code != 200 or PRIVATE.lower().encode() not in response_bytes(response):
            missing.append((path, response.status_code, response.content[:100]))
    assert not missing, str(missing)
    assert (
        server.client.get("/api/appearance", headers=server.ann.headers).json()["accent"].lower()
        == ACCENT
    )
    assert server.client.get("/api/secrets/" + KEY, headers=server.ann.headers).json()["set"]
    assert not server.request("GET", "secrets/" + KEY).json()["set"]
    assert (
        PRIVATE + "Password"
        not in server.client.get("/api/mail/account", headers=server.ann.headers).text
    )
    before = snapshot()
    bob = server.bob
    for path in (
        "master-resume",
        "applications/" + bob.sent,
        "jobs/" + bob.run,
        f"jobs/{bob.run}/download.docx",
        f"link/applications/{bob.app}/bundle.zip",
    ):
        answer = server.request("GET", path)
        check_response(answer)
        assert answer.status_code == 200 and bob.mark.lower().encode() in response_bytes(answer), (
            path
        )
    assert (
        server.request(
            "PUT", f"applications/{bob.sent}/notes", json={"notes": "only Bob"}
        ).status_code
        == 200
    )
    assert "only Bob" in server.request("GET", "applications/" + bob.sent).text
    assert snapshot() == before


@pytest.fixture
def cases(server, monkeypatch):
    monkeypatch.setattr(vertex_catalog, "suggestions", lambda: [])
    monkeypatch.setattr(discovery.boards, "list_board", lambda *args: [])
    monkeypatch.setattr(discovery.sources, "fetch_readme", lambda url: "# Empty")
    monkeypatch.setattr(discovery.sources, "fetch_source_rows", lambda src: ([], []))
    monkeypatch.setattr(web_app, "_start_daily_run", lambda: None)
    monkeypatch.setattr(mail_imap, "test", lambda *args: 1)
    monkeypatch.setattr(convert, "convert", lambda source, target: target.write_bytes(b"%PDF test"))
    monkeypatch.setattr(system, "_PDF_CHECK", None)

    def offline(*args, **kwargs):
        raise httpx.ConnectError("offline")

    def no_build(**kwargs):
        # Validate and stage the upload, but never launch a subprocess.
        raise template_ops.TemplateBuildError("Offline build")

    monkeypatch.setattr(template_install, "_run_build", no_build)
    monkeypatch.setattr(httpx, "get", offline)
    return list(inputs(server))


def assert_route_inventory(cases):
    expected = {
        (method.upper(), path.removeprefix("/api/"))
        for path, methods in web_app.app.openapi()["paths"].items()
        for method in methods
    }
    covered = {(method, route) for method, route, _ in cases}
    assert expected == covered, (
        f"Add a two-person case in tests/accounts/person_cases.py for {expected - covered}. "
        f"Remove stale cases for {covered - expected}."
    )
    assert len(cases) == len(covered)


def exercise(server, requests):
    before = snapshot()
    for method, path, kwargs in requests:
        answer = server.request(method, path, **kwargs)
        check_response(answer)
        if path == "jobs/" + server.ids["queued"]:
            assert answer.status_code == 404
        assert not server.refusals, (method, path, server.refusals)
        assert snapshot() == before, (method, path)


@pytest.mark.parametrize(
    "path",
    [
        "extension-pairings",
        "extension/status",
        "extension/lookup",
        "vertex/auth/123",
        "desktop/autostart",
    ],
)
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="security.py returns the server-only 404 before Cache-Control middleware",
)
def test_server_gate_cache_control(on_server, path):
    private(TestClient(web_app.app).get("/api/" + path, headers=on_server.headers))


def test_every_route_as_the_wrong_person(server, cases):
    assert_route_inventory(cases)
    requests = [(m, route.format(**arguments(server, route)), kwargs) for m, route, kwargs in cases]
    queued = "jobs/" + server.ids["queued"]
    exercise(server, [("GET", queued, {}), ("DELETE", queued, {}), *requests])


def test_laptop_link_and_mcp_with_bobs_code(server):
    ann, bob = server.ann, server.bob
    before = snapshot()
    answer = server.request("POST", "link/check", json={"server_ids": [ann.app, bob.app]})
    check_response(answer)
    assert [row["known"] for row in answer.json()["rows"]] == [False, True]
    for method, suffix, kwargs in (
        ("GET", "bundle.zip", {}),
        ("POST", "taken", {"json": {"run_id": ann.run}}),
    ):
        answer = server.request(method, f"link/applications/{ann.app}/{suffix}", **kwargs)
        check_response(answer)
        assert answer.status_code == 404
    ready = server.request("GET", "link/ready")
    check_response(ready)
    assert [row["server_id"] for row in ready.json()["applications"]] == [bob.app]

    async def inspect(response):
        await response.aread()
        check_response(response)

    async def through_mcp():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=web_app.app),
            base_url="http://testserver",
            headers=bob.headers,
            event_hooks={"response": [inspect]},
        ) as http:
            client = BackendClient(http)
            assert bob.mark in str(await client.get_job(bob.run))
            assert bob.mark in str(await client.get_application(bob.sent))
            assert ann.run not in str(await client.list_jobs())
            assert ann.app not in str(await client.list_applications())
            for call, args in (
                (client.get_job, (ann.run,)),
                (client.get_job, (server.ids["queued"],)),
                (client.get_job_packet, (ann.run,)),
                (client.get_application, (ann.sent,)),
                (client.mark_application, (ann.app, "skipped")),
                (client.activate_workspace, (server.ids["workspace_id"],)),
            ):
                with pytest.raises(BackendError) as error:
                    await call(*args)
                assert error.value.status_code in (400, 404)

    asyncio.run(through_mcp())
    assert snapshot() == before


def test_path_parameters_as_the_wrong_person(server, cases):
    exercise(
        server,
        (
            (method, path, data)
            for method, route, kwargs in cases
            for path, data in path_cases(server, route, kwargs)
        ),
    )


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@pytest.mark.xfail(
    strict=True,
    raises=ValueError,
    reason="workspace.create/rename let overlong label ValueError escape as 500",
)
def test_absolute_profile_label(isolated_server, method):
    _, _, headers, _ = isolated_server
    other = workspace.create("Research")
    path = "/api/workspaces"
    body = {"label": str(config.MASTER_RESUME_PATH.absolute())}
    if method == "POST":
        body["copy_from"] = other.id
    else:
        path += "/" + other.id
    before = snapshot()
    try:
        check_response(TestClient(web_app.app).request(method, path, headers=headers, json=body))
    finally:
        assert snapshot() == before


def test_file_fields_as_the_wrong_person(server, cases):
    exercise(
        server,
        (
            (method, path, data)
            for method, route, kwargs in cases
            for path, data in file_cases(server, route, kwargs)
        ),
    )
