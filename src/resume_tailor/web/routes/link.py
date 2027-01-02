"""What a laptop app linked to this home server calls (`resume_tailor.link`).

Only on a server (``RESUME_TAILOR_ROLE=server``): everywhere else these answer 404. The
token check is the one every route has (`web.app`).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from resume_tailor import config
from resume_tailor.apply.funnel import store
from resume_tailor.infra import home_server_llm, llm
from resume_tailor.link import copies, models, server_copies, server_results, server_side
from resume_tailor.pipeline import runs
from resume_tailor.web import job_routing

from .diagnostics import _version


def _server_only() -> None:
    if not config.is_server():
        raise HTTPException(status_code=404, detail="This app is not a home server.")


router = APIRouter(prefix="/api/link", dependencies=[Depends(_server_only)])


@router.get("/status", response_model=models.LinkStatus)
def link_status(content: bool = False) -> models.LinkStatus:
    return server_side.status(_version(), content=content)


@router.get("/ready", response_model=models.ReadyResponse)
def link_ready() -> models.ReadyResponse:
    return server_side.ready()


@router.get("/applications/{server_id:path}/bundle.zip")
def link_bundle(server_id: str) -> FileResponse:
    app = store.get(server_id)
    if app is None:
        raise HTTPException(status_code=404, detail="The server has no such application.")
    try:
        path = server_side.write_bundle(app)
    except (server_side.CannotSend, runs.UnknownRun) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return FileResponse(
        path, media_type="application/zip", filename="bundle.zip",
        background=BackgroundTask(path.unlink, missing_ok=True),
    )


@router.post("/applications/{server_id:path}/taken", response_model=models.ServerRow)
def link_taken(server_id: str, body: models.TakenRequest) -> models.ServerRow:
    try:
        return server_side.take(server_id, body.run_id, body.revision)
    except store.StaleApplication as exc:
        raise HTTPException(status_code=404, detail="The server has no such application.") from exc


@router.post("/postings", response_model=models.PostingsResponse)
def link_postings(body: models.PostingsRequest) -> models.PostingsResponse:
    return server_side.receive_postings(body.postings)


@router.post("/results", response_model=models.RowsResponse)
def link_results(body: models.ResultsRequest) -> models.RowsResponse:
    return server_results.receive(body.results)


@router.post("/check", response_model=models.RowsResponse)
def link_check(body: models.CheckRequest) -> models.RowsResponse:
    return server_side.check(body.server_ids)


@router.get("/copy", response_model=models.CopyManifest)
def link_copy() -> models.CopyManifest:
    return server_copies.manifest()


@router.post("/copy/files")
def link_copy_files(body: models.CopyRequest) -> Response:
    try:
        return Response(server_copies.files(body.names), media_type="application/zip")
    except copies.BadCopy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/copy", response_model=models.CopyTaken)
async def link_take_copy(request: Request) -> models.CopyTaken:
    """The laptop's content becomes the main copy, the first time it connects."""
    packed = await request.body()
    try:
        return await run_in_threadpool(server_copies.take, packed)
    except copies.BadCopy as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/learned", response_model=models.Received)
def link_learned(body: models.Learned) -> models.Received:
    try:
        return server_copies.learned(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="An answer could not be read.") from exc


@router.post("/ai/{role}/chat/completions")
def link_ai(role: models.Role, body: models.AiRequest) -> dict[str, Any]:
    """One AI request of the laptop, sent on as this person (`infra.home_server_llm`)."""
    purpose = "answer" if role == "heavy" else "extract"
    try:
        with job_routing.pinned_role(role):
            text, stopped = home_server_llm.relay(purpose, body)
    except home_server_llm.FormatRefused as exc:
        raise HTTPException(home_server_llm.BAD_FORMAT, str(exc)) from exc
    except (llm.LLMError, ValueError) as exc:
        raise HTTPException(home_server_llm.AI_FAILED, str(exc)) from exc
    return {"choices": [{"message": {"content": text}, "finish_reason": stopped}]}
