"""Explicit inventory of /api operations. Keep the real-id cases valid before varying paths."""

import json
from string import Formatter
from urllib.parse import quote

from resume_tailor import config
from resume_tailor.document import template_profile
from resume_tailor.link import copies, models
from tests.accounts.two_people import KEY
from tests.fixtures import _docx_bytes, _full_featured_resume, synthetic_resume

GET = [
    "appearance",
    "model-queue",
    "config",
    "settings",
    "jobs",
    "resume-outline",
    "jobs/{job_id}",
    "jobs/{job_id}/events",
    "jobs/{job_id}/bullets",
    "jobs/{job_id}/preview.pdf",
    "jobs/{job_id}/download.pdf",
    "jobs/{job_id}/download.docx",
    "jobs/{job_id}/expansion.md",
    "jobs/{job_id}/skills.md",
    "jobs/{job_id}/cover-letter.md",
    "jobs/{job_id}/cover-letter.docx",
    "jobs/{job_id}/cover-letter.pdf",
    "jobs/{job_id}/cover-letter/preview.pdf",
    "jobs/{job_id}/packet.json",
    "applications/follow-ups",
    "applications/report.html",
    "applications/{source_job_id}/interview-prep",
    "applicant-profile",
    "browser/status",
    "applications/open-tabs",
    "applications/revision",
    "applications/progress",
    "applications/skill-gaps",
    "applications",
    "applications/operations",
    "applications/operations/{operation_id}",
    "applications/daily-status",
    "applications/export.csv",
    "applications/{source_job_id}",
    "master-resume",
    "master-resume/versions",
    "master-resume/skills",
    "master-resume/duplicates",
    "template",
    "template/preview.pdf",
    "template/state",
    "template/calibrate",
    "template/library",
    "template/library/{entry_id}/thumb.png",
    "template/defaults",
    "template/defaults/{name}/thumb.png",
    "libraries",
    "workspaces",
    "health",
    "diagnostics.zip",
    "cache",
    "secrets",
    "secrets/{name}",
    "setup-status",
    "models/local",
    "usage",
    "data/info",
    "data/export.zip",
    "onboarding",
    "home-server",
    "answer-memory",
    "automation",
    "applications/{application_id}/submit-evidence",
    "applications/{application_id}/submit-evidence/{stamp}/{name}",
    "applications/{application_id}/attempts/{number}/files/{name}",
    "apply/sources/sections",
    "apply/watchlists",
    "apply/catalog",
    "apply/sources/status",
    "extension-pairings",
    "extension-captures",
    "extension/status",
    "extension/lookup",
    "update",
    "reference/profile-options",
    "apply/search-presets",
    "apply/search-presets/build",
    "cover-letter/settings",
    "cover-letter/starter",
    "template/edit-session",
    "template/adjustments",
    "template/fonts",
    "template/adjustments/preview/{key}/{page}.png",
    "template/drafts/{sha}",
    "vertex/connection",
    "vertex/auth/{flow_id}",
    "vertex/projects",
    "vertex/models",
    "desktop/autostart",
    "mail/search-plan",
    "mail/messages",
    "mail/proposals",
    "applications/{source_job_id}/pay",
    "pay/datasets",
    "applications/{source_job_id}/company-research",
    "evidence",
    "tracker",
    "mail/account",
    "mail/mailbox",
    "mail/mailbox/{listed_id}",
    "mail/messages/{mail_id}",
    "mail/action-items",
    "agent/connect",
    "agent/kit.zip",
    "link/status",
    "link/ready",
    "link/applications/{server_id}/bundle.zip",
    "link/copy",
    "account",
    "admin/people",
    "admin/people/{person_id}/work",
    "admin/people/{person_id}/work/resumes/{profile}/{run}/{file}",
    "admin/archives",
    "admin/server",
    "admin/shared-keys",
    "admin/models",
    "admin/log",
    "components",
]

