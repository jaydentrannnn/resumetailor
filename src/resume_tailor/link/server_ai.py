"""A connected laptop's AI requests, answered by the home server.

`config.backend_for` asks `route` first. While the server's account has AI, each request
goes there: the server adds the person's own or the owner's key, counts the cost and picks
the model, so no key of the server ever reaches a laptop. When the server cannot be
reached, the laptop's own model and key are used for the next minute (`failed`), where it
has one.

The request travels in the shape `infra.llm` already speaks, so its retries, repairs and
limits work the same way (`routes/link.py` answers it).
"""

from __future__ import annotations

import time

from resume_tailor import config

from . import models, settings

#: `Backend.origin` of a request the server answers.
ORIGIN = "home_server"
_RETRY_AFTER_S = 60.0

#: What the server said at the last sync; None before the first one.
_offered: dict[models.Role, models.AiRoute] | None = None
_down_until = 0.0


def role_of(purpose: str) -> models.Role:
    """Which of the two saved models a stage uses (Settings: everyday or form answers)."""
    return "heavy" if purpose == "answer" else "light"


def offered(routes: dict[models.Role, models.AiRoute] | None) -> None:
    """Remember what the server offers; None when nothing is known (not connected)."""
    global _offered, _down_until
    _offered = routes
    if routes is not None:
        _down_until = 0.0


def failed() -> None:
    """The server did not answer: use this laptop's own model for a while."""
    global _down_until
    _down_until = time.monotonic() + _RETRY_AFTER_S


def route(purpose: str) -> config.Backend | None:
    """The server's AI for one stage, or None to use this computer's own."""
    connection = settings.active()
    if connection is None or time.monotonic() < _down_until:
        return None
    role = role_of(purpose)
    found = (_offered or {}).get(role)
    if found is None and _offered is not None:
        return None
    return config.Backend(
        provider="openai",
        model=found.model if found else "home-server",
        base_url=f"{connection.url}/api/link/ai/{role}",
        effort=found.effort if found else "",
        origin=ORIGIN,
        credential_ref=ORIGIN,
    )


def headers() -> dict[str, str]:
    connection = settings.active()
    return connection.headers() if connection else {}
