"""`/api/admin`: the people of a home server, their sign-ins, limits and keys.

Only an admin's browser on the private port gets here (`web/security.py`). Everything that
changes something, or opens somebody's work, is written to the admin log.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from resume_tailor import accounts, config, workspace
from resume_tailor.accounts import admin_log, archive, permissions, store
from resume_tailor.apply.funnel import cover_on_demand, daily_progress, mail_sync
from resume_tailor.apply.funnel import operations as apply_operations
from resume_tailor.infra import secret_store
from resume_tailor.link import settings as link_settings
from resume_tailor.web import access, admin_views, jobs, security, template_ops
from resume_tailor.web.admin_schemas import (
    AdminPerson,
    Archive,
    KeyValue,
    LaptopCode,
    LogEntry,
    NewPerson,
    PersonChange,
    RemovePerson,
    SignInLink,
    SignOut,
)

#: How long a removal waits for the person's work to stop.
_STOP_S = 20.0
_MB = 1024 * 1024


def admin(request: Request) -> store.Person:
    """The admin who is asking. The gate has checked; this is for a route that somebody
    one day registers under another path."""
    visit = request.scope.get(security.VISIT_KEY)
    if not isinstance(visit, security.Visit) or not visit.admin_page:
        raise HTTPException(404, "Not found.")
    return visit.person


router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])


def find(person_id: str) -> store.Person:
    """The person a route names, by id only."""
    person = store.get(person_id)
    if person is None:
        raise HTTPException(404, "There is no such account.")
    return person


@contextmanager
def refusing() -> Iterator[None]:
    """Turn a refusal by the account list into an answer."""
    try:
        yield
    except (store.AccountError, link_settings.LinkError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except secret_store.SecretStoreError as exc:
        raise HTTPException(503, "The keys could not be read or saved.") from exc


def address(request: Request, *, public: bool) -> str:
    """Where a browser or laptop reaches this server: the public address for laptops that
    have no Tailscale, else the one the admin is using."""
    outside = access.public_address() if public else None
    return outside or security.own_address(request.scope, request.headers)


# ---- People ----------------------------------------------------------------------------


@router.get("/people")
def people(request: Request) -> list[AdminPerson]:
    me = admin(request).id
    return [admin_views.admin_person(person, me) for person in store.people()]


@router.post("/people")
def add(request: Request, body: NewPerson) -> AdminPerson:
    me = admin(request)
    with refusing():
        person = store.add_person(body.name, body.role, body.email)
    admin_log.add(me, "added", person, body.role)
    return admin_views.admin_person(person, me.id)


@router.patch("/people/{person_id}")
def change(request: Request, person_id: str, body: PersonChange) -> AdminPerson:
    me, person = admin(request), find(person_id)
    sent = body.model_fields_set
    about = sent & {"name", "email", "role"}
    if person.id == me.id and (body.status == "paused" or body.role == "member"):
        raise HTTPException(409, "You cannot pause or demote yourself.")
    with refusing():
        if about:
            person = store.change_person(
                person.id, body.name or person.name,
                body.email if "email" in sent else person.email, body.role or person.role,
            )
            admin_log.add(me, "changed", person, ", ".join(sorted(about)))
        if body.status and body.status != person.status:
            store.set_status(person.id, body.status)
            admin_log.add(me, "paused" if body.status == "paused" else "resumed", person)
        if body.permissions:
            _save_permissions(me, person, body.permissions)
    jobs.get_queue().look_again()
    return admin_views.admin_person(find(person.id), me.id)


def _save_permissions(
    me: store.Person, person: store.Person, wanted: permissions.Permissions
) -> None:
    before = permissions.of(person.id).model_dump()
    permissions.save(person.id, wanted)
    changed = [f"{name}: {value}" for name, value in wanted.model_dump().items()
               if value != before[name]]
    if changed:
        admin_log.add(me, "changed permissions", person, "; ".join(changed))


# ---- Sign-ins --------------------------------------------------------------------------


@router.post("/people/{person_id}/sign-out")
def sign_out(request: Request, person_id: str, body: SignOut) -> AdminPerson:
    me, person = admin(request), find(person_id)
    store.sign_out(person.id, body.kind)
    admin_log.add(me, "signed out", person, body.kind or "everywhere")
    return admin_views.admin_person(person, me.id)


@router.post("/people/{person_id}/sign-in-link")
def sign_in_link(request: Request, person_id: str) -> SignInLink:
    """A link for a browser that can reach this private address. Others sign in at
    Cloudflare with their email."""
    me, person = admin(request), find(person_id)
    token = store.issue(person.id, "signin")
    admin_log.add(me, "made a sign-in link", person)
    return SignInLink(
        url=f"{address(request, public=False)}/?t={token}",
        expires_at=(datetime.now(UTC) + store.LIFETIME["signin"]).isoformat(timespec="seconds"),
    )


@router.post("/people/{person_id}/laptop-code")
def laptop_code(request: Request, person_id: str) -> LaptopCode:
    me, person = admin(request), find(person_id)
    with refusing():
        where = link_settings.checked_url(address(request, public=True))
        client_id, client_secret = access.service_token()
        code = link_settings.make_code(link_settings.Connection(
            where, store.issue(person.id, "laptop"), client_id, client_secret,
        ))
    admin_log.add(me, "replaced the laptop code", person)
    return LaptopCode(code=code)


# ---- Their keys: set, replaced or removed, never read ----------------------------------


def _check_key(name: str) -> None:
    if name not in config.SAVABLE_CREDENTIALS:
        raise HTTPException(404, "There is no such key.")


@router.put("/people/{person_id}/keys/{name}")
def set_key(request: Request, person_id: str, name: str, body: KeyValue) -> AdminPerson:
    me, person = admin(request), find(person_id)
    _check_key(name)
    with refusing(), accounts.acting_as(person.id):
        secret_store.set(f"api_key:{name}", body.value.strip())
    admin_log.add(me, "saved a key", person, name)
    return admin_views.admin_person(person, me.id)


@router.delete("/people/{person_id}/keys/{name}")
def delete_key(request: Request, person_id: str, name: str) -> AdminPerson:
    me, person = admin(request), find(person_id)
    _check_key(name)
    with refusing(), accounts.acting_as(person.id):
        secret_store.delete(f"api_key:{name}")
    admin_log.add(me, "removed a key", person, name)
    return admin_views.admin_person(person, me.id)


@router.delete("/people/{person_id}/mailbox")
def delete_mailbox(request: Request, person_id: str) -> AdminPerson:
    """Forget the mailbox, its password and the email text, in every profile."""
    me, person = admin(request), find(person_id)
    with refusing(), accounts.acting_as(person.id):
        for entry in workspace.list_workspaces():
            with config.use_context(config.context_for_workspace(entry.id)):
                mail_sync.forget()
    admin_log.add(me, "removed the mailbox", person)
    return admin_views.admin_person(person, me.id)


# ---- Leaving ---------------------------------------------------------------------------


def _stop_work(person: store.Person) -> bool:
    """Cancel everything that runs for a paused person; whether it has all stopped."""
    until = time.monotonic() + _STOP_S
    queue = jobs.get_queue()
    with accounts.acting_as(person.id):
        while True:
            for operation in apply_operations.active_all():
                with suppress(KeyError, RuntimeError):  # it ended this moment
                    apply_operations.control(operation.operation_id, "cancel")
            for job in queue.iter_jobs():
                queue.cancel(job.job_id)
            idle = not (queue.busy() or apply_operations.active() or daily_progress.daily_busy()
                        or mail_sync.running() or cover_on_demand.busy()
                        or template_ops.LOCK.locked())  # installing one or measuring its fit
            if idle or time.monotonic() >= until:
                return idle
            time.sleep(0.2)


@router.delete("/people/{person_id}")
def remove(request: Request, person_id: str, body: RemovePerson) -> Archive:
    """Archive a person's work for a year and delete the account with everything else."""
    me, person = admin(request), find(person_id)
    if person.id == me.id:
        raise HTTPException(409, "You cannot remove yourself.")
    if body.confirm.strip().casefold() != person.name.casefold():
        raise HTTPException(422, "Type the person's name to remove them.")
    with refusing():
        store.set_status(person.id, "paused")
        store.sign_out(person.id)
        if not _stop_work(person):
            raise HTTPException(409, "Their work is still stopping, and the account is paused. "
                                "Try again in a minute.")
        kept = archive.remove(person)
    admin_log.add(me, "removed", person)
    return _archive_out(kept)


def _archive_out(kept: archive.Archive) -> Archive:
    return Archive(id=kept.id, name=kept.name, removed_at=kept.removed_at,
                   delete_on=kept.delete_on, size_mb=-(-kept.size // _MB))


@router.get("/archives")
def archives() -> list[Archive]:
    return [_archive_out(kept) for kept in archive.archives()]


@router.delete("/archives/{archive_id}")
def delete_archive(request: Request, archive_id: str) -> list[Archive]:
    me = admin(request)
    with refusing():
        kept = archive.delete(archive_id)
    admin_log.add(me, "deleted an archive", detail=kept.name)
    return archives()


@router.get("/log")
async def log(before: int | None = None) -> list[LogEntry]:
    entries = await run_in_threadpool(admin_log.entries, before=before)
    return [LogEntry(**vars(entry)) for entry in entries]
