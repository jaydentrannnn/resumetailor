"""One laptop sync at a time, whether started by the timer or by hand."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

from resume_tailor import config
from resume_tailor.apply.funnel import store
from resume_tailor.infra import server_lock

from . import copies, exchange, laptop_copy, models, server_ai, settings
from .remote import Problem, Remote


class Choice(BaseModel):
    """Both sides hold something, and the student says which copy to keep."""

    here: models.Content
    server: models.Content


class State(BaseModel):
    linked: bool = False
    address: str = ""
    server_profile: str = ""
    #: Not connected yet: one of these two has to be settled first.
    notice_needed: bool = False
    choice: Choice | None = None
    #: The profile the copy that was not kept is saved as, and on which side.
    backup: str = ""
    backup_on: Literal["", "here", "server"] = ""
    #: When this computer last took a changed copy of the resume, template and answers.
    copied_at: str = ""
    #: The server's version, when it is not this app's.
    other_version: str = ""
    #: The model the server uses for form answers; "" when this account has no AI there.
    ai_model: str = ""
    last_sync: str = ""
    problem: models.Problem = ""
    message: str = ""
    waiting: int = 0
    applications: int = 0
    pending_changes: int = 0


_state = State()
_pass = threading.Lock()
#: How long to wait for more changes before a sync they asked for.
_SETTLE_S = 3.0
_wake = threading.Event()
_shutdown = threading.Event()
_worker: threading.Thread | None = None
_running = False
#: Whether rows both sides already had were linked since the app started or connected.
_matched = False


def state() -> State:
    connection = settings.active()
    if not connection:
        return State()
    view = _state.model_copy() if _state.address == connection.url else State()
    view.linked = True
    view.address = connection.url
    view.copied_at = laptop_copy.copied_at()
    rows = store.rows_view().values()
    view.applications = sum(1 for row in rows if row.link and row.link.server_id)
    view.pending_changes = sum(exchange.pending(row) for row in rows)
    return view


@contextmanager
def _remote(connection: settings.Connection):
    try:
        remote = Remote(connection, _shutdown if threading.current_thread() is _worker else None)
        with remote.client:
            yield remote
    except Problem:
        raise
    except Exception:  # No upstream text, validation inputs or request headers in errors.
        raise Problem() from None


def connect(
    code: str, keep: laptop_copy.Side | None = None, *, accept_notice: bool = False
) -> State:
    """Connect this profile to a server. Nothing is saved while the answer still asks
    something (`State.notice_needed`, `State.choice`): call again with the answer."""
    global _state, _matched
    with _pass, config.use_context(config.default_context()):
        try:
            connection = replace(
                settings.read_code(code), workspace_id=config.active_workspace_id() or ""
            )
        except settings.LinkError:
            raise
        except ValueError:
            raise settings.LinkError("Copy the whole connection code again.") from None
        with _remote(connection) as remote:
            if accept_notice:
                remote.accept_notice()
            try:
                status = remote.status()
            except Problem as problem:
                if problem.kind != "notice":
                    raise
                return State(address=connection.url, notice_needed=True)
        here = copies.about(copies.read_all())
        if keep is None and laptop_copy.contents_differ(here, status.content):
            return State(
                address=connection.url, server_profile=status.workspace_label,
                choice=Choice(here=here, server=status.content),
            )
        connection = replace(connection, server_workspace_id=status.workspace_id)
        before = settings.load()
        settings.save(connection)
        try:
            with _remote(connection) as remote:
                backup = laptop_copy.connect(remote, keep, status.content)
        except BaseException:
            settings.forget()  # first, so a failure below leaves it connected to neither
            if before:
                settings.save(before)
            raise
        _matched = False
        _state = State(
            address=connection.url, backup=backup,
            backup_on=("server" if keep == "here" else "here") if backup else "",
        )
        _heard(status)
        _start_worker()
        return state()


def _heard(status: models.LinkStatus) -> None:
    _state.server_profile = status.workspace_label
    from resume_tailor.web.routes.diagnostics import _version

    _state.other_version = "" if status.app_version == _version() else status.app_version
    _state.waiting = status.waiting
    _state.ai_model = status.ai["heavy"].model if "heavy" in status.ai else ""
    server_ai.offered(status.ai)


def disconnect() -> State:
    """Work on this computer again, with the latest copy. Everything on the server stays."""
    global _state
    if settings.active():
        sync_once()  # take what changed there last; away, the copy here is the latest we have
    with _pass:
        if settings.active():
            exchange.forget_requests()
            settings.forget()
            laptop_copy.forget()
            server_ai.offered(None)
            _state = State()
            _wake.set()
        return State()


def noticed(problem: Problem) -> None:
    """A page could not reach the server: say so now, not after the next sync."""
    connection = settings.active()
    if connection and problem.ends_pass:
        _state.address = connection.url
        _remember(problem)


def _remember(problem: Problem) -> None:
    _state.problem = problem.kind
    _state.message = str(problem)


def sync_once() -> State:
    global _matched
    # A profile switch while HTTP is in flight must not move the reply to a new store.
    with _pass, config.use_context(config.default_context()):
        connection = settings.active()
        if not connection:
            return State()
        if not server_lock.claim():
            raise Problem()
        _state.address = connection.url
        try:
            with _remote(connection) as remote:
                status = remote.status()
                _heard(status)
                if not _matched:
                    exchange.match(remote)
                    _matched = True
                exchange.results(remote)
                exchange.postings(remote)
                exchange.check(remote)
                exchange.receive(remote)
                laptop_copy.refresh(remote)
                _state.waiting = remote.status().waiting if status.waiting else 0
        except Problem as exc:
            _remember(exc)
        else:
            _state.last_sync = datetime.now(UTC).isoformat(timespec="seconds")
            _state.problem = ""
            _state.message = exchange.missed_message(len(remote.missed))
        return state()


def prepare(ids: list[str], *, force: bool) -> tuple[int, str]:
    """Ask the server to tailor these: how many it took, and why it did not take another.

    A failed request leaves the selected postings available for another try.
    """
    with _pass:
        connection = settings.active()
        if not connection:
            raise Problem("profile")
        if not server_lock.claim():
            raise Problem()
        try:
            with _remote(connection) as remote:
                exchange.results(remote)
                return exchange.postings(remote, ids, force=force)
        except Problem as exc:
            _remember(exc)
            raise


def _loop() -> None:
    delay = 60
    while _running:
        _wake.clear()
        try:
            view = sync_once()
            failed = bool(view.problem)
        except Exception:  # A local storage error must not end future attempts.
            _remember(Problem())
            failed = True
        if not _running:
            return
        if not failed:
            delay = 60
        if _wake.wait(delay if settings.load() else None):
            _shutdown.wait(_SETTLE_S)  # several changes in a row are one sync
        delay = min(delay * 2, 900) if failed and not _wake.is_set() else 60


def soon() -> None:
    """Something changed on the server through this app: take it over now."""
    _wake.set()


def _start_worker() -> None:
    global _worker
    if not _running:
        return
    if _worker and _worker.is_alive():
        _wake.set()
        return
    _worker = threading.Thread(target=_loop, name="home-server-sync", daemon=True)
    _worker.start()


def start() -> None:
    """Called by the lifespan owning the data lock. No thread on an unlinked install."""
    global _running
    if not config.is_server():
        with _pass:
            _shutdown.clear()
            _running = True
            if settings.load():
                _start_worker()


def stop() -> None:
    global _running
    _running = False
    _shutdown.set()
    _wake.set()
    if _worker:
        _worker.join()