DELETE = [
    "jobs/{job_id}",
    "applicant-profile/transcript",
    "applicant-profile/portfolio",
    "template/library/{entry_id}",
    "workspaces/{workspace_id}",
    "cache",
    "secrets/{name}",
    "home-server",
    "answer-memory/{answer_id}",
    "extension-pairings/{pairing_id}",
    "cover-letter/own",
    "template/edit-session",
    "vertex/connection",
    "vertex/auth/{flow_id}",
    "pay/datasets/{dataset_id}",
    "applications/{source_job_id}/company-research/facts/{fact_id}",
    "evidence/sources/{source_id}",
    "mail/account",
    "admin/people/{person_id}/keys/{name}",
    "admin/people/{person_id}/mailbox",
    "admin/archives/{archive_id}",
    "admin/shared-keys/{provider}",
    "components/{part_id}",
]

POST = [
    "jobs/{job_id}/expansion",
    "jobs/{job_id}/packet/rebuild",
    "browser/launch",
    "applications/{source_job_id}/keep-tab",
    "applications/{source_job_id}/undo-submitted",
    "applications/{source_job_id}/review-tab",
    "applications/{source_job_id}/review/refresh",
    "applications/daily-run",
    "applications/{source_job_id}/retry",
    "master-resume/restore/{version}",
    "master-resume/skills/refresh",
    "template/calibrate",
    "template/library/{entry_id}/activate",
    "template/library/{entry_id}/revert-fixed",
    "template/defaults/{name}/install",
    "workspaces/{workspace_id}/activate",
    "pdf/test",
    "data/export/save",
    "home-server/sync",
    "extension-pairings/code",
    "extension/applications/{application_id}/prepare",
    "extension/applications/{application_id}/fill",
    "update/check",
    "update/install",
    "template/edit-session",
    "template/edit-session/open",
    "template/edit-session/import",
    "vertex/auth",
    "desktop/save-as",
    "jobs/{job_id}/files/{kind}/{action}",
    "mail/proposals/{proposal_id}/dismiss",
    "mail/proposals/{proposal_id}/undo",
    "evidence/sources/{source_id}/scan",
    "evidence/proposals/{pid}/dismiss",
    "evidence/proposals/{pid}/reopen",
    "mail/account/check",
    "mail/action-items/{item_id}/done",
    "mail/action-items/{item_id}/reopen",
    "account/accept-notice",
    "account/sign-out",
    "admin/people/{person_id}/sign-in-link",
    "admin/people/{person_id}/laptop-code",
    "components/{part_id}",
    "components/{part_id}/cancel",
]


def arguments(server, path):
    ids = server.ids.copy()
    ids.update(kind="resume-pdf", action="open", flow_id=server.ann.id, pairing_id=server.ann.id)
    ids.update(person_id=server.ann.id, archive_id=server.ann.id, provider="gemini", part_id="libreoffice", role="heavy",
               profile=ids["workspace_id"], run=server.ann.run, file="resume.pdf")
    if "attempts/" in path:
        ids["name"] = "tailored.pdf"
    elif "submit-evidence/" in path:
        ids["name"] = "after.json"
    else:
        ids["name"] = KEY if path.startswith(("secrets/", "admin/")) else ids["entry_id"]
    if path.endswith("/events"):
        ids["job_id"] = ids["queued"]
    return ids


