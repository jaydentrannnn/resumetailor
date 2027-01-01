"""Live state that a server keeps once for each person.

A module-level dict, lock or flag is one thing for the whole process. That is right on a
desktop, but on a home server it would show one person another's work, or make them wait
for it. These stand in for the plain ones: on a desktop each is a single object, and on a
server each person gets their own (`config.current_person`), so the code using them reads
the same. Without a person a server raises `config.NoPerson`.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, MutableMapping, MutableSet
from typing import Annotated, Any

from pydantic import AfterValidator

from resume_tailor import config

#: A file or folder named in saved data. Reading it on a server empties one that is not
#: this person's own (`config.own_path`): they can import data that names any file.
StoredPath = Annotated[str, AfterValidator(lambda path: path if config.own_path(path) else "")]


class PerPerson[T]:
    """One ``T`` for each person, made on first use."""

    def __init__(self, make: Callable[[], T]) -> None:
        self._make = make
        self._items: dict[str | None, T] = {}
        self._lock = threading.Lock()

    def get(self) -> T:
        person = config.current_person() if config.is_server() else None
        with self._lock:
            if person not in self._items:
                self._items[person] = self._make()
            return self._items[person]


class PersonDict[K, V](MutableMapping[K, V]):
    """A dict that holds only the current person's entries. ``make`` gives the first ones."""

    def __init__(self, make: Callable[[], dict[K, V]] = dict) -> None:
        self._own: PerPerson[dict[K, V]] = PerPerson(make)

    def __getitem__(self, key: K) -> V:
        return self._own.get()[key]

    def __setitem__(self, key: K, value: V) -> None:
        self._own.get()[key] = value

    def __delitem__(self, key: K) -> None:
        del self._own.get()[key]

    def __iter__(self) -> Iterator[K]:
        return iter(self._own.get())

    def __len__(self) -> int:
        return len(self._own.get())


class PersonSet[T](MutableSet[T]):
    """A set that holds only the current person's members."""

    def __init__(self) -> None:
        self._own: PerPerson[set[T]] = PerPerson(set)

    @classmethod
    def _from_iterable(cls, it: Any) -> Any:
        return set(it)  # what `a | b` and the like return

    def __contains__(self, value: object) -> bool:
        return value in self._own.get()

    def __iter__(self) -> Iterator[T]:
        return iter(self._own.get())

    def __len__(self) -> int:
        return len(self._own.get())

    def add(self, value: T) -> None:
        self._own.get().add(value)

    def discard(self, value: T) -> None:
        self._own.get().discard(value)

    def update(self, values: Any) -> None:
        self._own.get().update(values)

    def difference_update(self, values: Any) -> None:
        self._own.get().difference_update(values)


class PersonProxy:
    """Any other object, one for each person: every attribute is that one's."""

    def __init__(self, make: Callable[[], Any]) -> None:
        object.__setattr__(self, "_own", PerPerson(make))

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_own").get(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(object.__getattribute__(self, "_own").get(), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(object.__getattribute__(self, "_own").get(), name)


class PersonLock:
    """A lock each person has to themselves. Same use as `threading.Lock`."""

    def __init__(self, make: Callable[[], Any] = threading.Lock) -> None:
        self._own: PerPerson[Any] = PerPerson(make)

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return self._own.get().acquire(blocking, timeout)

    def release(self) -> None:
        self._own.get().release()

    def locked(self) -> bool:
        return self._own.get().locked()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc: object) -> None:
        self.release()
