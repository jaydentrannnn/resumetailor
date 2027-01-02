"""The laptop's saved connection to a home server and its one-line setup code."""

from __future__ import annotations

import json

import pytest

from resume_tailor import config
from resume_tailor.infra import secret_store
from resume_tailor.link import settings

TOKEN = "tok-very-secret"


@pytest.fixture
def connection(monkeypatch):
    monkeypatch.setattr(config, "active_workspace_id", lambda: "mine")
    return settings.Connection(
        "https://jobs.example.com", TOKEN, "id.access", "access-secret", workspace_id="mine"
    )


def secrets():
    """Every saved secret of a connection, as the store holds it."""
    return [v for k, v in secret_store.backend().values.items() if k.startswith("server_link:")]


def refuse(*_args, **_kwargs):
    raise secret_store.SecretStoreError("locked")


def no_room(*_args, **_kwargs):
    raise OSError("disk full")


def test_a_code_gives_back_the_same_connection(connection):
    read = settings.read_code(settings.make_code(connection))
    assert (read.url, read.token, read.access_id, read.access_secret) == (
        connection.url, TOKEN, "id.access", "access-secret"
    )


def test_a_code_survives_being_wrapped_over_lines(connection):
    code = settings.make_code(connection)
    assert settings.read_code(f"  {code[:40]}\n{code[40:]} \n").token == TOKEN


@pytest.mark.parametrize("code", [
    "", "hello", "rtlink1.", "rtlink1.!!!", "rtlink1.bm90IGpzb24",
    "rtlink2.eyJ1IjoiaHR0cHM6Ly9hLmIiLCJ0IjoieCJ9",
])
def test_a_broken_code_is_refused(code):
    with pytest.raises(settings.LinkError, match="connection code"):
        settings.read_code(code)


def test_a_cut_off_code_is_refused(connection):
    with pytest.raises(settings.LinkError):
        settings.read_code(settings.make_code(connection)[:-20])


def test_a_secret_that_could_split_a_header_is_refused():
    code = settings.make_code(settings.Connection("https://a.example", "x\r\nEvil: 1"))
    with pytest.raises(settings.LinkError):
        settings.read_code(code)


@pytest.mark.parametrize("url", [
    "https://jobs.example.com", "http://127.0.0.1:8000", "http://localhost:8000",
    "http://100.101.102.103:8000", "http://home.tail1234.ts.net", "https://192.168.1.5",
])
def test_addresses_that_keep_the_token_private_are_allowed(url):
    assert settings.checked_url(url + "/") == url


@pytest.mark.parametrize("url", [
    "http://jobs.example.com", "http://192.168.1.5:8000", "ftp://a.example", "jobs.example.com",
    "https://user:pw@a.example", "https://a.example/app", "https://a.example?x=1", "",
])
def test_other_addresses_are_refused(url):
    with pytest.raises(settings.LinkError):
        settings.checked_url(url)


def test_saving_keeps_every_secret_out_of_the_file(connection):
    settings.save(connection)
    saved = json.loads(settings._path().read_text(encoding="utf-8"))
    assert saved.pop("key") not in (TOKEN, "")
    assert saved == {"url": connection.url, "workspace_id": "mine", "server_workspace_id": ""}
    assert settings.load() == connection
    assert TOKEN not in repr(connection) and "access-secret" not in repr(connection)


def test_forgetting_removes_the_secrets_too(connection):
    settings.save(connection)
    settings.forget()
    assert settings.load() is None
    assert not secrets()


def test_only_the_profile_it_was_made_for_is_linked(connection, monkeypatch):
    settings.save(connection)
    assert settings.linked()
    monkeypatch.setattr(config, "active_workspace_id", lambda: "other")
    assert not settings.linked()


def test_a_server_is_never_linked_to_another(connection, monkeypatch):
    settings.save(connection)
    with monkeypatch.context() as m:
        m.setenv("RESUME_TAILOR_ROLE", "server")
        assert config.is_server() and not settings.linked()


def test_replacing_a_connection_drops_old_access_keys(connection):
    settings.save(connection)
    settings.save(settings.Connection("http://127.0.0.1:8000", "new", workspace_id="mine"))
    assert settings.load().headers() == {"X-RT-Token": "new"}
    assert len(secrets()) == 1 and TOKEN not in secrets()[0]


@pytest.mark.parametrize("broken", [
    (secret_store, "set", refuse), (settings.atomic, "write_text", no_room),
])
def test_a_failed_change_never_sends_the_new_token_to_the_old_server(
    connection, monkeypatch, broken
):
    settings.save(connection)
    new = settings.Connection("https://new.example", "new", workspace_id="mine")
    with monkeypatch.context() as m, pytest.raises((secret_store.SecretStoreError, OSError)):
        m.setattr(*broken)
        settings.save(new)
    settings._read_last = None  # the app started again
    assert settings.load() == connection and len(secrets()) == 1


def test_a_stop_in_the_middle_of_a_change_leaves_the_old_connection(connection, monkeypatch):
    """The new secret is saved, and then the computer goes off."""
    settings.save(connection)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(settings.atomic, "write_text", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
        m.setattr(secret_store, "delete", refuse)
        settings.save(settings.Connection("https://new.example", "new", workspace_id="mine"))
    settings._read_last = None
    assert settings.load() == connection


def test_an_older_copy_of_the_file_gets_no_newer_token(connection):
    settings.save(connection)
    older = settings._path().read_text(encoding="utf-8")
    settings.save(settings.Connection("https://new.example", "new", workspace_id="mine"))
    settings._path().write_text(older, encoding="utf-8")
    settings._read_last = None
    assert settings.load() is None
