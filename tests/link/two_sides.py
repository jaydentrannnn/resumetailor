"""A laptop and its home server in one process: every request crosses to the real routes.

`Both.crossing` is the laptop's HTTP transport. For one request it makes this process the
server (its own folders and role), then the laptop again. The fixtures are in `conftest.py`.
"""

from __future__ import annotations

import contextvars
import json
import os

import httpx
from fastapi.testclient import TestClient

from resume_tailor import accounts, config
from resume_tailor.apply.answers import answer_memory, profile
from resume_tailor.web.app import app
from tests.fixtures import synthetic_resume

PASSWORD = "only-on-the-laptop"


class Both:
    def __init__(self, tmp_path):
        self.roots = {
            side: {name: tmp_path / side / name.split("_")[0].lower()
                   for name in config._ROOT_NAMES}
            for side in ("laptop", "server")
        }
        self.sent: list[tuple[str, str]] = []
        self.bodies: list[bytes] = []
        self.away = False

    def be(self, side):
        config._ROOTS = self.roots[side]
        if side == "server":
            os.environ["RESUME_TAILOR_ROLE"] = "server"
        else:
            os.environ.pop("RESUME_TAILOR_ROLE", None)

    def on_server(self, work):
        """Run ``work`` as the person on the server."""
        self.be("server")
        try:
            with accounts.acting_as(self.person):
                return work()
        finally:
            self.be("laptop")

    def crossing(self, request):
        if self.away:
            raise httpx.ConnectError("no route")
        self.sent.append((request.method, request.url.path))
        self.bodies.append(request.content)
        self.be("server")
        try:
            # An empty context: the server must not see which profile the laptop has bound.
            answer = contextvars.Context().run(
                TestClient(app).request,
                request.method, request.url.raw_path.decode(), content=request.read(),
                headers={k: v for k, v in request.headers.items() if k != "host"},
            )
        finally:
            self.be("laptop")
        return httpx.Response(
            answer.status_code, content=answer.content,
            headers={"content-type": answer.headers.get("content-type", "")},
        )


def fill(who, *, answer="", first_name="", role="Engineer"):
    """Give the active profile a resume with this name, and details."""
    resume = synthetic_resume()
    resume.contact.name = who
    config.MASTER_RESUME_PATH.write_text(resume.model_dump_json(by_alias=True), encoding="utf-8")
    config.TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    (config.TEMPLATES_DIR / "main_template.docx").write_bytes(f"template of {who}".encode())
    if first_name:
        files = config.DATA_DIR / "files"
        files.mkdir(exist_ok=True)
        (files / "transcript.pdf").write_bytes(f"%PDF {who}".encode())
        profile.save_profile(profile.ApplicantProfile(
            first_name=first_name, transcript_path=str(files / "transcript.pdf"),
        ))
    if answer:
        answer_memory.remember("Why this company?", answer)


def name():
    return json.loads(config.MASTER_RESUME_PATH.read_text(encoding="utf-8"))["contact"]["name"]


def answers():
    return {a.label: a.answer for a in answer_memory.list_answers()}
