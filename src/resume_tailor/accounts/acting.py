"""Working for one person: the only way into someone's data on a server."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from resume_tailor import config, workspace
from resume_tailor.accounts import store

_log = logging.getLogger(__name__)
_ID = re.compile(r"[0-9a-f]{16}")

_LOCK = threading.Lock()
#: One lock per person while their settings load; loaded people are in `_ready`.
_loading: dict[str, threading.Lock] = {}
_ready: set[str] = set()


def is_ready(person: str) -> bool:
    return person in _ready


def prepare(person: str) -> None:
    """Load a person's active profile, once. The first time it also creates their folders."""
    if person in _ready:
        return
    with _LOCK:
        lock = _loading.setdefault(person, threading.Lock())
    with lock:
        if person in _ready:
            return
        with config.as_person(person):
            workspace.bootstrap()
        _ready.add(person)


def forget(person: str) -> None:
    """Drop what is loaded for a person; the next use loads it again."""
    _ready.discard(person)
    config.forget_person(person)


@contextmanager
def acting_as(person: str | None) -> Iterator[None]:
    """Work for ``person`` inside this block. On a desktop it is None and changes nothing."""
    if person is None:
        if config.is_server():
            raise config.NoPerson("Nobody was named to work for.")
        yield
        return
    if not _ID.fullmatch(person):
        raise config.NoPerson("That is not an account.")
    prepare(person)
    with config.as_person(person):
        yield


def everyone() -> list[str | None]:
    """Who background work is for: every active account, or the desktop's one user."""
    if not config.is_server():
        return [None]
    return [person.id for person in store.people() if person.active]


def each_person(step: Callable[[], object], what: str) -> None:
    """Run ``step`` for everyone in turn. One person's failure is logged and the next goes
    on."""
    for person in everyone():
        try:
            with acting_as(person):
                step()
        except Exception:  # noqa: BLE001 - never one person's problem for the others
            _log.exception("%s failed", what)
