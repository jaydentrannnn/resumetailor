"""What the owner's key has cost this month, and the limit checked before every call.

Before a request is sent, the most it can cost is set aside: every byte counted as one
input token, and the whole output budget used. When the answer comes, the real cost takes
its place. Each step is one database transaction, so requests sent at the same moment
cannot pass the limit together. A request whose cost never arrived (the app stopped, the
provider did not say) counts as the most it could be: the total may read high, never low.

These are list prices. The provider's bill decides, so the owner sets a cap there too.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from resume_tailor.accounts import store

_MICRO = 1_000_000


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


def set_aside(
    person_id: str, model: str, price: tuple[float, float], *, input_tokens: int,
    output_tokens: int, monthly_usd: float,
) -> int | None:
    """Hold the most this request can cost and return its record. None: only other
    requests' unfinished holds are in the way, so ask again. Raises `LimitReached`."""
    most = _micro(input_tokens, output_tokens, price)
    limit = math.floor(monthly_usd * _MICRO)
    now = datetime.now(UTC)
    with store._changing() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(COALESCE(cost, set_aside)), 0) AS total,"
            " COALESCE(SUM(cost), 0) AS settled FROM spend WHERE month=? AND person_id=?",
            (month(now), person_id),
        ).fetchone()
        if row["settled"] + most > limit:
            raise LimitReached(
                f"This month's AI limit of ${monthly_usd:.2f} has no room for another request "
                f"(${row['settled'] / _MICRO:.2f} used). It starts again next month, or ask "
                "whoever runs the server."
            )
        if row["total"] + most > limit:
            return None
        done = conn.execute(
            "INSERT INTO spend(person_id, month, at, model, set_aside) VALUES(?,?,?,?,?)",
            (person_id, month(now), now.isoformat(), model, most),
        )
        return done.lastrowid


def settle(
    record: int, price: tuple[float, float], tokens_in: int | None, tokens_out: int | None
) -> None:
    """Put the real cost in place of what was set aside; unknown usage costs all of it."""
    with store._changing() as conn:
        if tokens_in is None or tokens_out is None:
            conn.execute("UPDATE spend SET cost=set_aside WHERE id=?", (record,))
            return
        conn.execute(
            "UPDATE spend SET cost=?, input_tokens=?, output_tokens=? WHERE id=?",
            (_micro(tokens_in, tokens_out, price), tokens_in, tokens_out, record),
        )


def give_back(record: int) -> None:
    """The request was refused or never sent: it cost nothing."""
    with store._changing() as conn:
        conn.execute("DELETE FROM spend WHERE id=?", (record,))


def close_unfinished() -> None:
    """At startup: requests the last process never heard back from cost the most they could."""
    with store._changing() as conn:
        conn.execute("UPDATE spend SET cost=set_aside WHERE cost IS NULL")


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
