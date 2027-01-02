"""`/api/admin`: the server itself, the owner's AI key, and who is using it right now."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from resume_tailor.accounts import (
    admin_log,
    ai_access,
    archive,
    host,
    permissions,
    spending,
    storage,
    store,
)
from resume_tailor.web import jobs
from resume_tailor.web.admin_schemas import (
    AskHost,
    GrantModel,
    KeyValue,
    RunningJob,
    ServerHealth,
    SharedKey,
)
from resume_tailor.web.routes.admin import admin, refusing
from resume_tailor.web.routes.diagnostics import _version
from resume_tailor.web.routes.system import _convert_test

router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

_STARTED = datetime.now(UTC).isoformat(timespec="seconds")
_MB = 1024 * 1024
_CGROUP = Path("/sys/fs/cgroup")

#: The page asks every few seconds; a real conversion is made this often.
_PDF_EVERY_S = 600.0
_pdf: tuple[float, bool] = (float("-inf"), False)


def _pdf_ok() -> bool:
    global _pdf
    if time.monotonic() - _pdf[0] > _PDF_EVERY_S:
        _pdf = (time.monotonic(), _convert_test()["ok"])
    return _pdf[1]


def _memory(name: str) -> int | None:
    """What the container uses or may use, in MB. None outside one, or without a limit."""
    try:
        return int((_CGROUP / name).read_text()) // _MB
    except (OSError, ValueError):
        return None


def _jobs(people: list[store.Person]) -> list[RunningJob]:
    names = {person.id: person.name for person in people}
    found = [
        RunningJob(
            person=names.get(job.person, ""), nightly=job.priority == "background",
            company=job.metadata.company if job.metadata else "",
            role=job.metadata.role if job.metadata else "",
            status=job.status, since=job.created_at,
        )
        for job in jobs.get_queue().everyones()
    ]
    return sorted(found, key=lambda job: (job.status != "running", job.since))


@router.get("/server")
def server() -> ServerHealth:
    people = store.people()
    used = sum(storage.used(person.id) for person in people)
    used += sum(kept.size for kept in archive.archives())
    return ServerHealth(
        version=_version(), started_at=_STARTED, memory_mb=_memory("memory.current"),
        memory_limit_mb=_memory("memory.max"), data_mb=round(used / _MB), pdf_ok=_pdf_ok(),
        used_usd=spending.month_total(), settings=permissions.server(), jobs=_jobs(people),
        host=host.status(),
    )


@router.put("/server/settings")
def save_settings(request: Request, body: permissions.ServerSettings) -> ServerHealth:
    permissions.save_server(body)
    admin_log.add(admin(request), "changed the server's limits",
                  detail=f"jobs_at_once: {body.jobs_at_once}")
    jobs.get_queue().look_again()
    return server()


@router.post("/server/tasks")
def ask_host(request: Request, body: AskHost) -> ServerHealth:
    """Leave a request for the service outside the container (`deploy/host.py`)."""
    try:
        host.ask(body.action)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    admin_log.add(admin(request), f"asked for {body.action}")
    return server()


# ---- The owner's key and what can be granted with it -----------------------------------


@router.get("/shared-keys")
def shared_keys() -> list[SharedKey]:
    with refusing():
        return [SharedKey(provider=ai_access.PROVIDER, label=ai_access.LABEL,
                          set=ai_access.has_owner_key())]


def _save_shared(request: Request, provider: str, value: str) -> list[SharedKey]:
    if provider != ai_access.PROVIDER:
        raise HTTPException(404, "There is no such key.")
    with refusing():
        ai_access.set_owner_key(value)
    admin_log.add(admin(request), "saved my key" if value else "removed my key", detail=provider)
    return shared_keys()


@router.put("/shared-keys/{provider}")
def set_shared_key(request: Request, provider: str, body: KeyValue) -> list[SharedKey]:
    return _save_shared(request, provider, body.value.strip())


@router.delete("/shared-keys/{provider}")
def delete_shared_key(request: Request, provider: str) -> list[SharedKey]:
    return _save_shared(request, provider, "")


@router.get("/models")
def models() -> list[GrantModel]:
    return [
        GrantModel(id=model, provider=ai_access.PROVIDER, input_usd=price[0], output_usd=price[1])
        for model, price in ai_access.PRICES.items()
    ]
