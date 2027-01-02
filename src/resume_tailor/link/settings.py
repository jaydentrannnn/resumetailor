"""The laptop's saved connection to its home server, and the code that sets it up.

One connection per data folder, tied to the profile it was made for: another profile on
the same laptop stays unlinked. The address is in ``<DATA_ROOT>/server_link.json``; the
token and the Cloudflare Access keys are in the secret store, never in a file. The file
names the one secret that belongs to its address, so writing it changes both at once: a
token is never sent to the address of another connection.

A connection code is one line the server prints for one person's laptop (``python -m
resume_tailor.accounts code <name> <address>``) and the student pastes into
Settings. It holds the secrets, so it is as private as a password.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from resume_tailor import config
from resume_tailor.infra import atomic, secret_store

FILENAME = "server_link.json"
CODE_PREFIX = "rtlink1."
TOKEN_HEADER = "X-RT-Token"
#: Which of the person's profiles the laptop is connected to. The server refuses a request
#: for one that is not open there, so nothing lands in the wrong profile.
PROFILE_HEADER = "X-RT-Profile"
_SECRETS = ("token", "access_id", "access_secret")
#: Tailscale's own address range: traffic in it is already encrypted.
_TAILNET = ipaddress.ip_network("100.64.0.0/10")


class LinkError(ValueError):
    """A code or address that cannot be used; the message is for the student."""


@dataclass(frozen=True)
class Connection:
    """A home server this app may talk to. ``repr`` leaves the secrets out."""

    url: str
    token: str = field(repr=False)
    #: Cloudflare Access service token, when the server is behind one.
    access_id: str = field(default="", repr=False)
    access_secret: str = field(default="", repr=False)
    workspace_id: str = ""
    #: The profile on the server this one is connected to.
    server_workspace_id: str = ""

    def headers(self) -> dict[str, str]:
        """What every request to the server carries."""
        sent = {TOKEN_HEADER: self.token}
        if self.access_id:
            sent["CF-Access-Client-Id"] = self.access_id
            sent["CF-Access-Client-Secret"] = self.access_secret
        if self.server_workspace_id:
            sent[PROFILE_HEADER] = self.server_workspace_id
        return sent


def checked_url(url: str) -> str:
    """``url`` without a trailing slash, or `LinkError`.

    Plain http is refused outside this computer and Tailscale: the token would travel
    readable.
    """
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in {"http", "https"} or not host:
        raise LinkError("The server address must start with https://")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path:
        raise LinkError("The server address must be just the address, without a path.")
    if parts.scheme == "http" and not _private_network(host):
        raise LinkError("Use an https:// address, so the connection is encrypted.")
    return url


def _private_network(host: str) -> bool:
    if host == "localhost" or host.endswith(".ts.net"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address in _TAILNET


def make_code(connection: Connection) -> str:
    """The one-line code `read_code` turns back into ``connection``."""
    raw = json.dumps({
        "u": checked_url(connection.url), "t": connection.token,
        "i": connection.access_id, "s": connection.access_secret,
    }, separators=(",", ":"))
    return CODE_PREFIX + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def read_code(code: str) -> Connection:
    """The connection in a pasted code, or `LinkError`."""
    text = "".join(code.split())
    broken = LinkError("That is not a complete connection code. Copy the whole line again.")
    if not text.startswith(CODE_PREFIX):
        raise broken
    body = text[len(CODE_PREFIX):]
    try:
        raw = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        values = [raw["u"], raw["t"], raw.get("i") or "", raw.get("s") or ""]
    except (binascii.Error, ValueError, KeyError, TypeError, AttributeError):
        raise broken from None
    if not all(isinstance(value, str) for value in values) or not values[1]:
        raise broken
    url, token, access_id, access_secret = values
    if any(ch < "!" or ch > "~" for value in values[1:] for ch in value):
        raise broken  # these become header values
    return Connection(checked_url(url), token, access_id, access_secret)


def _path() -> Path:
    return config.DATA_ROOT / FILENAME


def _secret(key: object) -> str:
    return f"server_link:{key}"


def _key() -> str:
    """Which secret the saved connection uses; empty when there is no connection."""
    try:
        return str(json.loads(_path().read_text(encoding="utf-8"))["key"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def save(connection: Connection) -> None:
    """Store ``connection``. When anything fails, the one saved before stays as it was;
    `secret_store.SecretStoreError` says the secrets cannot be kept."""
    before, key = _key(), uuid.uuid4().hex
    secret_store.set(
        _secret(key), json.dumps({name: getattr(connection, name) for name in _SECRETS})
    )
    try:
        atomic.write_text(_path(), json.dumps({
            "url": connection.url, "workspace_id": connection.workspace_id,
            "server_workspace_id": connection.server_workspace_id, "key": key,
        }, indent=2) + "\n")
    except BaseException:
        with suppress(secret_store.SecretStoreError):
            secret_store.delete(_secret(key))
        raise
    if before:
        with suppress(secret_store.SecretStoreError):  # nothing uses it any more
            secret_store.delete(_secret(before))


def forget() -> None:
    """Remove the connection and its secrets. Applications already here stay."""
    key = _key()
    _path().unlink(missing_ok=True)
    if key:
        secret_store.delete(_secret(key))


#: The last connection read, by its file's path and time: every page request asks, and the
#: system's password store is slow. Every change writes the file again (`save`).
_read_last: tuple[tuple[Path, int], Connection] | None = None


def load() -> Connection | None:
    """The saved connection, whichever profile is active; None when there is none."""
    global _read_last
    path = _path()
    try:
        version = (path, path.stat().st_mtime_ns)
    except OSError:
        return None
    last = _read_last
    if last is not None and last[0] == version:
        return last[1]
    connection = _load(path)
    _read_last = (version, connection) if connection else None
    return connection


def _load(path: Path) -> Connection | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        url, workspace_id = str(raw["url"]), str(raw.get("workspace_id") or "")
        server_workspace_id = str(raw.get("server_workspace_id") or "")
        secrets = json.loads(secret_store.get(_secret(raw["key"])) or "{}")
        token, access_id, access_secret = (str(secrets.get(name) or "") for name in _SECRETS)
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            secret_store.SecretStoreError):
        return None
    if not token:
        return None
    return Connection(
        url, token, access_id, access_secret, workspace_id, server_workspace_id
    )


def active() -> Connection | None:
    """The connection when it belongs to the active profile. Always None on a server."""
    if config.is_server():
        return None
    connection = load()
    if connection is None or connection.workspace_id != (config.active_workspace_id() or ""):
        return None
    return connection


def linked() -> bool:
    """Whether the active profile's heavy work happens on a home server."""
    return active() is not None
