"""What `tests/conftest.py` promises: no test, and no thread a test leaves running, changes
another test or a developer's own files."""

from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from resume_tailor import config
from resume_tailor.web.app import app


def test_no_test_can_reach_the_checkouts_own_folders():
    """Every root moves before `config` is imported, so a late thread is covered too."""
    for name, folder in config._ROOTS.items():
        assert not folder.is_relative_to(config.PROJECT_ROOT), name


def test_a_stopped_app_leaves_no_loop_behind():
    """A late one once made the real `default` profile active for every later test."""
    with TestClient(app):
        pass
    left = {thread.name for thread in threading.enumerate()}
    assert not left & {"housekeeping", "apply-scheduler", "mail-sync"}
