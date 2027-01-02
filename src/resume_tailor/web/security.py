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
- **Accounts** (a home server only, in place of the session token). `_visit` decides who
  is asking, and the whole request then runs as that person (`accounts.acting_as`). This
  is the only place a request gets a person; without one, no route can reach anyone's
  files. A laptop app always sends its code in ``X-RT-Token``. A browser on the private
  port has the ``rt_session`` cookie, from a one-use link (``/?t=``); on the public port
  Cloudflare has signed the person in and nothing else counts (`web/access.py`). The
  admin page answers only an admin's browser on the private port. A member who has not
  accepted the notice reaches only ``/api/account``.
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
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from starlette.concurrency import run_in_threadpool

from resume_tailor import accounts, config
from resume_tailor.accounts import store as account_store
from resume_tailor.link.settings import PROFILE_HEADER
from resume_tailor.web import access, extension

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
    "/api/components",
    "/docs", "/redoc", "/openapi.json",
)

ACCOUNT_PATH = "/api/account"
ADMIN_PATH = "/api/admin"
#: Where routes find the `Visit` of a request to a server.
VISIT_KEY = "resume_tailor.visit"

_auto_token: str | None = None


@dataclass(frozen=True)
class Visit:
    """Who a request to a server is from, and how they came in."""

    person: account_store.Person
    laptop: bool
    public: bool
    #: The browser session whose 30 days began again with this request, or "".
    renewed: str = ""

    @property
    def admin_page(self) -> bool:
        return self.person.role == "admin" and not self.laptop and not self.public


class _Refused(Exception):
    """The answer to a request nobody may make."""

    def __init__(self, status: int, error: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.error, self.detail = status, error, detail


class _SignInAgain(_Refused):
    """Cloudflare still lets this browser in, but the app no longer does: a page goes
    through Cloudflare's sign-out and back to its sign-in."""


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


def own_address(scope: dict[str, Any], headers: Mapping[str, str]) -> str:
    """The address the browser used for this request. Tailscale and Cloudflare take the
    encryption off before the app and say so in a header."""
    forwarded = headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    scheme = "https" if "https" in (scope.get("scheme"), forwarded) else "http"
    return f"{scheme}://{headers.get('host', '')}"


def _session_cookie(headers: dict[str, str]) -> str:
    """The session cookie's value, or ""."""
    cookies = SimpleCookie()
    try:
        cookies.load(headers.get("cookie", ""))
    except Exception:  # noqa: BLE001 - a malformed Cookie header is just "no cookie"
        return ""
    morsel = cookies.get(COOKIE_NAME)
    return morsel.value if morsel else ""


def _checked_note(headers: dict[str, str]) -> access.SignIn:
    """What Cloudflare says about a request on the public port, or `_Refused`."""
    try:
        found = access.check(headers.get(access.HEADER, ""))
    except (access.Unavailable, access.Misconfigured) as exc:
        raise _Refused(503, "access", "Sign-in cannot be checked right now. Try again in a "
                       "minute.") from exc
    if found is None:
        raise _Refused(403, "access", "Open the app through its own sign-in page.")
    return found


def _from_note(note: access.SignIn) -> account_store.Person:
    """The person whose email Cloudflare has just checked, or `_Refused`."""
    person = account_store.by_email(note.email) if note.email else None
    if person is None:
        raise _Refused(403, "no_account", "There is no account here for the email you signed in "
                       "with. Ask whoever runs the server.")
    ended = person.signed_out_at
    if ended and note.at <= datetime.fromisoformat(ended).timestamp():
        raise _SignInAgain(401, "auth", "You are signed out. Reload the page to sign in again.")
    account_store.saw(person.id)
    return person


def _visit(headers: dict[str, str], note: access.SignIn | None) -> Visit:
    """Who a request to a home server is from, or `_Refused`. A laptop code works only as
    the header and a browser session only as the cookie, so neither can stand in for the
    other. ``note`` is set on the public port, where a cookie means nothing."""
    code, renewed = headers.get(HEADER_NAME, ""), ""
    if code:
        person = account_store.who(code, "laptop")
    elif note is not None:
        person = _from_note(note)
    else:
        session = _session_cookie(headers)
        person, again = account_store.use(session, "browser") or (None, False)
        renewed = session if again else ""
    if person is None:
        raise _Refused(401, "auth", "You are signed out. Open a new sign-in link to continue.")
    if not person.active:
        raise _Refused(403, "paused", "This account is paused. Ask whoever runs the server.")
    return Visit(person, laptop=bool(code), public=note is not None, renewed=renewed)


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def _offered(scope: dict[str, Any], path: str, method: str) -> str:
    """The token in an opened sign-in link (``/?t=<token>``), or ""."""
    if scope["type"] != "http" or path != "/" or method != "GET":
        return ""
    query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
    return (query.get("t") or [""])[0]


def _cookie(
    scope: dict[str, Any], headers: dict[str, str], token: str, max_age: int | None
) -> bytes:
    """The session cookie. Without ``max_age`` it ends with the browser window."""
    secure = own_address(scope, headers).startswith("https:")
    return (
        f"{COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/"
        + (f"; Max-Age={max_age}" if max_age is not None else "")
        + ("; Secure" if secure else "")
    ).encode("latin-1")


def _a_month() -> int:
    return int(account_store.LIFETIME["browser"].total_seconds())


def _renewing(send: Any, cookie: bytes) -> Any:
    """``send`` that also gives the browser ``cookie``."""
    async def _send(message: Any) -> None:
        if message["type"] == "http.response.start":
            headers = [*(message.get("headers") or []), (b"set-cookie", cookie)]
            message = {**message, "headers": headers}
        await send(message)
    return _send


async def _sign_in(
    scope: dict[str, Any], send, headers: dict[str, str], token: str, max_age: int | None = None
) -> None:
    """Set the session cookie and open the app."""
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
            (b"set-cookie", _cookie(scope, headers, token, max_age)),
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


async def _send_redirect(send, location: str) -> None:
    await send({
        "type": "http.response.start",
        "status": 303,
        "headers": [
            (b"location", location.encode("latin-1")),
            (b"cache-control", b"no-store"),
            (b"content-length", b"0"),
        ],
    })
    await send({"type": "http.response.body", "body": b""})


async def _send_page(send, no: _Refused, sign_out: str) -> None:
    """A refusal somebody reads in the browser, before the app itself can load."""
    other = f'<p><a href="{sign_out}">Use another email</a></p>' if no.error == "no_account" else ""
    page = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>ResumeTailor</title>'
        '<meta name="viewport" content="width=device-width">'
        '<body style="font:16px/1.5 system-ui;margin:15vh auto;max-width:28rem;padding:0 1rem">'
        f"<h1>ResumeTailor</h1><p>{no.detail}</p>{other}"
    ).encode()
    await send({
        "type": "http.response.start",
        "status": no.status,
        "headers": [
            (b"content-type", b"text/html; charset=utf-8"),
            (b"cache-control", b"no-store"),
            (b"content-length", str(len(page)).encode()),
        ],
    })
    await send({"type": "http.response.body", "body": page})


