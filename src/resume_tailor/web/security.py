"""Request gate: Host check, cross-site write check, and who the request is for.

The app serves real PII (the master resume, the applicant profile), so it only answers
requests that come from the user's own browser tab.

- **Host allow-list** (always on). A page on any website can point a hostname it
  controls at 127.0.0.1 (DNS rebinding) and then read this API as "same origin". The
  browser still sends that hostname in ``Host``, so anything other than a loopback name
  is refused. ``RESUME_TAILOR_ALLOWED_HOSTS`` (comma-separated, ``*`` for any) adds
  names, e.g. the Cloudflare tunnel's public hostname.
- **Cross-site writes** (always on). A non-GET request whose ``Origin`` is not an
  allowed host, or that the browser marks ``Sec-Fetch-Site: cross-site``, is refused.
  Without CORS a foreign page cannot read responses, but a plain form POST would still
  be delivered.
- **Session token** (opt-in, ``RESUME_TAILOR_TOKEN``: a value, or ``auto`` for a random
  one per start). ``/api/*`` then needs the ``rt_session`` cookie or an ``X-RT-Token``
  header. Opening ``/?t=<token>`` sets the cookie. The token is also written to
  ``<DATA_ROOT>/.session_token`` (0600) for the MCP server and CLI clients. The desktop
  build turns this on; other local processes can read the data folder anyway, so it
  matters most when the port is reachable by someone else.
- **Accounts** (a home server only, in place of the session token). The ``rt_session``
  cookie or the laptop app's ``X-RT-Token`` header says who is asking, and the whole
  request then runs as that person (`accounts.acting_as`). This is the only place a
  request gets a person; without one, no route can reach anyone's files. ``/?t=`` takes
  a one-use sign-in link there.
- **Extension lane** (``/api/extension/*``, plan P4-X). The paired browser extension
  calls from a ``chrome-extension://`` origin with no cookie, so these paths skip the two
  checks above and instead need the pairing token in ``X-RT-Extension``
  (`web/extension.py`); only ``/api/extension/pair/complete``, which trades a
  6-digit code for that token, is open. Their ``Origin`` must be an extension or an
  allowed host, so a web page cannot use them even with a stolen token.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from starlette.concurrency import run_in_threadpool

from resume_tailor import accounts, config
from resume_tailor.accounts import store as account_store
from resume_tailor.web import extension

COOKIE_NAME = "rt_session"
HEADER_NAME = "x-rt-token"
TOKEN_FILE_NAME = ".session_token"
#: The desktop app's base URL beside the token: its port moves within 8000-8010.
SERVER_URL_FILE_NAME = ".server_url"
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
#: Answered without the token: liveness only, no data (container healthcheck, and the
#: browser extension finding which port the app is on).
_PUBLIC_PATHS = frozenset({"/api/health"})

_EXTENSION_PREFIX = "/api/extension/"
_EXTENSION_OPEN = frozenset({"/api/extension/pair/complete"})
_EXTENSION_SCHEMES = frozenset({"chrome-extension", "moz-extension", "safari-web-extension"})

#: What a home server does not offer. The extension pairs with the laptop app, and the
#: others act on the computer the app runs on.
_NOT_ON_SERVER = (
    "/api/extension/", "/api/extension-pairings", "/api/desktop/", "/api/vertex/auth",
    "/docs", "/redoc", "/openapi.json",
)

_auto_token: str | None = None


def session_token() -> str | None:
    """The token requests must carry, or None when the token check is off."""
    global _auto_token
    raw = os.environ.get("RESUME_TAILOR_TOKEN", "").strip()
    if not raw or raw.lower() in {"off", "0", "none"}:
        return None
    if raw.lower() == "auto":
        if _auto_token is None:
            _auto_token = secrets.token_urlsafe(32)
        return _auto_token
    return raw


def token_file() -> Path:
    return config.DATA_ROOT / TOKEN_FILE_NAME


def write_token_file(token: str) -> Path:
    """Publish the token for local clients (MCP server, CLI), readable by the user only."""
    path = token_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token)
    tmp.replace(path)
    return path


def server_url_file() -> Path:
    return config.DATA_ROOT / SERVER_URL_FILE_NAME


def write_server_url(url: str) -> Path:
    """Publish where the server listens, for local clients (the MCP server)."""
    path = server_url_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(url, encoding="utf-8")
    tmp.replace(path)
    return path


def read_server_url() -> str | None:
    """The base URL the running server published, or None."""
    try:
        value = server_url_file().read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def read_client_token() -> str | None:
    """Token a local client should send: the env value, else the server's token file."""
    raw = os.environ.get("RESUME_TAILOR_TOKEN", "").strip()
    if raw and raw.lower() not in {"auto", "off", "0", "none"}:
        return raw
    try:
        value = token_file().read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def _allowed_hosts() -> tuple[frozenset[str], bool]:
    extra = {
        name.strip().lower()
        for name in os.environ.get("RESUME_TAILOR_ALLOWED_HOSTS", "").split(",")
        if name.strip()
    }
    return _LOOPBACK | extra, "*" in extra


