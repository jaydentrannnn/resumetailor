"""Which program makes the PDFs on this computer, and changing it.

Word where it is installed, else LibreOffice, which the app can add itself
(`components.libreoffice`). A change moves every measurement to the other engine, so it
happens only while nothing is being tailored, and page fit is measured again.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import time

from fastapi import HTTPException

from resume_tailor import config
from resume_tailor.components import libreoffice, manager
from resume_tailor.infra import atomic

from . import template_calibration

#: Between two tries to switch while somebody's resume is being made.
_RETRY_SECONDS = 2.0


def libreoffice_part() -> manager.Part | None:
    """LibreOffice as this computer would download it; None on Linux and on a server."""
    return None if config.is_server() else libreoffice.part(_added)


def has_libreoffice() -> bool:
    return bool(os.environ.get("RESUME_TAILOR_OFFICE_SOCKET")) or bool(
        shutil.which(config.SOFFICE_BINARY)
    )


def ready() -> bool:
    """Whether the engine in use is there. Says nothing about whether it works."""
    return config.word_installed() if config.PDF_BACKEND == "word" else has_libreoffice()


def choose(engine: str) -> None:
    """Use Word or LibreOffice from now on, where both are installed."""
    if not (config.word_installed() if engine == "word" else has_libreoffice()):
        raise HTTPException(409, "It is not on this computer.")
    with template_calibration.changing(tune=False) as change:
        _save_choice(engine)
        _switch(change)


def remove_libreoffice(part: manager.Part) -> None:
    """Delete the app's own copy and go back to what else is there."""
    with template_calibration.changing(tune=False) as change:
        manager.remove(part)
        _save_choice("")
        _switch(change)


def _added() -> None:
    """Runs in the thread that added LibreOffice: start using it once nothing is running.

    With Word on the computer, somebody adds it only because Word did not work for them."""
    while True:
        try:
            with template_calibration.changing(tune=False) as change:
                _save_choice("soffice")
                _switch(change)
                return
        except HTTPException:
            time.sleep(_RETRY_SECONDS)


def measure_if_needed() -> None:
    """Measure page fit for a template that came from a home server, where this is possible
    now. It can also be started on the Template page."""
    with contextlib.suppress(HTTPException), template_calibration.changing(tune=True) as change:
        _switch(change)


def _save_choice(engine: str) -> None:
    config.COMPONENTS_ROOT.mkdir(parents=True, exist_ok=True)
    atomic.write_text(config.COMPONENTS_ROOT / config.PDF_ENGINE_CHOICE, engine)


def _switch(change: template_calibration.Change) -> None:
    from .routes import system

    config.refresh_pdf_engine()
    system.forget_pdf_check()
    # Also without a change of engine: a template installed before there was one.
    measured = config.CALIBRATION_SOURCE != "fallback"
    if ready() and not measured and config.DEFAULT_TEMPLATE_PATH.exists():
        change.start()