_BROWSER_RULES = (
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
)


def _with_browser_rules(send: Any) -> Any:
    """``send`` that also tells the browser: no other site may show this page in a frame,
    guess a file's type, or learn the address it came from."""
    async def _send(message: Any) -> None:
        if message["type"] == "http.response.start":
            message = {**message, "headers": [*(message.get("headers") or []), *_BROWSER_RULES]}
        await send(message)
    return _send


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
        send = _with_browser_rules(send)
        try:
            await self._admit(scope, receive, send, headers, path, method)
        except _Refused as no:
            if path.startswith("/api/"):
                await _send_json(send, no.status, {"error": no.error, "detail": no.detail})
            elif isinstance(no, _SignInAgain):
                await _send_redirect(send, access.logout_url(headers.get("host", "")))
            else:
                await _send_page(send, no, access.logout_url(headers.get("host", "")))

    async def _admit(self, scope, receive, send, headers, path, method) -> None:
        public = access.is_public(scope)
        if public:
            note = await run_in_threadpool(_checked_note, headers)
            if not path.startswith("/api/"):
                if note.email and "text/html" in headers.get("accept", ""):
                    await run_in_threadpool(_from_note, note)  # or sign in again first
                await self.app(scope, receive, send)
                return
            visit = await run_in_threadpool(_visit, headers, note)
            await self._run_as(scope, receive, send, path, visit)
            return
        if access.public_port() is not None and access.RAY_HEADER in headers:
            raise _Refused(404, "not_here", "Not found.")  # the tunnel points at the wrong port
        offered = _offered(scope, path, method)
        redeemed = await run_in_threadpool(account_store.redeem, offered) if offered else None
        if redeemed is not None:
            await _sign_in(scope, send, headers, redeemed[1], max_age=_a_month())
            return
        if not path.startswith("/api/") or path in _PUBLIC_PATHS:
            await self.app(scope, receive, send)  # the page itself, which holds no data
            return
        visit = await run_in_threadpool(_visit, headers, None)
        if visit.renewed:
            send = _renewing(send, _cookie(scope, headers, visit.renewed, _a_month()))
        await self._run_as(scope, receive, send, path, visit)

    async def _run_as(self, scope, receive, send, path: str, visit: Visit) -> None:
        person = visit.person
        if _under(path, ADMIN_PATH) and not visit.admin_page:
            raise _Refused(404, "not_here", "Not found.")
        if person.notice_needed and not _under(path, ACCOUNT_PATH):
            raise _Refused(403, "notice", "Open the app in a browser and read the notice first.")
        await run_in_threadpool(accounts.prepare, person.id)
        with accounts.acting_as(person.id):
            wanted = _headers(scope).get(PROFILE_HEADER.lower(), "")
            if visit.laptop and wanted and wanted != config.active_workspace_id():
                raise _Refused(409, "other_profile", "Another profile is open on your home "
                               "server. Open the one this computer is connected to there.")
            await self.app({**scope, VISIT_KEY: visit}, receive, send)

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
