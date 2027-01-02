"""Which AI a person on a server uses, and the owner's key behind it.

`config.backend_for` sends every stage through `route`, and `infra.llm` asks `refusal`
before it makes a client and holds money (`Meter`) before each request, so nothing in the
app can go around a permission. On a desktop all of this steps aside.

The owner's key leaves this module in one place, `owner_key`, and only for the provider's
own address written here. `config.api_key_for` and `config.credential` never return it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from collections.abc import Callable
from typing import Any

import httpx

from resume_tailor import config
from resume_tailor.accounts import fence, permissions, spending, store
from resume_tailor.infra import secret_store

_log = logging.getLogger(__name__)

#: The one provider whose key can be granted so far.
PROVIDER = "gemini"
LABEL = "Gemini"
ADDRESS = "https://generativelanguage.googleapis.com/v1beta/openai"
#: `Backend.credential_ref` of a request on the owner's key.
GRANTED = "granted:gemini"

#: What can be granted: USD per million (input, output) tokens, Google's list prices on
#: 2027-01-01. Exact names only. A model without a price here cannot be granted, because
#: nothing could stop it at the limit.
PRICES: dict[str, tuple[float, float]] = {
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-4-carbon": (4.00, 20.00),
    "gemini-3.8-flash": (1.50, 7.50),
    "gemini-3.6-flash": (1.50, 7.50),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
}

#: Where a person's own key may go: {origin: (client, address)}. Any other address could
#: point inside the server's own network.
_OWN = {
    "anthropic": ("anthropic", None),
    "gemini": ("openai", ADDRESS),
    "ollama": ("openai", "https://ollama.com/v1"),
    "openai": ("openai", "https://api.openai.com/v1"),
}

#: How long a request waits for others to give back what they set aside.
_WAIT_S = 120.0
_POLL_S = 0.5


# ---- The owner's key ------------------------------------------------------------------


def has_owner_key() -> bool:
    with fence.accounts_open():
        return bool(secret_store.owner_keys().get(PROVIDER))


def set_owner_key(value: str) -> None:
    """Save the owner's key, or forget it with an empty ``value``."""
    with fence.accounts_open():
        if value.strip():
            secret_store.owner_keys().set(PROVIDER, value.strip())
        else:
            secret_store.owner_keys().delete(PROVIDER)


def owner_key(backend: config.Backend) -> str:
    """The owner's key for a client made for ``backend``, which `route` must have built."""
    if backend.credential_ref != GRANTED or backend.base_url != ADDRESS:
        raise permissions.NotAllowed("This request may not use the owner's key.")
    with fence.accounts_open():
        return secret_store.owner_keys().get(PROVIDER) or ""


# ---- What a person gets ---------------------------------------------------------------


def usable_models(allowed: permissions.Permissions) -> list[str]:
    return [model for model in allowed.models if model in PRICES]


def check_grant(allowed: permissions.Permissions) -> None:
    """Refuse to save a grant that could not be limited."""
    if not allowed.models or len(usable_models(allowed)) != len(allowed.models):
        raise store.AccountError("Choose at least one model, and only models with a known price.")
    if allowed.monthly_usd <= 0:
        raise store.AccountError("Set a monthly limit above $0.")


def route(wanted: config.Backend, purpose: str) -> config.Backend:
    """Where this person's request really goes. With the owner's key: always the
    provider's address, and the model they chose only if it is one they may use."""
    allowed = permissions.current()
    if allowed is None:
        return wanted
    if allowed.ai == "granted" and (models := usable_models(allowed)):
        chosen = wanted.origin == PROVIDER and wanted.model in models
        return config.Backend(
            provider="openai",
            model=wanted.model if chosen else models[0],
            base_url=ADDRESS,
            effort=wanted.effort if chosen else config.default_effort(purpose, PROVIDER),
            origin=PROVIDER,
            credential_ref=GRANTED,
        )
    # Saved with a run while the owner's key was allowed.
    return wanted._replace(credential_ref="") if wanted.credential_ref == GRANTED else wanted


