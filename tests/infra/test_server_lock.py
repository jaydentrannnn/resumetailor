"""`server_lock.claim`: one server per data folder, freed even when it is killed."""

from __future__ import annotations

import os
import subprocess
import sys

from fastapi.testclient import TestClient

from resume_tailor import config
from resume_tailor.infra import server_lock

CLAIM = server_lock.claim  # before the suite's fixture replaces it

_OTHER = """
import sys
from resume_tailor.infra import server_lock
print(server_lock.claim(), flush=True)
sys.stdin.read()
"""


def _other_server(data) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", _OTHER],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env={**os.environ, "RESUME_TAILOR_DATA_DIR": str(data), "PYTHONPATH": os.pathsep.join(sys.path)},
    )


def test_a_second_server_gets_no_claim_until_the_first_is_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server_lock, "_held", None)
    first = _other_server(tmp_path)
    try:
        assert first.stdout.readline().strip() == "True"
        assert CLAIM() is False
    finally:
        first.kill()
        first.communicate(timeout=10)
    assert CLAIM() is True
    assert CLAIM() is True  # its own lock is no obstacle
    server_lock._held.close()


def test_startup_leaves_the_running_servers_work_alone(monkeypatch):
    from resume_tailor.web import app as web_app

    touched = []
    monkeypatch.setattr(server_lock, "claim", lambda: False)
    monkeypatch.setattr(web_app, "_restore_tailoring", lambda: touched.append("jobs"))
    monkeypatch.setattr(web_app, "_resume_prepare", lambda: touched.append("prepare"))
    with TestClient(web_app.app):
        pass
    assert touched == []
