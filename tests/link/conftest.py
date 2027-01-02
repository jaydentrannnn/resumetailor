"""`both`: a laptop and a home server; `connected`: the same two, linked."""

from __future__ import annotations

import os
from dataclasses import replace

import httpx
import pytest

from resume_tailor import config, workspace
from resume_tailor.accounts import acting
from resume_tailor.accounts import store as account_store
from resume_tailor.link import client_side as laptop
from resume_tailor.link import server_ai, settings
from resume_tailor.web import forward, skill_refresh
from tests.conftest import REAL_BOOTSTRAP
from tests.link.two_sides import Both, fill


@pytest.fixture
def both(tmp_path, monkeypatch):
    monkeypatch.undo()  # the one-profile paths every other test uses
    test = Both(tmp_path)
    monkeypatch.setattr(config, "_ROOTS", test.roots["laptop"])
    monkeypatch.setattr(config, "_DEFAULT", replace(config._DEFAULT))
    monkeypatch.setenv("RESUME_TAILOR_SECRETS_BACKEND", "file")
    monkeypatch.setattr(workspace, "bootstrap", REAL_BOOTSTRAP)
    monkeypatch.setattr(skill_refresh, "schedule", lambda resume: None)  # it asks a model
    real = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(test.crossing), **kw)
    )
    real_async = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_async(
        transport=httpx.MockTransport(test.crossing), **kw
    ))
    forward.reachable()
    monkeypatch.setattr(laptop, "_state", laptop.State())
    monkeypatch.setattr(server_ai, "_offered", None)
    test.be("server")
    test.person = account_store.add_person("Ann", "admin").id
    test.code = settings.make_code(settings.Connection(
        "https://home.example", account_store.issue(test.person, "laptop")
    ))
    test.be("laptop")
    workspace.bootstrap()
    yield test
    acting.forget(test.person)
    os.environ.pop("RESUME_TAILOR_ROLE", None)


@pytest.fixture
def connected(both):
    both.on_server(lambda: fill("Theirs", answer="There", first_name="Ann"))
    assert laptop.connect(both.code).linked
    both.sent.clear()
    return both
