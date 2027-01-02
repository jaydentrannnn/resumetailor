"""`/api/components`: the large parts this computer can add, and the PDF engine in use.

Not on a home server (`security._NOT_ON_SERVER`): its image holds everything it needs.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from resume_tailor import config
from resume_tailor.components import manager, vertex
from resume_tailor.components.download import ComponentError
from resume_tailor.web import pdf_engine

router = APIRouter(prefix="/api/components")


class PartInfo(BaseModel):
    id: str
    installed: bool
    state: manager.State
    done_bytes: int = 0
    total_bytes: int = 0
    error: str = ""
    download_bytes: int


class PdfEngineInfo(BaseModel):
    """What makes the PDFs here."""

    engine: str
    ready: bool
    word: bool
    libreoffice: bool


class ComponentsInfo(BaseModel):
    pdf: PdfEngineInfo
    parts: list[PartInfo]


class EngineChoice(BaseModel):
    engine: Literal["word", "soffice"]


def _parts() -> dict[str, manager.Part]:
    found = (pdf_engine.libreoffice_part(), vertex.part())
    return {part.id: part for part in found if part is not None}


def _part(part_id: str) -> manager.Part:
    try:
        return _parts()[part_id]
    except KeyError:
        raise HTTPException(404, "This computer cannot add that.") from None


def _info(part: manager.Part) -> PartInfo:
    progress = manager.progress(part)
    return PartInfo(
        id=part.id, installed=manager.installed(part), state=progress.state,
        done_bytes=progress.done_bytes, total_bytes=progress.total_bytes, error=progress.error,
        download_bytes=part.sources[0].size,
    )


@router.get("")
def components() -> ComponentsInfo:
    return ComponentsInfo(
        pdf=PdfEngineInfo(
            engine=config.PDF_BACKEND, ready=pdf_engine.ready(),
            word=config.word_installed(), libreoffice=pdf_engine.has_libreoffice(),
        ),
        parts=[_info(part) for part in _parts().values()],
    )


@router.post("/{part_id}")
def add(part_id: str) -> PartInfo:
    """Start downloading a part. Poll `GET /api/components` for progress."""
    part = _part(part_id)
    manager.start(part)
    return _info(part)


@router.post("/{part_id}/cancel")
def cancel(part_id: str) -> PartInfo:
    part = _part(part_id)
    manager.cancel(part)
    return _info(part)


@router.delete("/{part_id}")
def remove(part_id: str) -> ComponentsInfo:
    part = _part(part_id)
    try:
        if part.id == "libreoffice":
            pdf_engine.remove_libreoffice(part)
        else:
            manager.remove(part)
    except ComponentError as exc:
        raise HTTPException(409, str(exc)) from exc
    return components()


@router.put("/pdf-engine")
def choose_engine(body: EngineChoice) -> ComponentsInfo:
    """Use Word or LibreOffice where both are installed."""
    pdf_engine.choose(body.engine)
    return components()
