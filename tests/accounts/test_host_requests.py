import json
from datetime import UTC, datetime

import pytest

from resume_tailor.accounts import host, store
from resume_tailor.web.admin_schemas import HostStatus


@pytest.fixture
def mailbox(on_server, monkeypatch, tmp_path):
    monkeypatch.setattr(host, "_REPORT", tmp_path / "status.json")
    monkeypatch.setattr(host, "_SLOT", tmp_path / "task")
    return host._REPORT, host._SLOT


def test_request_and_report(mailbox):
    report, slot = mailbox
    assert host.status() == HostStatus()
    report.write_text('{"disk_free_gb": 8.1, "can_roll_back": true}')
    waiting = host.ask("backup")
    assert slot.read_bytes() == b"backup"
    assert waiting.can_roll_back and waiting.disk_free_gb == 8.1
    assert waiting.task.state == "asked" and waiting.task.action == "backup"
    with pytest.raises(ValueError, match="progress"):
        host.ask("update")
    slot.unlink()
    task = waiting.task.model_dump()
    task.update(state="done", finished_at=datetime.now(UTC).isoformat())
    report.write_text(json.dumps({"task": task}))
    with pytest.raises(ValueError, match="five minutes"):
        host.ask("rollback")
    assert not slot.exists()


def test_a_damaged_database_is_named(mailbox, on_server):
    mailbox[0].write_text(json.dumps({"damaged_accounts": [on_server.id, "0" * 16]}))
    status = host.status()
    assert status.backup_error == f"Backed up, but a database is damaged: {store.get(on_server.id).name}."
    assert "damaged_accounts" not in status.model_dump()
    mailbox[0].write_text(json.dumps({"damaged_accounts": [on_server.id], "backup_error": "Full."}))
    assert host.status().backup_error == "Full."


def test_broken_mailbox(mailbox):
    report, slot = mailbox
    for raw in (b"not JSON", b"[]" * 5000, b'{"task":true}'):
        report.write_bytes(raw)
        slot.write_bytes(b"backup\n")
        assert host.status() == HostStatus()
    with pytest.raises(ValueError):
        host.ask("backup\n")
    slot.unlink()
    slot.mkdir()
    with pytest.raises(ValueError, match="unavailable"):
        host.ask("backup")
    assert host.status() == HostStatus()


def test_desktop_does_not_use_host(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "_SLOT", tmp_path / "task")
    with pytest.raises(ValueError):
        host.ask("backup")
    assert not host._SLOT.exists()
