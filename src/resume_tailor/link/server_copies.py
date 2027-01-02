"""The home server's half of `laptop_copy`: it holds the main copy of a profile's content.

Used by `web/routes/link.py` only, for the signed-in person's open profile.
"""

from __future__ import annotations

from fastapi import HTTPException

from resume_tailor.apply.answers import answer_memory
from resume_tailor.apply.answers import profile as applicant
from resume_tailor.web import template_ops
from resume_tailor.web.jobs import get_queue

from . import copies, models

_PROFILE_ONLY_HERE = frozenset({"workday_password", "transcript_path", "portfolio_path"})


def manifest() -> models.CopyManifest:
    with template_ops.LOCK:  # not while a template is half installed
        return models.CopyManifest(files=copies.hashes(copies.read_all()))


def files(names: list[str]) -> bytes:
    with template_ops.LOCK:
        content = copies.read_all()
    return copies.pack({name: content[name] for name in names if name in content})


def take(packed: bytes) -> models.CopyTaken:
    """Make the laptop's content the main copy. What was here becomes another profile."""
    content = copies.unpack(packed)
    with template_ops.LOCK:
        if get_queue().busy():
            raise HTTPException(409, "Wait for the resume being made on your home server.")
        before = copies.read_all()
        kept = bool(copies.about(before).digest)
        backup = copies.back_up() if kept else ""
        copies.write(content, before.keys() - content.keys())
        copies.write_answers(
            copies.rows_of(content), everything=True,
        )
    return models.CopyTaken(backup=backup)


def learned(body: models.Learned) -> models.Received:
    """Save what a fill found out: newer answers, and details that are blank here."""
    rows = []
    for row in body.answers:
        copies.check_answer(row)
        if row["kind"] != "answer" or answer_memory.storable(
            row["label"], canonical_key=row["canonical_key"]
        ):
            rows.append(row)
    with template_ops.LOCK:
        copies.write_answers(rows)
        current, _missing = applicant.load_profile()
        mine = current.model_dump()
        new = {
            name: value for name, value in body.profile.items()
            if name in mine and name not in _PROFILE_ONLY_HERE and copies.blank(mine[name])
        }
        if new:
            applicant.save_profile(applicant.ApplicantProfile.model_validate({**mine, **new}))
    return models.Received(saved=len(rows) + len(new))