def inputs(server):
    ann, ids = server.ann, server.ids
    path = str(ann.posting)
    name = ids["workspace_id"]
    source = dict(kind="job_search", id=ann.app, name=path, query=ann.sent, provider="usajobs")
    settings = dict(apply={"sources": [source]}, model_name=name, rewrite_style=path)
    posting = dict(
        jd_text="Engineer " + path,
        settings=settings,
        metadata=dict(source_job_id=ann.sent, company=name, role=path),
    )
    app_ids = [ann.sent, ann.app]
    jd_url = "https://example.invalid/" + ann.sent
    query = {
        "mail/messages": dict(app_id=ann.sent),
        "template/preview.pdf": dict(revision=ids["revision"]),
        "extension/lookup": dict(url=jd_url),
        "apply/sources/sections": dict(url=path),
        "apply/search-presets/build": dict(positions=[ann.app], level=name),
        "vertex/projects": dict(page_token=ann.id),
        "desktop/save-as": dict(name=path),
        "data/export.zip": dict(include_output=True),
    }
    master = synthetic_resume().model_dump(mode="json", by_alias=True)
    master["contact"]["name"] = path
    merge = dict(resume=master, decisions={ann.app: name}, revision=ids["revision"])
    at = "2026-12-18T11:00:00+00:00"
    change = dict(change_id=models.change_id(0, "submitted", at), status="submitted", at=at)
    row = dict(
        source="test",
        source_job_id=ann.app,
        company=name,
        role="Engineer",
        posting_url=jd_url,
        jd_text_path=path,
        job_id=ann.run,
    )
    profile = template_profile.load_profile().model_dump(mode="json")
    bodies = {
        "PUT theme": dict(preference="light"),
        "PUT appearance": dict(scale=1.25),
        "PUT model-queue": dict(local_concurrency=2),
        "PUT settings": dict(settings=settings),
        "PUT settings/target-field": dict(target_field="cs"),
        "POST jobs/estimate": posting,
        "POST jobs/history/delete": dict(job_ids=[ann.run, ids["queued"], path]),
        "POST jobs/{job_id}/rerender": dict(edits={ann.sent: path}, removed=[ann.app]),
        "POST jobs/{job_id}/artifact-usage": dict(artifact="skills", action="copy"),
        "POST jobs/{job_id}/cover-letter": dict(instruction=path),
        "POST verify-claim": dict(job_id=ann.run, text=path),
        "POST jobs/{job_id}/send-to-apply": dict(posting_url=jd_url, company=name, role=path),
        "POST applications/no-reply": dict(application_ids=app_ids),
        "POST applications/{source_job_id}/interview-prep": dict(stage="technical"),
        "POST applications/{source_job_id}/follow-up": dict(recipient=name),
        "POST applications/{source_job_id}/resume-acknowledgement": dict(revision=ids["revision"]),
        "PUT applicant-profile": dict(
            profile=dict(
                first_name=name,
                transcript_path=str(
                    config.APPLICANT_PROFILE_PATH.parent / "files" / "transcript.pdf"
                ),
                portfolio_path=str(ann.folder / "tailored.pdf"),
            )
        ),
        "POST applicant-profile/merge-custom-answer": dict(question=path),
        "POST jobs/{job_id}/answer": dict(question=path),
        "POST applications/archive": dict(application_ids=app_ids, archived=True),
        "POST applications/operations": dict(
            action="prepare", application_ids=app_ids, model_provider="ollama", model_name=name
        ),
        "POST applications/operations/{operation_id}/control": dict(
            action="cancel", application_id=ann.sent
        ),
        "POST applications/{source_job_id}/corrections": dict(
            snapshot_id=ann.id[:10],
            field_id=ann.app,
            expected_state_hash=ids["sha"],
            value=path,
            option_ids=app_ids,
            idempotency_key=ann.id,
        ),
        "POST applications/{source_job_id}/status": dict(status="skipped", note=path),
        "PUT applications/{source_job_id}/notes": dict(notes=path),
        "POST applications/{source_job_id}/outcomes": dict(type="interview_invited", note=path),
        "PATCH applications/{source_job_id}/outcomes/{event_id}": dict(void=True),
        "PUT master-resume": master,
        "POST master-resume/validate": master,
        "POST master-resume/merge/preview": merge,
        "POST master-resume/duplicates/merge": dict(keep=ann.app, drop=ann.sent),
        "POST master-resume/merge": merge,
        "POST template/analyze/remap": dict(source_sha256=ids["sha"], overrides={}),
        "POST template/preview/source": dict(source_sha256=ids["sha"]),
        "POST template/preview/draft": dict(source_sha256=ids["sha"], profile=profile),
        "PATCH template/library/{entry_id}": dict(label=name),
        "POST libraries/additions": dict(kind="term", value=name),
        "POST libraries/additions/remove": dict(kind="term", value=name),
        "POST libraries/hidden": dict(kind="term", value=name, hidden=True),
        "POST libraries/proposals": dict(jd_text=path),
        "POST libraries/proposals/approve": dict(
            proposal_ids=[ids["pid"]], targets={ids["pid"]: name}
        ),
        "POST libraries/proposals/reject": dict(proposal_ids=[ids["pid"]]),
        "POST workspaces": dict(label="Copied", copy_from=name),
        "PATCH workspaces/{workspace_id}": dict(label="Changed"),
        "PUT secrets/{name}": dict(value="different"),
        "POST models/test": dict(settings=settings),
        "POST data/reset": dict(confirm=name),
        "PUT onboarding": dict(field="cs"),
        "POST home-server/connect": dict(code=ann.id),
        "PUT components/pdf-engine": dict(engine="soffice"),
        "POST jd/fetch": dict(url=path),
        "PUT answer-memory/{answer_id}": dict(answer=path),
        "POST answer-memory": dict(label="Which project?", answer=path),
        "PUT automation": dict(paused=False),
        "POST apply/boards/resolve": dict(ats="greenhouse", slug=name, company=name),
        "POST apply/sources/inspect": dict(url=path),
        "POST apply/sources/test": dict(source=source),
        "POST extension/pair/complete": dict(code="123456", label=name),
        "POST extension/capture": dict(url=jd_url, jd_text=path, company=name),
        "POST extension/lookup-batch": dict(urls=[jd_url]),
        "POST extension/capture-stubs": dict(cards=[dict(url=jd_url, company=name, role=path)]),
        "PUT cover-letter/settings": dict(closing_text=path),
        "POST cover-letter/preview": dict(closing_text=path),
        "POST template/adjustments": dict(font_family=name),
        "POST template/adjustments/preview": dict(font_family=name),
        "POST desktop/title": dict(title=path),
        "PUT desktop/autostart": dict(enabled=False),
        "POST mail/messages": dict(messages=[dict(message_id=ann.sent, body=path)]),
        "POST mail/proposals/{proposal_id}/accept": dict(signal="sent", app_id=ann.sent),
        "POST applications/{source_job_id}/company-research": dict(notes=[path]),
        "POST evidence/github": dict(target=path),
        "POST evidence/text": dict(title=name, text=path, scan=False),
        "POST evidence/proposals/{pid}/add": dict(
            text=path, target_entry_id=ann.app, section_id=name
        ),
        "POST evidence/proposals/{pid}/matching-only": dict(target_entry_id=ann.app),
        "POST tracker/{source_job_id}/move": dict(column="interview"),
        "POST tracker/{source_job_id}/undo": dict(receipt=dict(added=[ids["event_id"]])),
        "PUT mail/account": dict(host="imap.example.invalid", username=name, password="dummy"),
        "POST mail/account/test": dict(
            host="imap.example.invalid", username=name, password="dummy"
        ),
        "POST link/applications/{server_id}/taken": dict(run_id=ann.run),
        "POST link/results": dict(
            results=[dict(server_id=ann.app, run_id=ann.run, changes=[change])]
        ),
        "POST link/check": dict(server_ids=app_ids),
        "POST link/postings": dict(postings=[dict(laptop_id=ann.app, row=row, jd_text=path)]),
        "POST link/copy/files": dict(names=[path, "data/master_resume.json"]),
        "POST link/learned": dict(profile=dict(transcript_path=path, city=name)),
        "POST link/ai/{role}/chat/completions": dict(
            messages=[dict(role="user", content=path)], max_tokens=10
        ),
        "POST admin/people": dict(name="Mallory", role="admin"),
        "PATCH admin/people/{person_id}": dict(status="paused"),
        "DELETE admin/people/{person_id}": dict(confirm="Ann"),
        "POST admin/people/{person_id}/sign-out": {},
        "PUT admin/people/{person_id}/keys/{name}": dict(value=name),
        "PUT admin/shared-keys/{provider}": dict(value=name),
        "PUT admin/server/settings": dict(jobs_at_once=8),
        "POST admin/server/tasks": dict(action="rollback"),
        # This leaves Bob busy. Keep it after routes which require an idle queue.
        "POST jobs": posting,
    }
    doc = _docx_bytes(_full_featured_resume)
    csv = b"role,currency,period,median\nEngineer,USD,year,65000"
    mapping = {key: key for key in ("role", "currency", "period", "median")}
    uploads = {
        "applicant-profile/transcript": ("transcript.pdf", b"%PDF local", {}),
        "applicant-profile/portfolio": ("portfolio.pdf", b"%PDF local", {}),
        "master-resume/import": ("resume.docx", doc, {"use_model": "false"}),
        "template": ("resume.docx", doc, {"profile": json.dumps(profile), "label": name}),
        "template/analyze": ("resume.docx", doc, {}),
        "data/import": ("data.zip", b"invalid", {}),
        "jd/extract-file": ("jd.txt", path.encode(), {}),
        "cover-letter/own": ("letter.docx", doc, {}),
        "pay/datasets/preview": ("pay.csv", csv, {}),
        "pay/datasets": ("pay.csv", csv, {"mapping": json.dumps(mapping), "name": name}),
        "evidence/file": ("report.txt", path.encode(), {"title": name, "scan": "false"}),
    }
    for method, paths in (("GET", GET), ("DELETE", DELETE), ("POST", POST)):
        for route in paths:
            yield method, route, {"params": query[route]} if route in query else {}
    for route, (filename, raw, fields) in uploads.items():
        yield "POST", route, dict(files={"file": (filename, raw)}, data=fields)
    yield "POST", "link/copy", {"content": _copy(path)}
    for key, body in bodies.items():
        method, route = key.split()
        yield method, route, {"json": body}


