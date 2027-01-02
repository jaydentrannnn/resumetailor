"""What the owner's key has cost this month, and the limit checked before every call.

Before a request is sent, the most it can cost is set aside: every byte counted as one
input token, and the whole output budget used. When the answer comes, the real cost takes
its place. Both steps are one database transaction, so requests sent at the same moment
cannot pass the limit together. A request whose cost never arrived (the app stopped, the
provider did not say) keeps what was set aside: the total may read high, never low.

These are list prices. The provider's bill decides, so the owner sets a cap there too.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from resume_tailor.accounts import store

_MICRO = 1_000_000
#: How long a request waits for others to give back what they set aside.
_WAIT_S = 120.0
_POLL_S = 0.5


class LimitReached(RuntimeError):
    """The month's limit leaves no room for this request."""


@dataclass(frozen=True)
class Usage:
    """One person's month, in dollars."""

    usd: float
    requests: int
    input_tokens: int
    output_tokens: int


def month(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


def _micro(tokens_in: int, tokens_out: int, price: tuple[float, float]) -> int:
    """Millionths of a dollar: a price per million tokens is a price per token in those."""
    return math.ceil(tokens_in * price[0] + tokens_out * price[1])


def _try_set_aside(person_id: str, model: str, most: int, limit: int) -> tuple[int | None, bool]:
    """(row id, whether waiting may help). No id: there is no room now."""
    now = datetime.now(UTC)
    with store._changing() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(COALESCE(cost, set_aside)), 0) AS total,"
            " COALESCE(SUM(cost), 0) AS settled FROM spend WHERE month=? AND person_id=?",
            (month(now), person_id),
        ).fetchone()
        if row["total"] + most > limit:
            return None, row["settled"] + most <= limit
        done = conn.execute(
            "INSERT INTO spend(person_id, month, at, model, set_aside) VALUES(?,?,?,?,?)",
            (person_id, month(now), now.isoformat(), model, most),
        )
        return done.lastrowid, True


def set_aside(
    person_id: str, model: str, price: tuple[float, float], *, input_bytes: int,
    output_tokens: int, monthly_usd: float,
    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Hold the most this request can cost and return its record. Waits while only other
    requests' unfinished holds are in the way. Raises `LimitReached`."""
    most = _micro(input_bytes, output_tokens, price)
    limit = math.floor(monthly_usd * _MICRO)
    until = clock() + _WAIT_S
    while True:
        record, may_wait = _try_set_aside(person_id, model, most, limit)
        if record is not None:
            return record
        if not may_wait or clock() >= until:
            raise LimitReached(
                f"This month's AI limit of ${monthly_usd:.2f} is used up. It starts again "
                "next month, or ask whoever runs the server."
            )
        sleep(_POLL_S)


def settle(
    record: int, price: tuple[float, float], tokens_in: int | None, tokens_out: int | None
) -> None:
    """Put the real cost in place of what was set aside. Unknown usage changes nothing."""
    if tokens_in is None or tokens_out is None:
        return
    with store._changing() as conn:
        conn.execute(
            "UPDATE spend SET cost=?, input_tokens=?, output_tokens=? WHERE id=?",
            (_micro(tokens_in, tokens_out, price), tokens_in, tokens_out, record),
        )


def give_back(record: int) -> None:
    """The request was refused or never sent: it cost nothing."""
    with store._changing() as conn:
        conn.execute("DELETE FROM spend WHERE id=?", (record,))


def usage(person_id: str, in_month: str | None = None) -> Usage:
    with store._open() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(COALESCE(cost, set_aside)), 0) AS total, COUNT(*) AS n,"
            " COALESCE(SUM(input_tokens), 0) AS tin, COALESCE(SUM(output_tokens), 0) AS tout"
            " FROM spend WHERE month=? AND person_id=?",
            (in_month or month(), person_id),
        ).fetchone()
    return Usage(row["total"] / _MICRO, row["n"], row["tin"], row["tout"])


def month_total() -> float:
    """What everyone together used of the owner's key this month, removed people too."""
    with store._open() as conn:
        total = conn.execute(
            "SELECT COALESCE(SUM(COALESCE(cost, set_aside)), 0) FROM spend WHERE month=?",
            (month(),),
        ).fetchone()[0]
    return total / _MICRO