def hostname(value: str) -> str:
    """The name part of a ``Host`` header or URL netloc: no port, no IPv6 brackets."""
    value = value.strip().lower()
    if value.startswith("["):
        return value[1:].split("]", 1)[0]
    if value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


def _headers(scope: dict[str, Any]) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}


def _session_cookie(headers: dict[str, str]) -> str:
    """The session cookie's value, or ""."""
    cookies = SimpleCookie()
    try:
        cookies.load(headers.get("cookie", ""))
    except Exception:  # noqa: BLE001 - a malformed Cookie header is just "no cookie"
        return ""
    morsel = cookies.get(COOKIE_NAME)
    return morsel.value if morsel else ""


def _person(headers: dict[str, str]) -> account_store.Person | None:
    """Who a request to a home server is from. A laptop code works only as the header and
    a browser session only as the cookie, so neither can stand in for the other."""
    code = headers.get(HEADER_NAME, "")
    if code:
        return account_store.who(code, "laptop")
    return account_store.who(_session_cookie(headers), "browser")


def _offered(scope: dict[str, Any], path: str, method: str) -> str:
    """The token in an opened sign-in link (``/?t=<token>``), or ""."""
    if scope["type"] != "http" or path != "/" or method != "GET":
        return ""
    query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
    return (query.get("t") or [""])[0]


async def _sign_in(
    scope: dict[str, Any], send, headers: dict[str, str], token: str, max_age: int | None = None
) -> None:
    """Set the session cookie and open the app. Without ``max_age`` the cookie ends with
    the browser window."""
    forwarded = headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    secure = scope.get("scheme") == "https" or forwarded == "https"
    cookie = (
        f"{COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/"
        + (f"; Max-Age={max_age}" if max_age is not None else "")
        + ("; Secure" if secure else "")
    ).encode("latin-1")
    # `?v=<version>` is a fresh cache key for `/`, so a webview holding a stale index.html
    # from an older release loads the new one exactly once (the SPA strips the param on
    # boot).
    from resume_tailor.web.routes.diagnostics import _version

    location = f"/?v={quote(_version(), safe='')}".encode("latin-1")
    await send({
        "type": "http.response.start",
        "status": 303,
        "headers": [
            (b"location", location),
            (b"set-cookie", cookie),
            (b"cache-control", b"no-store"),
            (b"content-length", b"0"),
        ],
    })
    await send({"type": "http.response.body", "body": b""})


async def _send_json(send, status: int, body: dict[str, Any], headers=()) -> None:
    payload = json.dumps(body).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode()),
            (b"cache-control", b"no-store"),
            *headers,
        ],
    })
    await send({"type": "http.response.body", "body": payload})


