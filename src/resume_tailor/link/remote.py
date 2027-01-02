"""Authenticated calls from the laptop. Never show an upstream response or exception."""

from __future__ import annotations

from threading import Event
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from . import models, settings

_MESSAGES = {
    "unreachable": "We couldn’t reach your home server.",
    "refused": "Your home server refused sign-in, so check the connection code.",
    "not_a_server": "That address didn’t answer as a ResumeTailor home server.",
    "version": "Update ResumeTailor on the older device before connecting.",
    "profile": "Switch to the profile connected to your home server.",
    "other_profile": "Another profile is open on your home server. Open the one this "
    "computer is connected to there.",
    "notice": "Read and accept your home server’s notice first.",
    "copy": "Your home server didn’t take this computer’s copy.",
    "error": "We couldn’t sync with your home server.",
}


class Problem(RuntimeError):
    def __init__(self, kind: models.Problem = "error", message: str = ""):
        self.kind = kind
        #: Otherwise it is about one application, and the others still sync.
        self.ends_pass = kind != "error"
        super().__init__(message or _MESSAGES[kind])


def refusal(response: httpx.Response) -> Problem | None:
    """Why the server's gate (`web/security.py`) let a request not in; None for an answer of
    the app behind it. The body must be read."""
    try:
        said = response.json()
        error, detail = said.get("error"), said.get("detail")
    except (ValueError, AttributeError):
        error = detail = None
    if error in ("notice", "other_profile"):
        return Problem(error)
    if error == "paused" and isinstance(detail, str):
        return Problem("refused", detail[:300])
    if response.status_code == 401 or error in ("no_account", "access", "host", "origin"):
        return Problem("refused")
    return None


def _unusable(path: str) -> Problem:
    return Problem("not_a_server" if path.startswith("status") else "error")


def application_path(server_id: str) -> str:
    if not server_id.strip() or server_id in {".", ".."} or len(server_id) > 300:
        raise Problem()
    return f"applications/{quote(server_id, safe='')}"


class Remote:
    def __init__(self, connection: settings.Connection, stop: Event | None = None):
        self.stop = stop
        self.connection = connection
        #: Applications this pass could not sync; the next pass tries them again.
        self.missed: set[str] = set()
        self.client = httpx.Client(
            base_url=settings.checked_url(connection.url) + "/api/link/",
            headers=connection.headers(),
            follow_redirects=False,
            timeout=15,
        )

    def read(self, path: str, body: BaseModel | None = None) -> bytes:
        if self.stop and self.stop.is_set():
            raise Problem("unreachable")
        try:
            with self.client.stream(
                "POST" if body else "GET",
                path,
                json=body.model_dump(mode="json") if body else None,
            ) as response:
                if response.status_code in {401, 403, 409}:
                    response.read()
                    if problem := refusal(response):
                        raise problem
                if (
                    response.is_redirect
                    or response.status_code in {401, 403}
                    or "text/html" in response.headers.get("content-type", "").lower()
                ):
                    raise Problem("refused")
                if not response.is_success:
                    # A plain 500 is the server failing on this request; the others
                    # come from something in between (Cloudflare, a restart).
                    if response.status_code > 500 or (
                        response.status_code == 500 and path.startswith("status")
                    ):
                        raise Problem("unreachable")
                    raise _unusable(path)
                data = bytearray()
                for chunk in response.iter_bytes(64 * 1024):
                    if self.stop and self.stop.is_set():
                        raise Problem("unreachable")
                    if len(data) + len(chunk) > models.MAX_BUNDLE_BYTES:
                        raise Problem()
                    data.extend(chunk)
                if data[:1024].lstrip().lower().startswith((b"<!doctype html", b"<html")):
                    raise Problem("refused")
                return bytes(data)
        except httpx.HTTPError:
            raise Problem("unreachable") from None

    def request[T: BaseModel](self, path: str, model: type[T], body: BaseModel | None = None) -> T:
        try:
            value = model.model_validate_json(self.read(path, body))
        except ValidationError:
            raise _unusable(path) from None
        if not value.model_fields_set:
            raise _unusable(path)
        return value

    def accept_notice(self) -> None:
        """Only after the student read it in this app (`HomeServerSection`)."""
        try:
            answer = self.client.post("../account/accept-notice")
        except httpx.HTTPError:
            raise Problem("unreachable") from None
        if not answer.is_success:
            raise Problem("refused")

    def send_copy(self, packed: bytes) -> models.CopyTaken:
        try:
            answer = self.client.post("copy", content=packed, timeout=60,
                                      headers={"content-type": "application/zip"})
        except httpx.HTTPError:
            raise Problem("unreachable") from None
        if answer.status_code in (403, 409, 413, 422):
            raise Problem("copy", self.detail(answer))
        if not answer.is_success:
            raise Problem()
        return models.CopyTaken.model_validate_json(answer.content)

    def detail(self, answer: httpx.Response) -> str:
        """The server's own sentence, when it sent one for people to read."""
        try:
            detail = answer.json()["detail"]
        except (ValueError, KeyError, TypeError):
            return ""
        return self.safe_text(detail)[:300] if isinstance(detail, str) else ""

    def status(self, *, content: bool = False) -> models.LinkStatus:
        path = "status?content=true" if content else "status"
        status = self.request(path, models.LinkStatus)
        if "link_version" not in status.model_fields_set:
            raise Problem("not_a_server")
        if status.link_version != models.LINK_VERSION:
            raise Problem("version")
        status.workspace_label = self.safe_text(status.workspace_label)
        return status

    def safe_text(self, value: str) -> str:
        for secret in self.connection.headers().values():
            if secret:
                value = value.replace(secret, "[private]")
        return value
