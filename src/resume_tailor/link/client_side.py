"""One laptop sync at a time, whether started by the timer or by hand."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime

from pydantic import BaseModel

from resume_tailor import config
from resume_tailor.apply.funnel import store
from resume_tailor.infra import server_lock

from . import exchange, models, settings
from .remote import Problem, Remote


class State(BaseModel):
    linked: bool = False
    address: str = ""
    server_profile: str = ""
    last_sync: str = ""
    problem: models.Problem = ""
    message: str = ""
    waiting: int = 0
    applications: int = 0
    pending_changes: int = 0


_state = State()
_pass = threading.Lock()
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


def connect(code: str) -> State:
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
            status = remote.status()
            settings.save(connection)
        _matched = False
        _state = State(
            address=connection.url, server_profile=status.workspace_label, waiting=status.waiting
        )
        _start_worker()
        return state()


def disconnect() -> State:
    global _state
    with _pass:
        if settings.active():
            exchange.forget_requests()
            settings.forget()
            _state = State()
            _wake.set()
        return State()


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
                _state.server_profile = status.workspace_label
                _state.waiting = status.waiting
                if not _matched:
                    exchange.match(remote)
                    _matched = True
                exchange.results(remote)
                exchange.postings(remote)
                exchange.check(remote)
                exchange.receive(remote)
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
        _wake.wait(delay if settings.load() else None)
        delay = min(delay * 2, 900) if failed and not _wake.is_set() else 60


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