class RequestGateMiddleware:
    """Raw ASGI middleware applying the three checks in the module docstring."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive, send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        allowed, any_host = _allowed_hosts()

        host = hostname(headers.get("host", ""))
        if not any_host and host not in allowed:
            await _send_json(send, 400, {
                "error": "host",
                "detail": (
                    f"Host {host!r} is not allowed. If you reach the app through this "
                    "name, add it to RESUME_TAILOR_ALLOWED_HOSTS."
                ),
            })
            return

        path = scope.get("path", "")
        if config.is_server() and path.startswith(_NOT_ON_SERVER):
            await _send_json(send, 404, {"detail": "Not available on a home server."})
            return
        if path.startswith(_EXTENSION_PREFIX):
            await self._extension_lane(scope, receive, send, headers, path, allowed, any_host)
            return

        method = scope.get("method", "GET")
        if scope["type"] == "http" and method not in _SAFE_METHODS:
            origin = headers.get("origin")
            cross_site = headers.get("sec-fetch-site") == "cross-site"
            origin_host = hostname(urlsplit(origin).netloc) if origin and origin != "null" else ""
            bad_origin = origin is not None and (
                origin == "null" or (not any_host and origin_host not in allowed)
            )
            if cross_site or bad_origin:
                await _send_json(send, 403, {
                    "error": "origin",
                    "detail": "Cross-site requests are not accepted.",
                })
                return

        if config.is_server():
            await self._account_lane(scope, receive, send, headers, path, method)
            return
        token = session_token()
        if token is None:
            await self.app(scope, receive, send)
            return
        offered = _offered(scope, path, method)
        if offered and hmac.compare_digest(offered, token):
            await _sign_in(scope, send, headers, token)
            return
        if (
            path.startswith("/api/")
            and path not in _PUBLIC_PATHS
            and not self._authorised(headers, token)
        ):
            await _send_json(send, 401, {
                "error": "auth",
                "detail": "Session expired or missing. Reopen ResumeTailor from its "
                "window, or open the link printed when the server started.",
            })
            return
        await self.app(scope, receive, send)

    async def _account_lane(self, scope, receive, send, headers, path, method) -> None:
        """Run the request as the person who signed in, or refuse it."""
        offered = _offered(scope, path, method)
        redeemed = await run_in_threadpool(account_store.redeem, offered) if offered else None
        if redeemed is not None:
            lasts = account_store.LIFETIME["browser"]
            await _sign_in(scope, send, headers, redeemed[1], max_age=int(lasts.total_seconds()))
            return
        if not path.startswith("/api/") or path in _PUBLIC_PATHS:
            await self.app(scope, receive, send)  # the page itself, which holds no data
            return
        person = await run_in_threadpool(_person, headers)
        if person is None:
            await _send_json(send, 401, {
                "error": "auth",
                "detail": "You are signed out. Open a new sign-in link to continue.",
            })
            return
        if not person.active:
            await _send_json(send, 403, {
                "error": "paused",
                "detail": "This account is paused. Ask whoever runs the server.",
            })
            return
        await run_in_threadpool(accounts.prepare, person.id)
        with accounts.acting_as(person.id):
            await self.app(scope, receive, send)

    async def _extension_lane(
        self, scope, receive, send, headers, path, allowed, any_host
    ) -> None:
        origin = headers.get("origin")
        if origin is not None:
            parts = urlsplit(origin)
            ok = parts.scheme in _EXTENSION_SCHEMES or (
                origin != "null" and (any_host or hostname(parts.netloc) in allowed)
            )
            if not ok:
                await _send_json(send, 403, {
                    "error": "origin",
                    "detail": "Only the paired browser extension may call this.",
                })
                return
        token = headers.get(extension.HEADER_NAME, "")
        if path not in _EXTENSION_OPEN and extension.verify_token(token) is None:
            await _send_json(send, 401, {
                "error": "extension_auth",
                "detail": "This browser is not paired. Pair it again from "
                "ResumeTailor Settings → Browser.",
            })
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _authorised(headers: dict[str, str], token: str) -> bool:
        offered = headers.get(HEADER_NAME, "")
        if offered and hmac.compare_digest(offered, token):
            return True
        return hmac.compare_digest(_session_cookie(headers), token)
