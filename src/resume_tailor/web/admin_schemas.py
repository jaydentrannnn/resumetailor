"""What the admin page and a signed-in person's own account card read and send.

Nothing here carries a key, a password, a sign-in or anyone's email text. The two one-time
secrets, `SignInLink` and `LaptopCode`, are answers to the admin's own request and are
shown once.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from resume_tailor.accounts.permissions import AiAccess, Permissions, ServerSettings
from resume_tailor.accounts.store import Role, Status

# ---- The person's own account: /api/account -------------------------------------------


class AiStatus(BaseModel):
    """How this person gets AI. The money and models are filled only for ``granted``."""

    access: AiAccess
    models: list[str] = []
    monthly_usd: float | None = None
    used_usd: float | None = None


class Account(BaseModel):
    """GET /api/account. On a desktop `server` is false and the rest stays empty."""

    server: bool
    #: The account of a connected laptop on its home server (`web/forward_rules.py`).
    linked: bool = False
    name: str = ""
    role: Role = "member"
    #: An admin who came in by the private (Tailscale) address: the admin page exists here.
    admin_page: bool = False
    #: The person must read and accept the notice before anything else opens.
    notice_needed: bool = False
    ai: AiStatus | None = None
    mail_allowed: bool = True
    job_search_allowed: bool = True
    nightly_allowed: bool = True
    nightly_limit: int | None = None
    storage_mb: int | None = None
    storage_used_mb: int | None = None


class SignedOut(BaseModel):
    """Where the browser goes to end its sign-in at Cloudflare. None: just reload."""

    sign_out_url: str | None = None


# ---- People: /api/admin/people --------------------------------------------------------


class KeyState(BaseModel):
    name: str
    label: str
    set: bool


class LastRun(BaseModel):
    """When something last happened and, when it went wrong, a short reason."""

    at: str | None = None
    error: str = ""


class AdminPerson(BaseModel):
    id: str
    name: str
    email: str | None
    role: Role
    status: Status
    created_at: str
    last_seen_at: str | None
    browsers: int
    laptop: bool
    notice_accepted_at: str | None
    permissions: Permissions
    used_usd: float
    used_requests: int
    keys: list[KeyState]
    mailbox: bool
    storage_used_mb: int
    jobs_running: int
    jobs_waiting: int
    last_nightly: LastRun
    last_mail_check: LastRun
    #: The newest failed resume, if it is newer than the last one that worked.
    last_error: LastRun
    #: The admin who is asking: cannot be paused, demoted or removed from here.
    me: bool


class NewPerson(BaseModel):
    name: str = Field(max_length=200)
    email: str | None = Field(None, max_length=254)
    role: Role = "member"


class PersonChange(BaseModel):
    """PATCH: only what is sent changes."""

    name: str | None = Field(None, max_length=200)
    email: str | None = Field(None, max_length=254)
    role: Role | None = None
    status: Status | None = None
    permissions: Permissions | None = None


class SignOut(BaseModel):
    #: None ends every sign-in, the laptop's too.
    kind: Literal["browser", "laptop"] | None = None


class SignInLink(BaseModel):
    url: str
    expires_at: str


class LaptopCode(BaseModel):
    code: str


class KeyValue(BaseModel):
    value: str = Field(min_length=1, max_length=4096)


class RemovePerson(BaseModel):
    """The person's name, typed again."""

    confirm: str = Field(max_length=200)


class Archive(BaseModel):
    id: str
    name: str
    removed_at: str
    delete_on: str
    size_mb: int


# ---- Someone's work, read only: /api/admin/people/{id}/work ---------------------------


class WorkResume(BaseModel):
    """One tailored resume. Its PDFs are at ``work/resumes/{profile}/{run}/{file}``."""

    profile: str
    run: str
    company: str
    role: str
    status: str
    created_at: str
    #: Which of ``resume.pdf`` and ``cover.pdf`` exist.
    files: list[str]


class WorkApplication(BaseModel):
    profile: str
    id: str
    company: str
    role: str
    location: str
    status: str
    posting_url: str
    found_at: str | None
    sent_at: str | None


class WorkProfile(BaseModel):
    id: str
    label: str
    resumes: list[WorkResume]
    applications: list[WorkApplication]


class Work(BaseModel):
    person: str
    profiles: list[WorkProfile]


# ---- The server: /api/admin/server, keys, models, log ---------------------------------


class SharedKey(BaseModel):
    """A key of the owner's that can be granted. Never its value."""

    provider: str
    label: str
    set: bool


class GrantModel(BaseModel):
    """A model that can be granted, with the list prices the limit counts with."""

    id: str
    provider: str
    input_usd: float
    output_usd: float


class RunningJob(BaseModel):
    person: str
    company: str
    role: str
    status: Literal["running", "queued"]
    nightly: bool
    since: str | None


HostAction = Literal["backup", "update", "rollback"]


class HostTask(BaseModel):
    """The last thing the admin asked of the computer under the app."""

    action: HostAction
    state: Literal["asked", "running", "done", "failed"]
    asked_at: str
    finished_at: str | None = None
    message: str = ""


class HostStatus(BaseModel):
    """What the service outside the container last reported. All empty before it runs."""

    reported_at: str | None = None
    last_backup_at: str | None = None
    backup_error: str = ""
    #: Accounts whose database was damaged in that backup; `accounts.host` names them in
    #: ``backup_error``.
    damaged_accounts: list[str] = Field(default=[], exclude=True)
    disk_free_gb: float | None = None
    disk_total_gb: float | None = None
    backup_free_gb: float | None = None
    can_roll_back: bool = False
    task: HostTask | None = None


class ServerHealth(BaseModel):
    version: str
    started_at: str
    memory_mb: int | None
    memory_limit_mb: int | None
    data_mb: int
    #: False when a PDF cannot be made right now.
    pdf_ok: bool
    used_usd: float
    settings: ServerSettings
    jobs: list[RunningJob]
    host: HostStatus


class AskHost(BaseModel):
    action: HostAction


class LogEntry(BaseModel):
    id: int
    at: str
    admin_name: str
    action: str
    person_id: str
    person_name: str
    detail: str