def on_owner_key() -> bool:
    allowed = permissions.current()
    return allowed is not None and allowed.ai == "granted"


def refusal(backend: config.Backend) -> str:
    """Why this person may not use ``backend`` (as `route` returned it), or ""."""
    allowed = permissions.current()
    if allowed is None:
        return ""
    if allowed.ai == "none":
        return "AI is turned off for this account. Ask whoever runs the server."
    if allowed.ai == "granted":
        if backend.credential_ref != GRANTED:
            return "No AI model is allowed for this account. Ask whoever runs the server."
        return "" if has_owner_key() else (
            "The server's AI key is missing. Ask whoever runs the server."
        )
    address = (backend.base_url or "").rstrip("/") or None
    if _OWN.get(backend.origin or backend.provider) == (backend.provider, address):
        return ""
    return (
        "On the server, choose Gemini, OpenAI, Claude or Ollama Cloud in AI model settings "
        "and add your own key."
    )


# ---- The monthly limit ----------------------------------------------------------------


class Hold:
    """Money set aside for one request. When the block ends, it is given back if the
    request never left, and counted in full if nobody knows what it cost."""

    def __init__(self, record: int | None = None, price: tuple[float, float] = (0, 0)) -> None:
        self._record = record
        self._price = price
        self._sent = False

    def sent(self) -> None:
        """From here on the provider may charge for it."""
        self._sent = True

    def answered(self, response: httpx.Response) -> None:
        if response.is_success:
            self._close(spending.settle, self._price, *_tokens(response))
        else:  # refused or failed: the provider does not charge for it
            self._close(spending.give_back)

    def __enter__(self) -> Hold:
        return self

    def __exit__(self, _kind: object, exc: BaseException | None, _tb: object) -> None:
        if not self._sent or isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
            self._close(spending.give_back)
        else:
            self._close(spending.settle, self._price, None, None)

    def _close(self, change: Callable[..., None], *cost: Any) -> None:
        """Write what the request cost, once. If that fails, the money stays set aside (the
        total may read high, never low) and the answer, already paid for, is still used."""
        record, self._record = self._record, None
        if record is None:
            return
        try:
            change(record, *cost)
        except sqlite3.Error:
            _log.exception("could not save what an AI request cost")


def _tokens(response: httpx.Response) -> tuple[int | None, int | None]:
    """(input, output) tokens that were charged. Gemini counts its reasoning only in the
    total, and charges it as output."""
    try:
        usage = response.json()["usage"]
        sent, written, total = (
            int(usage[key]) for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        )
    except (KeyError, TypeError, ValueError):
        return None, None
    return sent, max(written, total - sent)


class Meter:
    """Holds one person's money before each request on the owner's key."""

    def __init__(self) -> None:
        self._person = config.current_person()

    def _try(self, payload: dict[str, Any]) -> Hold | None:
        """None: no room until other requests of theirs finish."""
        allowed = permissions.of(self._person)
        model = payload["model"]
        if allowed.ai != "granted" or model not in usable_models(allowed):
            raise permissions.NotAllowed("This account may no longer use this AI model.")
        # A token is at least one byte, so this is never less than the real input.
        most_input = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        record = spending.set_aside(
            self._person, model, PRICES[model], input_tokens=most_input,
            output_tokens=payload["max_tokens"], monthly_usd=allowed.monthly_usd,
        )
        return Hold(record, PRICES[model]) if record is not None else None

    def hold(self, payload: dict[str, Any]) -> Hold:
        until = time.monotonic() + _WAIT_S
        while (held := self._try(payload)) is None:
            if time.monotonic() >= until:
                raise spending.LimitReached(_BUSY)
            time.sleep(_POLL_S)
        return held

    async def async_hold(self, payload: dict[str, Any], deadline: float) -> Hold:
        while (held := self._try(payload)) is None:
            if time.monotonic() >= deadline:
                raise spending.LimitReached(_BUSY)
            await asyncio.sleep(_POLL_S)
        return held


_BUSY = "Your other AI requests use what is left of this month's limit. Try again in a minute."
