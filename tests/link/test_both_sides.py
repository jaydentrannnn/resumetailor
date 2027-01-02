"""Connecting a laptop to its home server, and keeping both copies in step."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from resume_tailor import config, workspace
from resume_tailor.accounts import acting
from resume_tailor.accounts import store as account_store
from resume_tailor.apply.answers import answer_memory, profile
from resume_tailor.infra import secret_store
from resume_tailor.link import client_side as laptop
from resume_tailor.link import copies, settings
from resume_tailor.web.app import app
from tests.link.two_sides import PASSWORD, answers, fill, name

# ---- The first time ----------------------------------------------------------------------


def test_only_the_laptop_has_something(both):
    fill("Mine", answer="Because of the work", first_name="Ann")
    profile.save_profile(profile.load_profile()[0].model_copy(
        update={"workday_password": PASSWORD}
    ))
    view = laptop.connect(both.code)
    assert view.linked and not view.choice and not view.backup

    def there():
        saved, _ = profile.load_profile()
        assert saved.first_name == "Ann" and not saved.workday_password
        assert Path(saved.transcript_path).read_bytes() == b"%PDF Mine"
        assert saved.transcript_path.startswith(str(config.DATA_DIR))
        return name(), answers()

    assert both.on_server(there) == ("Mine", {"Why this company?": "Because of the work"})
    assert profile.load_profile()[0].workday_password == PASSWORD
    for path in both.roots["server"]["DATA_ROOT"].rglob("*"):
        assert not path.is_file() or PASSWORD.encode() not in path.read_bytes()


def test_only_the_server_has_something(both):
    both.on_server(lambda: fill("Theirs", answer="There", first_name="Ann"))
    view = laptop.connect(both.code)
    assert view.linked and not view.backup
    saved, _ = profile.load_profile()
    assert name() == "Theirs" and answers() == {"Why this company?": "There"}
    assert Path(saved.transcript_path).read_bytes() == b"%PDF Theirs"
    assert (config.TEMPLATES_DIR / "main_template.docx").read_bytes() == b"template of Theirs"


@pytest.mark.parametrize("keep", ["here", "server"])
def test_both_have_something(both, keep):
    """The app asks, changes nothing before the answer, and saves the other copy."""
    fill("Mine", answer="Here", first_name="Ann")
    both.on_server(lambda: fill("Theirs", answer="There", first_name="Anna"))
    view = laptop.connect(both.code)
    assert not view.linked and not settings.load()
    assert (view.choice.here.name, view.choice.server.name) == ("Mine", "Theirs")
    assert name() == "Mine" and both.on_server(name) == "Theirs"

    view = laptop.connect(both.code, keep)
    assert view.linked and view.backup_on == ("server" if keep == "here" else "here")
    kept, other = ("Mine", "Theirs") if keep == "here" else ("Theirs", "Mine")
    assert name() == kept and both.on_server(name) == kept
    assert list(answers().values()) == ["Here" if keep == "here" else "There"]

    def backup():
        entry = next(e for e in workspace.list_workspaces() if e.label == view.backup)
        assert not entry.is_active
        workspace.activate(entry.id)
        saved, _ = profile.load_profile()
        assert Path(saved.transcript_path).read_bytes() == f"%PDF {other}".encode()
        assert saved.transcript_path.startswith(str(config.DATA_DIR))
        return name(), list(answers().values())

    found = both.on_server(backup) if keep == "here" else backup()
    assert found == (other, ["There" if keep == "here" else "Here"])


def test_the_same_content_on_both_sides_asks_nothing(both):
    fill("Same")
    both.on_server(lambda: fill("Same"))
    view = laptop.connect(both.code)
    assert view.linked and not view.backup


def test_a_first_copy_that_fails_leaves_the_laptop_unconnected(both, monkeypatch):
    fill("Mine")
    both.on_server(lambda: fill("Theirs"))
    monkeypatch.setattr(copies, "unpack", lambda *_: (_ for _ in ()).throw(copies.BadCopy("x")))
    with pytest.raises(laptop.Problem):
        laptop.connect(both.code, "server")
    assert name() == "Mine" and not settings.load()


def test_a_change_of_server_that_fails_and_cannot_be_undone_connects_to_neither(
    connected, monkeypatch
):
    """Otherwise the next sync takes the new server's copy without having asked."""
    monkeypatch.setattr(copies, "unpack", lambda *_: (_ for _ in ()).throw(copies.BadCopy("x")))
    real, saved = settings.save, []

    def save(connection):
        if saved:
            raise secret_store.SecretStoreError("locked")
        saved.append(connection)
        real(connection)

    monkeypatch.setattr(settings, "save", save)
    fill("Mine")
    with pytest.raises((laptop.Problem, secret_store.SecretStoreError)):
        laptop.connect(connected.code, "server")
    assert saved and name() == "Mine" and not settings.load()