def _copy(path, name="data/applicant_profile.json"):
    """A laptop's copy whose application details name somebody else's file."""
    details = json.dumps({"first_name": "Bob", "transcript_path": path, "portfolio_path": path})
    return copies.pack({name: details.encode()})


def spellings(server):
    relative = f"../../{server.ann.id}/workspaces/{server.ids['workspace_id']}"
    yield ".."
    yield "%2E%2E"  # HTTP clients can normalize a raw parent component away.
    yield str(server.ann.posting)
    for value in (relative, relative.replace("/", "\\")):
        yield value
        encoded = quote(value, safe="").replace(".", "%2E")
        yield encoded
        yield quote(encoded, safe="")


def path_cases(server, route, kwargs):
    args = arguments(server, route)
    for _, field, *_ in Formatter().parse(route):
        if field:
            for value in spellings(server):
                yield route.format(**{**args, field: value}), kwargs


# These body fields are used as file names, directory names, or keys for paths.
# Try them even on routes that have no path parameter.
FILE_FIELDS = {
    "workspaces": ("copy_from", "label"),
    "workspaces/{workspace_id}": ("label",),
    "template/library/{entry_id}": ("label",),
    "template/analyze/remap": ("source_sha256",),
    "template/preview/source": ("source_sha256",),
    "template/preview/draft": ("source_sha256",),
    "verify-claim": ("job_id",),
    "jobs/history/delete": ("job_ids",),
    "link/check": ("server_ids",),
    "link/applications/{server_id}/taken": ("run_id",),
}


