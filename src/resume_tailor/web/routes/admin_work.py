"""`/api/admin/people/{id}/work`: somebody's resumes and applications, read only.

Members agree to this when they join (`web/routes/account.py`), and every opening is in
the admin log. Nothing here returns email text, a key, notes or saved answers.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from resume_tailor import accounts, config, workspace
from resume_tailor.accounts import admin_log
from resume_tailor.apply.funnel import store, store_models, store_stats
from resume_tailor.pipeline import runs
from resume_tailor.web.admin_schemas import Work, WorkApplication, WorkProfile, WorkResume
from resume_tailor.web.admin_views import read_run
from resume_tailor.web.routes.admin import admin, find

router = APIRouter(
    prefix="/api/admin/people/{person_id}/work", dependencies=[Depends(admin)]
)

File = Literal["resume.pdf", "cover.pdf"]
_ON_DISK: dict[File, str] = {"resume.pdf": "tailored.pdf", "cover.pdf": "cover.pdf"}


def _resumes(profile: str) -> list[WorkResume]:
    root = config.OUTPUT_DIR / "jobs"
    found = []
    for folder in root.iterdir() if root.is_dir() else ():
        run = read_run(folder)
        if not run:
            continue
        about = run.get("metadata") or {}
        found.append(WorkResume(
            profile=profile, run=folder.name, company=str(about.get("company") or ""),
            role=str(about.get("role") or run.get("title") or ""),
            status=str(run.get("status") or ""), created_at=str(run.get("created_at") or ""),
            files=[name for name, real in _ON_DISK.items() if (folder / real).is_file()],
        ))
    return sorted(found, key=lambda resume: resume.created_at, reverse=True)


def _web_address(url: str) -> str:
    """``url`` if a browser opens it as a web page. It comes from the person's own data,
    and the admin will click it."""
    return url if url.lower().startswith(("https://", "http://")) else ""


def _application(profile: str, app: store_models.Application) -> WorkApplication:
    return WorkApplication(
        profile=profile, id=app.canonical_key or app.source_job_id, company=app.company,
        role=app.role, location=app.location, status=app.status,
        posting_url=_web_address(app.final_url or app.posting_url),
        found_at=app.discovered_at or None, sent_at=store_stats.sent_at(app),
    )


@router.get("")
def work(request: Request, person_id: str) -> Work:
    me, person = admin(request), find(person_id)
    admin_log.add(me, "opened their work", person)
    with accounts.acting_as(person.id):
        profiles = []
        for entry in workspace.list_workspaces():
            with config.use_context(config.context_for_workspace(entry.id)):
                applications = [_application(entry.id, app) for app in store.load_all().values()]
                profiles.append(WorkProfile(
                    id=entry.id, label=entry.label, resumes=_resumes(entry.id),
                    applications=sorted(
                        applications, key=lambda app: app.found_at or "", reverse=True
                    ),
                ))
    return Work(person=person.name, profiles=profiles)


@router.get("/resumes/{profile}/{run}/{file}")
def open_file(
    request: Request, person_id: str, profile: str, run: str, file: File
) -> Response:
    me, person = admin(request), find(person_id)
    with accounts.acting_as(person.id):
        try:
            workspace.resolve(profile)
            folder = runs.run_dir(run, config.workspace_paths(profile)["OUTPUT_DIR"])
        except (workspace.WorkspaceError, runs.UnknownRun) as exc:
            raise HTTPException(404, "There is no such resume.") from exc
        path = folder / _ON_DISK[file]
        about = read_run(folder).get("metadata") or {}
        if not path.is_file():
            raise HTTPException(404, "There is no such file.")
        content = path.read_bytes()
    admin_log.add(me, "opened a file", person, f"{file}, {about.get('company') or run}")
    return Response(content, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="{file}"', "Cache-Control": "no-store",
    })
