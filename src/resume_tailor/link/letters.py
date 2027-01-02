"""A cover letter a form asks for while this connected laptop fills it.

The server writes it, so the laptop needs neither an AI key nor a PDF program.
"""

from __future__ import annotations

import logging

import httpx

from resume_tailor.infra import atomic, run_lock
from resume_tailor.pipeline import runs

from . import settings
from .remote import Remote

_log = logging.getLogger(__name__)
#: The server's name for each file, and the run folder's. The text comes with the answer.
_FILES = {"cover-letter.docx": "cover.docx", "cover-letter.pdf": "cover.pdf",
          "cover-letter.md": "cover.md"}


def write(job_id: str) -> bool:
    """Put a new letter for this run beside its resume. False when this computer has to
    write it itself: not connected, the server is away, or it does not have the run."""
    connection = settings.active()
    if connection is None:
        return False
    folder = runs.run_dir(job_id)
    try:
        with Remote(connection).client as client:
            made = client.post(f"../jobs/{job_id}/cover-letter", json={}, timeout=330)
            made.raise_for_status()
            if not isinstance(made.json(), dict):
                raise ValueError("not a letter")
            files = {
                here: client.get(f"../jobs/{job_id}/{there}").raise_for_status().content
                for there, here in _FILES.items()
            }
    except (httpx.HTTPError, ValueError) as exc:
        _log.info("the home server wrote no letter for %s: %s", job_id, type(exc).__name__)
        return False
    with run_lock.of(folder):  # a fill pins the documents and their text together
        for name, content in files.items():
            (folder / name).write_bytes(content)
        atomic.write_text(folder / "cover.json", made.text)
    return True