def test_a_connection_that_cannot_be_saved_says_so(both, monkeypatch):
    def refuse(*_args):
        raise secret_store.SecretStoreError("keychain write failed: tok-secret")

    monkeypatch.setattr(secret_store, "set", refuse)
    with TestClient(app, base_url="http://127.0.0.1") as page:
        said = page.post("/api/home-server/connect", json={"code": both.code})
    assert said.status_code == 409 and "save the connection" in said.json()["detail"]
    assert "tok-secret" not in said.text and not settings.load()


# ---- While connected ---------------------------------------------------------------------


def test_a_change_on_the_server_reaches_the_laptop(connected):
    assert not laptop.sync_once().problem
    assert ("POST", "/api/link/copy/files") not in connected.sent  # nothing changed

    def change():
        fill("New name", answer="A better answer")
        (config.DATA_DIR / "files" / "transcript.pdf").unlink()

    connected.on_server(change)
    assert not laptop.sync_once().problem
    assert name() == "New name" and answers() == {"Why this company?": "A better answer"}
    assert not (config.DATA_DIR / "files" / "transcript.pdf").exists()


def test_what_a_fill_learned_reaches_the_server_first(connected):
    answer_memory.remember("Which team interests you?", "The data team")
    saved, _ = profile.load_profile()
    profile.save_profile(saved.model_copy(update={"city": "Irvine", "workday_password": PASSWORD}))

    def edit():
        mine, _ = profile.load_profile()
        profile.save_profile(mine.model_copy(update={"state": "California"}))

    connected.on_server(edit)
    assert not laptop.sync_once().problem

    def there():
        mine, _ = profile.load_profile()
        assert not mine.workday_password
        return mine.city, mine.state, answers()["Which team interests you?"]

    assert connected.on_server(there) == ("Irvine", "California", "The data team")
    here, _ = profile.load_profile()
    assert (here.city, here.state, here.workday_password) == ("Irvine", "California", PASSWORD)


def test_a_detail_the_server_already_has_is_not_replaced(connected):
    saved, _ = profile.load_profile()
    profile.save_profile(saved.model_copy(update={"city": "Irvine"}))

    def edit():
        mine, _ = profile.load_profile()
        profile.save_profile(mine.model_copy(update={"city": "Seattle"}))

    connected.on_server(edit)
    laptop.sync_once()
    assert profile.load_profile()[0].city == "Seattle" == connected.on_server(
        lambda: profile.load_profile()[0].city
    )


def test_settings_about_this_computer_stay(connected):
    def save(**apply):
        workspace.save_settings({"pages": apply.pop("pages"), "apply": apply})

    save(pages=1, browser="edge", enabled=False, auto_submit_enabled=False, weekly_goal=5)
    connected.on_server(lambda: save(
        pages=2, browser="chrome", enabled=True, auto_submit_enabled=True, weekly_goal=20
    ))
    laptop.sync_once()
    here = workspace.load_settings()["defaults"]
    assert here["pages"] == 2 and here["apply"] == {
        "browser": "edge", "enabled": False, "auto_submit_enabled": False, "weekly_goal": 20,
    }


def test_another_open_profile_on_the_server_stops_everything(connected):
    def switch():
        entry = workspace.create("Other")
        workspace.activate(entry.id)

    connected.on_server(switch)
    assert laptop.sync_once().problem == "other_profile"
    assert name() == "Theirs"


def test_disconnecting_takes_the_latest_copy_and_keeps_it(connected):
    connected.on_server(lambda: fill("Last change"))
    assert not laptop.disconnect().linked
    assert name() == "Last change" and not settings.load()
    connected.away = True
    assert laptop.sync_once() == laptop.State()


def test_disconnecting_while_the_server_is_away(connected):
    connected.away = True
    assert not laptop.disconnect().linked
    assert name() == "Theirs"


def test_a_member_reads_the_notice_first(both):
    member = None

    def add():
        nonlocal member
        member = account_store.add_person("Ben", "member", email="ben@example.com")
        return account_store.issue(member.id, "laptop")

    code = settings.make_code(
        settings.Connection("https://home.example", both.on_server(add))
    )
    view = laptop.connect(code)
    assert view.notice_needed and not view.linked and not settings.load()
    assert laptop.connect(code, accept_notice=True).linked
    acting.forget(member.id)
