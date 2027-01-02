"""Who signed in at Cloudflare, read from the note it signs onto every request.

A home server answers on two ports of one process (`web/serve.py`). The private one is for
Tailscale and the server itself. The public one is only for the Cloudflare tunnel, and
there every request must carry Cloudflare Access's signed note (a JWT), which this module
checks: the signature, the team, the application it was made for and its time. Cloudflare
being in front is not enough: the tunnel's settings could be wrong one day.

A note says which email signed in, or, for a laptop app, that it holds the service token
in its connection code.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
import jwt

_log = logging.getLogger(__name__)

HEADER = "cf-access-jwt-assertion"
#: On every request that came through Cloudflare.
RAY_HEADER = "cf-ray"

_TEAM = re.compile(r"([a-z0-9-]+)(?:\.cloudflareaccess\.com)?")
#: Cloudflare changes its keys every six weeks and accepts the old ones for another week.
_KEYS_FRESH_S = 3600.0
#: An unknown key asks Cloudflare again, but not more often than this.
_KEYS_RETRY_S = 30.0
_CLOCK_LEEWAY_S = 30


class Unavailable(RuntimeError):
    """Cloudflare's keys could not be read, so nobody can be checked right now."""


class Misconfigured(RuntimeError):
    """The public port is on without what is needed to check who comes in."""


@dataclass(frozen=True)
class SignIn:
    """What a valid note says."""

    #: None for a laptop app's service token.
    email: str | None
    #: When Cloudflare made the note (Unix time).
    at: int


def public_port() -> int | None:
    value = os.environ.get("RESUME_TAILOR_PUBLIC_PORT", "").strip()
    return int(value) if value else None


def is_public(scope: dict[str, Any]) -> bool:
    """Whether a request came in on the public port. The address it asked for is the
    sender's word; the port it arrived at is not."""
    port = public_port()
    return port is not None and (scope.get("server") or (None, port))[1] == port


def _issuer() -> str:
    found = _TEAM.fullmatch(os.environ.get("RESUME_TAILOR_ACCESS_TEAM", "").strip().lower())
    if not found:
        raise Misconfigured("RESUME_TAILOR_ACCESS_TEAM must be your Cloudflare team name.")
    return f"https://{found.group(1)}.cloudflareaccess.com"


def _audience() -> str:
    value = os.environ.get("RESUME_TAILOR_ACCESS_AUD", "").strip()
    if not value:
        raise Misconfigured("RESUME_TAILOR_ACCESS_AUD must be the application's AUD tag.")
    return value


def public_address() -> str | None:
    """Where people outside Tailscale reach the server, with https://."""
    return os.environ.get("RESUME_TAILOR_PUBLIC_ADDRESS", "").strip().rstrip("/") or None


def service_token() -> tuple[str, str]:
    """What a laptop app shows Cloudflare instead of an email; empty without a public
    address. It opens only the door: the code it travels in says whose laptop it is."""
    if public_address() is None:
        return "", ""
    return (os.environ.get("RESUME_TAILOR_ACCESS_CLIENT_ID", "").strip(),
            os.environ.get("RESUME_TAILOR_ACCESS_CLIENT_SECRET", "").strip())


def logout_url(host: str) -> str:
    """Ends this person's sign-ins at Cloudflare and comes back to ``host``."""
    return f"/cdn-cgi/access/logout?returnTo={quote(f'https://{host}/', safe='')}"


def check_settings() -> None:
    """Raise `Misconfigured` when the public port could not check anyone."""
    if public_port() is not None:
        _issuer()
        _audience()


class _Keys:
    """Cloudflare's public keys by id. Known ones stay in use while it cannot be reached."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: dict[str, jwt.PyJWK] = {}
        self._asked = float("-inf")

    def get(self, key_id: str, url: str) -> jwt.PyJWK | None:
        with self._lock:
            age = time.monotonic() - self._asked
            if age > (_KEYS_FRESH_S if key_id in self._keys else _KEYS_RETRY_S):
                self._asked = time.monotonic()
                try:
                    self._keys = _download(url)
                except (httpx.HTTPError, ValueError, KeyError, jwt.PyJWTError) as exc:
                    _log.warning("could not read Cloudflare's sign-in keys: %s", exc)
            if not self._keys:
                raise Unavailable("Cloudflare's sign-in keys could not be read.")
            return self._keys.get(key_id)


def _download(url: str) -> dict[str, jwt.PyJWK]:
    response = httpx.get(url, timeout=10)
    response.raise_for_status()
    return {key["kid"]: jwt.PyJWK(key, algorithm="RS256") for key in response.json()["keys"]}


_keys = _Keys()


def check(note: str) -> SignIn | None:
    """What ``note`` says, or None when it is missing, false or too old.

    Raises:
        Unavailable: Cloudflare's keys could not be read.
    """
    issuer, audience = _issuer(), _audience()
    try:
        key_id = str(jwt.get_unverified_header(note).get("kid", ""))
        key = _keys.get(key_id, f"{issuer}/cdn-cgi/access/certs")
        if key is None:
            return None
        said = jwt.decode(
            note, key, algorithms=["RS256"], audience=audience, issuer=issuer,
            leeway=_CLOCK_LEEWAY_S, options={"require": ["exp", "iat", "aud", "iss"]},
        )
    except jwt.PyJWTError:
        return None
    if said.get("type") != "app":
        return None
    email = said.get("email")
    if email:
        return SignIn(str(email), int(said["iat"]))
    return SignIn(None, int(said["iat"])) if said.get("common_name") else None
