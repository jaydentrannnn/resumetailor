"""While this computer is connected to a home server, its pages work with the server's copy.

The page keeps asking its own app. For the resume, template, profile, settings and tailoring
routes, this middleware asks the server instead and passes the answer on (`_RULES`, in
`forward_rules`). Everything about this computer stays here: filling, the browser, the
Tracker, its files and looks. The Workday password is taken out before anything leaves.

When the server cannot be reached or refuses this computer, reading shows the last copy
here and changing says why it is not possible: a change made only here would be lost at the
next sync. A server or an app without a connection passes straight through.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response, StreamingResponse

from resume_tailor import config
from resume_tailor.link import client_side, settings
from resume_tailor.link.remote import Problem, refusal

#: After a failed connection, other requests do not wait for the next one this long.
_DOWN_S = 15.0
#: Cloudflare ends a request at 100 seconds; over Tailscale a long import may take longer.
_TIMEOUT = httpx.Timeout(330, connect=5)
_SENT = frozenset({"accept", "content-type", "if-none-match", "range", "last-event-id"})
_PASSED_ON = frozenset({
    "cache-control", "content-disposition", "content-length", "content-range", "content-type",
    "etag", "last-modified", "accept-ranges",
})

_down_until = 0.0
#: One client per event loop (a server has one; each test makes its own).
_client: tuple[asyncio.AbstractEventLoop, httpx.AsyncClient] | None = None


def _http() -> httpx.AsyncClient:
    global _client
    loop = asyncio.get_running_loop()
    if _client is None or _client[0] is not loop:
        _client = (loop, httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False))
    return _client[1]


def reachable() -> None:
    """Try the server again at once (it was just connected, or somebody pressed Sync)."""
    global _down_until
    _down_until = 0.0


class Call:
    """One request of a page, which the server or this app can answer."""

    def __init__(self, app: Any, scope: dict[str, Any], receive: Any,
                 connection: settings.Connection) -> None:
        self.app, self.scope, self._receive = app, scope, receive
        self.connection = connection
        self.method: str = scope["method"]
        #: Without ``/api/``, as the browser wrote it (still percent-encoded).
        raw = scope.get("raw_path") or scope["path"].encode()
        self.path: str = raw.decode("latin-1").split("?")[0].removeprefix("/api/")
        self.body = b""

    @property
    def reads(self) -> bool:
        return self.method in ("GET", "HEAD")

    async def read_body(self) -> None:
        parts = []
        while True:
            message = await self._receive()
            if message["type"] != "http.request":
                raise asyncio.CancelledError  # the page is gone
            parts.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        self.body = b"".join(parts)

    # ---- The server ----------------------------------------------------------------------

    async def there(
        self, path: str | None = None, *, method: str | None = None, body: bytes | None = None
    ) -> httpx.Response:
        """The server's answer, its body not read yet. `Problem` when it gave none."""
        global _down_until
        if time.monotonic() < _down_until:
            raise Problem("unreachable")
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in self.scope["headers"]
        }
        sent = {name: headers[name] for name in _SENT & headers.keys()}
        query = self.scope.get("query_string", b"").decode("latin-1") if path is None else ""
        url = f"{self.connection.url}/api/{self.path if path is None else path}"
        request = _http().build_request(
            method or self.method, f"{url}?{query}" if query else url,
            content=(self.body if body is None else body) or None,
            headers=sent | {"accept-encoding": "identity"} | self.connection.headers(),
        )
        try:
            answer = await _http().send(request, stream=True)
        except httpx.HTTPError:
            _down_until = time.monotonic() + _DOWN_S
            raise Problem("unreachable") from None
        if problem := await _refused(answer):
            await answer.aclose()
            raise problem
        return answer

    async def there_json(self, path: str | None = None, **how: Any) -> tuple[int, Any]:
        answer = await self.there(path, **how)
        try:
            await answer.aread()
            return answer.status_code, answer.json()
        except (httpx.HTTPError, ValueError):
            raise Problem("unreachable") from None
        finally:
            await answer.aclose()

    # ---- This computer -------------------------------------------------------------------

    async def here(self, send: Any) -> None:
        """Let this app answer, with the body the page sent."""
        sent = False

        async def receive() -> Any:
            nonlocal sent
            if sent:
                return await self._receive()
            sent = True
            return {"type": "http.request", "body": self.body, "more_body": False}

        await self.app(self.scope, receive, send)

    async def here_json(
        self, path: str, *, method: str = "GET", body: Any = None
    ) -> tuple[int, Any]:
        """This app's own answer to another of its routes."""
        raw = json.dumps(body).encode() if body is not None else b""
        scope = {
            **self.scope, "method": method, "path": f"/api/{path}",
            "raw_path": f"/api/{path}".encode(), "query_string": b"",
            "headers": [(b"content-type", b"application/json"),
                        (b"content-length", str(len(raw)).encode())],
        }
        status, parts = 500, []

        async def receive() -> Any:
            return {"type": "http.request", "body": raw, "more_body": False}

        async def send(message: Any) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            else:
                parts.append(message.get("body", b""))

        await self.app(scope, receive, send)
        return status, json.loads(b"".join(parts) or b"null")


async def _refused(answer: httpx.Response) -> Problem | None:
    """Why this is not the app's own answer: a sign-in page, a closed account, an outage."""
    html = "text/html" in answer.headers.get("content-type", "").lower()
    if answer.is_redirect or html or answer.status_code in (502, 503, 504) or (
        answer.status_code > 504
    ):
        return Problem("refused" if answer.status_code < 500 else "unreachable")
    if answer.status_code in (401, 403, 409):
        await answer.aread()
        return refusal(answer)
    return None


def passed_on(answer: httpx.Response) -> Response:
    """The server's answer as this app's, streamed."""
    headers = {k: v for k, v in answer.headers.items() if k.lower() in _PASSED_ON}
    if "content-encoding" in answer.headers:
        headers.pop("content-length", None)  # it counts the packed bytes

    async def body() -> AsyncIterator[bytes]:
        try:
            async for chunk in answer.aiter_bytes():
                yield chunk
        except httpx.HTTPError:
            return  # cut off: the browser sees a short answer and asks again

    return StreamingResponse(
        body(), status_code=answer.status_code, headers=headers,
        background=BackgroundTask(answer.aclose),
    )


def said_no(problem: Problem) -> JSONResponse:
    return JSONResponse({"error": "home_server", "detail": str(problem)}, status_code=503)


class ForwardMiddleware:
    """Innermost: the request has passed this app's own gate and size limit."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if (
            scope["type"] != "http" or config.is_server()
            or not str(scope.get("path", "")).startswith("/api/")
            or (connection := settings.active()) is None
        ):
            await self.app(scope, receive, send)
            return
        from resume_tailor.web import forward_rules  # the rules use this module's `Call`

        call = Call(self.app, scope, receive, connection)
        rule = forward_rules.find(call.method, call.path)
        if rule is None:
            await self.app(scope, receive, send)
            return
        await call.read_body()
        try:
            answer = await rule(call)
        except Problem as problem:
            await run_in_threadpool(client_side.noticed, problem)
            answer = said_no(problem)
        if answer is None:
            await call.here(send)
        else:
            await answer(scope, receive, send)