def file_cases(server, route, kwargs):
    path = route.format(**arguments(server, route))
    for value in spellings(server):
        if "json" in kwargs:
            for field in FILE_FIELDS.get(route, ()):
                replacement = [value] if field.endswith("_ids") else value
                yield path, {"json": {**kwargs["json"], field: replacement}}
        if route == "link/postings":
            [posting] = kwargs["json"]["postings"]
            row = {**posting["row"], "source_job_id": value, "posting_url": ""}
            yield path, {"json": {"postings": [{**posting, "laptop_id": value, "row": row}]}}
        if route == "link/results":
            [result] = kwargs["json"]["results"]
            yield path, {"json": {"results": [{**result, "server_id": value, "run_id": value}]}}
        if route == "link/copy":
            for name in (value, f"data/files/{value}", f"templates/{value}"):
                yield path, {"content": _copy(value, name)}
        if route == "link/copy/files":
            names = [value, f"data/files/{value}", f"templates/{value}"]
            yield path, {"json": {"names": names}}
        if "files" in kwargs:
            filename, content = kwargs["files"]["file"]
            data = dict(kwargs["data"])
            if route == "template":
                data["label"] = value
            if route == "pay/datasets":
                data["name"] = value
            yield (
                path,
                dict(files={"file": (value + "." + filename.split(".")[-1], content)}, data=data),
            )
        if route == "desktop/save-as":
            yield path, {"params": {"name": value}}
        if route == "template/preview.pdf":
            yield path, {"params": {"revision": value}}
        if route == "apply/search-presets/build":
            yield path, {"params": dict(positions=[value], level=value)}
