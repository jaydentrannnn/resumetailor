"""What the admin page shows about a person: states and counts, never their content.

Their resumes and applications are a separate, logged page (`routes/admin_work.py`).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from resume_tailor import accounts, config, workspace
from resume_tailor.accounts import permissions, spending, storage, store
from resume_tailor.apply.funnel import mail_sync, scheduler
from resume_tailor.infra import secret_store
from resume_tailor.web import jobs
from resume_tailor.web.admin_schemas import AdminPerson, KeyState, LastRun

#: Keys the page always lists; the others only when set.
_AI_KEYS = {
    "GEMINI_API_KEY": "Gemini", "OPENAI_API_KEY": "OpenAI", "ANTHROPIC_API_KEY": "Claude",
    "OLLAMA_API_KEY": "Ollama Cloud",
}
_OTHER_KEYS = {
    "ADZUNA_APP_ID": "Adzuna ID", "ADZUNA_APP_KEY": "Adzuna key",
    "BRAVE_SEARCH_API_KEY": "Brave Search", "GITHUB_TOKEN": "GitHub",
    "GOOGLE_API_KEY": "Google", "LLM_API_KEY": "Other AI",
    "TAVILY_API_KEY": "Tavily", "USAJOBS_API_KEY": "USAJOBS key",
    "USAJOBS_EMAIL": "USAJOBS email",
}


def _has(secret: str) -> bool:
    try:
        return bool(secret_store.get(secret))
    except secret_store.SecretStoreError:
        return False


def _keys() -> list[KeyState]:
    found = [KeyState(name=name, label=label, set=_has(f"api_key:{name}"))
             for name, label in (_AI_KEYS | _OTHER_KEYS).items()]
    return [key for key in found if key.set or key.name in _AI_KEYS]


def read_run(folder: Path) -> dict:
    """A run's own record, or {} when it has none that can be read."""
    try:
        raw = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _last_error() -> LastRun:
    """The newest run of the active profile, if it failed."""
    try:
        folders = [path for path in (config.OUTPUT_DIR / "jobs").iterdir() if path.is_dir()]
    except OSError:
        return LastRun()
    newest = max(folders, key=lambda path: path.stat().st_mtime, default=None)
    run = read_run(newest) if newest else {}
    if run.get("status") != "failed":
        return LastRun()
    return LastRun(at=run.get("finished_at") or run.get("created_at"),
                   error=_short(run.get("error") or "The resume could not be made."))


def _short(text: object) -> str:
    """One line of an error. Long ones may quote a posting or a resume."""
    return (str(text or "").strip().splitlines() or [""])[0][:200]


def _at(stamp: str | None) -> str | None:
    """A saved time with its offset: the scheduler writes the server's local time, which
    the admin's browser would take for its own."""
    return datetime.fromisoformat(stamp).astimezone().isoformat() if stamp else None


def _mailbox_set() -> bool:
    for entry in workspace.list_workspaces():
        with config.use_context(config.context_for_workspace(entry.id)):
            if mail_sync.load().imap is not None or _has(
                secret_store.profile_name(mail_sync.PASSWORD_SECRET, entry.id)
            ):
                return True
    return False


def admin_person(person: store.Person, me: str) -> AdminPerson:
    devices = store.devices(person.id)
    used = spending.usage(person.id)
    work = [job for job in jobs.get_queue().everyones() if job.person == person.id]
    with accounts.acting_as(person.id):
        nightly, mail = scheduler.load_state(), mail_sync.load()
        return AdminPerson(
            id=person.id, name=person.name, email=person.email, role=person.role,
            status=person.status, created_at=person.created_at,
            last_seen_at=store.last_seen(person.id), browsers=devices["browser"],
            laptop=devices["laptop"] > 0, notice_accepted_at=person.notice_at,
            permissions=permissions.of(person.id),
            used_usd=used.usd, used_requests=used.requests,
            keys=_keys(), mailbox=_mailbox_set(), storage_used_mb=storage.used_mb(person.id),
            jobs_running=sum(job.status == "running" for job in work),
            jobs_waiting=sum(job.status == "queued" for job in work),
            last_nightly=LastRun(
                at=_at(nightly.get("last_finished_at") or nightly.get("last_started_at")),
                error=_short(nightly.get("last_error")),
            ),
            last_mail_check=LastRun(
                at=_at(mail.last_attempt or mail.last_checked), error=_short(mail.last_error)
            ),
            last_error=_last_error(), me=person.id == me,
        )
