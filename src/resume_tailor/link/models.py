"""What the laptop app and the home server send each other (see the package docstring).

Both sides of every route share these models, so a change here is a change to the wire:
raise `LINK_VERSION` when an older app would misread it.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from resume_tailor.apply.funnel.store_models import ApplicationStatus

LINK_VERSION = 1

#: `Application` fields that describe the posting, sent both ways. Everything else belongs
#: to one side (the fill, the sent copies, the notes) or names a file on its disk.
ROW_FIELDS = (
    "source", "source_job_id", "company", "role", "location", "posting_url", "final_url",
    "ats", "sponsorship_ok", "citizenship_required", "discovered_at", "screen",
    "canonical_key", "group_key", "source_refs", "age_days", "posted_at", "salary",
    "eligibility_flags", "apply_kind", "posting_guard", "resume_ack_revision",
    "resume_ack_at",
)

#: Names inside ``bundle.zip``. The run folder's files are under ``run/``.
BUNDLE_MANIFEST = "manifest.json"
BUNDLE_JD = "jd.txt"
BUNDLE_RUN = "run/"
#: Never sent: it holds the sender's applicant profile and paths. The laptop builds its own.
BUNDLE_SKIP = frozenset({"packet.json"})

MAX_BUNDLE_BYTES = 64 * 1024**2
MAX_BUNDLE_FILES = 200
#: Most rows in one request or answer.
MAX_ROWS = 200


class LinkStatus(BaseModel):
    """``GET /api/link/status``."""

    link_version: int = LINK_VERSION
    app_version: str = ""
    workspace_id: str = ""
    workspace_label: str = ""
    #: Ready applications the laptop has not taken yet.
    waiting: int = 0


class ReadyApplication(BaseModel):
    """One ready application the laptop does not have (or has with an older resume)."""

    #: The server's `source_job_id`: the ``{id}`` of every other route.
    server_id: str
    run_id: str
    canonical_key: str = ""
    company: str = ""
    role: str = ""


class ReadyResponse(BaseModel):
    """``GET /api/link/ready``, newest first."""

    applications: list[ReadyApplication] = Field(default_factory=list)
    #: More are waiting than fit in one answer; ask again after taking these.
    more: bool = False


class BundleManifest(BaseModel):
    """``manifest.json`` of ``GET /api/link/applications/{id}/bundle.zip``."""

    link_version: int = LINK_VERSION
    server_id: str
    run_id: str
    #: The row's `ROW_FIELDS`.
    row: dict[str, Any]
    #: Every other file in the zip -> SHA-256.
    files: dict[str, str] = Field(default_factory=dict)


class TakenRequest(BaseModel):
    """``POST /api/link/applications/{id}/taken``: the laptop has this run on its disk."""

    run_id: str = Field(min_length=1, max_length=200)


class PostingUp(BaseModel):
    """A posting captured on the laptop, for the server to track (and prepare)."""

    #: The laptop's `source_job_id`, echoed back.
    laptop_id: str = Field(min_length=1, max_length=300)
    row: dict[str, Any]
    jd_text: str = Field(default="", max_length=200_000)
    prepare: bool = False
    #: Tailor again even when a similar run could be reused.
    force: bool = False


class PostingsRequest(BaseModel):
    """``POST /api/link/postings``."""

    postings: list[PostingUp] = Field(max_length=MAX_ROWS)


class PostingResult(BaseModel):
    laptop_id: str
    #: "" when the server refused the posting (`error` says why).
    server_id: str = ""
    status: ApplicationStatus | None = None
    error: str = ""


class PostingsResponse(BaseModel):
    results: list[PostingResult] = Field(default_factory=list)


class StatusUp(BaseModel):
    """One entry of a laptop row's status timeline."""

    #: The same change always has the same id, so sending it twice does nothing.
    change_id: str = Field(min_length=1, max_length=120)
    status: ApplicationStatus
    at: str = Field(max_length=40)
    note: str = Field(default="", max_length=2000)


class ResultUp(BaseModel):
    """What happened to one application on the laptop, oldest change first."""

    server_id: str = Field(min_length=1, max_length=300)
    run_id: str = Field(default="", max_length=200)
    changes: list[StatusUp] = Field(default_factory=list, max_length=500)


class ResultsRequest(BaseModel):
    """``POST /api/link/results``."""

    results: list[ResultUp] = Field(max_length=MAX_ROWS)


class ServerRow(BaseModel):
    """Where one application stands on the server."""

    server_id: str
    #: False when the server has no such row (any more).
    known: bool = True
    status: ApplicationStatus | None = None
    run_id: str = ""
    error: str = ""
    note: str = ""


class RowsResponse(BaseModel):
    """Answer to ``POST /api/link/results`` and ``POST /api/link/check``."""

    rows: list[ServerRow] = Field(default_factory=list)


class CheckRequest(BaseModel):
    """``POST /api/link/check``: how the server sees the laptop's open rows."""

    server_ids: list[str] = Field(max_length=MAX_ROWS)


#: What `settings.connect` and a sync can fail with, for the settings page to explain.
Problem = Literal[
    "", "unreachable", "refused", "not_a_server", "version", "profile", "error",
]


def change_id(index: int, status: str, at: str) -> str:
    """The id of the ``index``-th entry of a row's status timeline."""
    return f"{index}:{at}:{status}"
