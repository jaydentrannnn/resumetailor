"""What a laptop app linked to this home server calls (`resume_tailor.link`).

Only on a server (``RESUME_TAILOR_ROLE=server``): everywhere else these answer 404. The
token check is the one every route has (`web.app`).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from resume_tailor import config
from resume_tailor.apply.funnel import store
from resume_tailor.link import models, server_results, server_side
from resume_tailor.pipeline import runs

from .diagnostics import _version


def _server_only() -> None:
    if not config.is_server():
        raise HTTPException(status_code=404, detail="This app is not a home server.")


router = APIRouter(prefix="/api/link", dependencies=[Depends(_server_only)])


@router.get("/status", response_model=models.LinkStatus)
def link_status() -> models.LinkStatus:
    return server_side.status(_version())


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
        return server_side.take(server_id, body.run_id)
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
