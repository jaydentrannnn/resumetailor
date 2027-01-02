"""Which of a connected laptop's requests the home server answers, and how.

A rule gets a `Call` and returns the answer, or None to let this app answer. Routes that no
rule names stay on this computer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from email.message import Message
from pathlib import Path
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from resume_tailor import config
from resume_tailor.apply.answers import profile as applicant
from resume_tailor.apply.funnel import store
from resume_tailor.content import onboarding
from resume_tailor.link import client_side, laptop_copy
from resume_tailor.link.remote import Problem, application_path
from resume_tailor.web import state as web_state
from resume_tailor.web import template_ops
from resume_tailor.web.forward import Call, passed_on
from resume_tailor.web.routes import desktop, run_lookup

Rule = Callable[[Call], Awaitable[Response | None]]

#: Settings about this app's window, not about the person's work.
_WINDOW = ("show_shortcut_hints", "start_page", "rail_layout", "ui_mode")
_ABOUT_THIS_APP = (
    "active_workspace_id", "active_workspace_label", "migrated_from_legacy", "desktop",
    "server", "home_server",
)
_DOWNLOADS = {
    "resume-pdf": "download.pdf", "resume-docx": "download.docx",
    "cover-pdf": "cover-letter.pdf", "cover-docx": "cover-letter.docx",
}


# ---- The common cases ------------------------------------------------------------------


async def _content(call: Call) -> Response | None:
    """Content both sides hold: the server's, or to read the copy here while it is away."""
    try:
        answer = await call.there()
    except Problem as problem:
        if not call.reads:
            raise
        await run_in_threadpool(client_side.noticed, problem)
        return None
    if not call.reads and answer.is_success:
        client_side.soon()
    return passed_on(answer)


async def _server_only(call: Call) -> Response:
    """What only the server knows: its keys, its AI use, its queue."""
    return passed_on(await call.there())


async def _with_ours(call: Call, change: Callable[[Any], Awaitable[Any]]) -> Response | None:
    """`_content`, with what this computer knows itself put into the server's answer."""
    try:
        status, said = await call.there_json()
    except Problem as problem:
        if not call.reads:
            raise
        await run_in_threadpool(client_side.noticed, problem)
        return None
    if status >= 400 or not isinstance(said, dict):
        return JSONResponse(said, status_code=status)
    if not call.reads:
        client_side.soon()
    return JSONResponse(await change(said), status_code=status)


# ---- Settings and details ----------------------------------------------------------------


async def _config(call: Call) -> Response | None:
    async def ours(said: dict) -> dict:
        _status, here = await call.here_json("config")
        return said | {name: here[name] for name in _ABOUT_THIS_APP}

    return await _with_ours(call, ours)


def _sent(call: Call, part: str) -> dict:
    """The JSON the page sent, when it holds ``part``; empty for the server to refuse."""
    try:
        body = json.loads(call.body)
    except ValueError:
        return {}
    return body if isinstance(body, dict) and isinstance(body.get(part), dict) else {}


async def _settings(call: Call) -> Response | None:
    _status, here = await call.here_json("settings")
    mine = here["settings"]

    def put(into: dict, values: dict) -> dict:
        into |= {name: values[name] for name in _WINDOW if name in values}
        apply = values.get("apply") or {}
        kept = {name: apply[name] for name in laptop_copy.HERE if name in apply}
        return into | {"apply": (into.get("apply") or {}) | kept}

    if call.method == "PUT" and (body := _sent(call, "settings")):
        wanted = body["settings"]
        await call.here_json(  # only what is about this computer
            "settings", method="PUT", body={"settings": put(dict(mine), wanted)}
        )
        status, theirs = await call.there_json("settings", method="GET", body=b"")
        if status >= 400:
            raise Problem()
        call.body = json.dumps(body | {"settings": put(dict(wanted), theirs["settings"])}).encode()
        mine = wanted

    async def ours(said: dict) -> dict:
        return said | {
            "workspace_id": here["workspace_id"], "settings": put(dict(said["settings"]), mine),
        }

    return await _with_ours(call, ours)


def _save_password(password: str) -> None:
    with template_ops.LOCK:
        saved, _seeded = applicant.load_profile()
        applicant.save_profile(saved.model_copy(update={"workday_password": password}))


async def _details(call: Call) -> Response | None:
    """The application details. The Workday password stays in this computer's store."""
    password = ""
    if call.method == "PUT" and (body := _sent(call, "profile")):
        password = str(body["profile"].pop("workday_password", "") or "")
        call.body = json.dumps(body).encode()

    async def ours(said: dict) -> dict:
        if password:
            await run_in_threadpool(_save_password, password)
        _status, here = await call.here_json("applicant-profile")
        return said | {name: here[name] for name in ("workspace_id", "workday_password_set")}

    return await _with_ours(call, ours)


async def _onboarding(call: Call) -> Response | None:
    """Setup done on the server is also done here, for when this computer disconnects."""
    async def ours(said: dict) -> dict:
        def keep() -> None:
            state = onboarding.OnboardingState.model_validate(said)
            values = state.model_dump(exclude={"updated_at"})
            if onboarding.load().model_dump(exclude={"updated_at"}) != values:
                onboarding.save(**values)

        await run_in_threadpool(keep)
        return said

    return await _with_ours(call, ours)


async def _account(call: Call) -> Response | None:
    """Which AI the person has on the server. Signing in and out is not for this app."""
    async def ours(said: dict) -> dict:
        about_browsers = {"server": False, "admin_page": False, "notice_needed": False}
        return said | about_browsers | {"linked": True}

    return await _with_ours(call, ours)


# ---- Runs ----------------------------------------------------------------------------------


def _is_here(job_id: str) -> bool:
    return run_lookup._resolve_run(job_id) is not None


async def _run(call: Call) -> Response | None:
    """One run: the server's, or one that is only on this computer."""
    parts = call.path.split("/")
    known = len(parts) > 1 and await run_in_threadpool(_is_here, parts[1])
    try:
        answer = await call.there()
    except Problem:
        if call.reads and known:
            return None
        raise
    if answer.status_code == 404 and known:
        await answer.aclose()
        return None
    if not call.reads and answer.is_success:
        client_side.soon()
    return passed_on(answer)


async def _runs(call: Call) -> Response | None:
    async def ours(said: dict) -> dict:
        _status, here = await call.here_json("jobs")
        theirs = {run["job_id"] for run in said["runs"]}
        both = said["runs"] + [run for run in here["runs"] if run["job_id"] not in theirs]
        return said | {"runs": sorted(both, key=lambda run: run["created_at"], reverse=True)}

    return await _with_ours(call, ours)


async def _delete_runs(call: Call) -> Response | None:
    async def ours(said: dict) -> dict:
        _status, here = await call.here_json(
            "jobs/history/delete", method="POST", body=json.loads(call.body)
        )
        gone = {*said["deleted"], *here["deleted"]}
        hidden = {*said["hidden"], *here["hidden"]} - gone
        # Each side knows only its own runs, so one of them always has an error to say.
        errors = {
            job_id: why for job_id, why in (here["errors"] | said["errors"]).items()
            if job_id not in gone | hidden
        }
        return {"deleted": sorted(gone), "hidden": sorted(hidden), "errors": errors}

    return await _with_ours(call, ours)


async def _packet(call: Call) -> Response | None:
    """What a fill uses is on this computer once the run is."""
    if await run_in_threadpool(_is_here, call.path.split("/")[1]):
        return None
    return passed_on(await call.there())


async def _open_file(call: Call) -> Response | None:
    """Open or show a run's file; one that is only on the server is downloaded first."""
    _jobs, job_id, _files, kind, action = call.path.split("/")
    if (not web_state.desktop or kind not in _DOWNLOADS or action not in ("open", "reveal")
            or await run_in_threadpool(_is_here, job_id)):
        return None
    answer = await call.there(f"jobs/{job_id}/{_DOWNLOADS[kind]}", method="GET", body=b"")
    try:
        content = await answer.aread()
    finally:
        await answer.aclose()
    if not answer.is_success:
        return Response(content, answer.status_code, media_type="application/json")
    header = Message()
    header["content-disposition"] = answer.headers.get("content-disposition", "")
    # The server names the file, but never its type: Windows would run a .bat it opens.
    plain = Path(_DOWNLOADS[kind])
    name = Path(desktop._safe_name(header.get_filename() or plain.name)).stem + plain.suffix
    path = config.OUTPUT_DIR / "from-home-server" / desktop._safe_name(job_id) / name

    def show() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with suppress(PermissionError):  # still open in Word: show that one
            path.write_bytes(content)
        desktop.show(path, action)

    await run_in_threadpool(show)
    return Response(status_code=204)


async def _send_to_apply(call: Call) -> Response | None:
    """The server tracks the posting; the next sync brings it here, so it is made now."""
    status, said = await call.there_json()
    if status == 404 and await run_in_threadpool(_is_here, call.path.split("/")[1]):
        return None
    if status >= 400:
        return JSONResponse(said, status_code=status)

    def bring() -> dict | None:
        from resume_tailor.web.routes.applications import _application_out

        client_side.sync_once()
        server_id = said["application"]["source_job_id"]
        for row in store.rows_view().values():
            if row.link and row.link.server_id == server_id:
                return _application_out(row).model_dump(mode="json")
        return None

    row = await run_in_threadpool(bring)
    if row is None:
        why = " ".join(said.get("reasons") or ["It appears here soon."])
        raise Problem("error", f"It’s in Apply on your home server. {why}")
    return JSONResponse(said | {"application": row})


async def _company_research(call: Call) -> Response | None:
    """The server has the search key, and knows the posting by its own ID."""
    from urllib.parse import unquote

    _applications, mine, rest = call.path.split("/", 2)
    row = await run_in_threadpool(store.get, unquote(mine))
    if row is None or not row.link or not row.link.server_id:
        return None
    try:
        answer = await call.there(f"{application_path(row.link.server_id)}/{rest}")
    except Problem:
        return None
    if answer.status_code == 404:
        await answer.aclose()
        return None
    return passed_on(answer)


async def _disconnect_first(_call: Call) -> Response:
    return JSONResponse(
        {"detail": "Disconnect from your home server first. Its copy would replace this."},
        status_code=409,
    )


# ---- The list --------------------------------------------------------------------------------

_RULES: tuple[tuple[str, str, Rule], ...] = (
    ("GET", "config", _config),
    ("PUT", "settings/target-field", _config),
    ("GET|PUT", "settings", _settings),
    (".*", "applicant-profile(/.*)?", _details),
    ("GET|PUT", "onboarding", _onboarding),
    ("GET", "account", _account),
    ("GET", "jobs", _runs),
    ("POST", "jobs/history/delete", _delete_runs),
    ("POST", "jobs/[^/]+/send-to-apply", _send_to_apply),
    ("POST", "jobs/[^/]+/files/[^/]+/[^/]+", _open_file),
    (".*", "jobs/[^/]+/(packet.*|answer)", _packet),
    (".*", "jobs(/.*)?", _run),
    (".*", "applications/[^/]+/company-research(/.*)?", _company_research),
    ("GET", "applications/daily-status", _content),
    ("POST", "applications/daily-run", _server_only),
    ("POST", "data/(import|reset)", _disconnect_first),
    (".*", "(master-resume|template|libraries|evidence|answer-memory|cover-letter|apply)(/.*)?",
     _content),
    (".*", "resume-outline|setup-status|verify-claim|jd/.*", _content),
    (".*", "secrets(/.*)?|usage|model-queue|models/.*|mail/account(/.*)?", _server_only),
)
_FOUND = tuple((re.compile(method), re.compile(path), rule) for method, path, rule in _RULES)


def find(method: str, path: str) -> Rule | None:
    """The rule for one request; the first that matches wins."""
    for methods, paths, rule in _FOUND:
        if methods.fullmatch(method) and paths.fullmatch(path):
            return rule
    return None
