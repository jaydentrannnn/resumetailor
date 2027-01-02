"""The account list: who a token belongs to, and how long it works."""

from datetime import UTC, datetime, timedelta

import pytest

from resume_tailor import config
from resume_tailor.accounts import __main__ as command
from resume_tailor.accounts import fence, store
from resume_tailor.link import settings as link_settings


@pytest.fixture
def bob(on_server):
    return store.add_person("Bob")


def test_a_token_works_only_where_it_was_made_for(bob):
    for kind in ("browser", "laptop", "signin"):
        token = store.issue(bob.id, kind)
        assert [k for k in ("browser", "laptop", "signin") if store.who(token, k)] == [kind]
    assert store.who("", "browser") is None and store.who("0" * 64, "laptop") is None


def test_the_file_holds_no_token(bob):
    tokens = [store.issue(bob.id, kind) for kind in ("browser", "laptop", "signin")]
    with fence.accounts_open():  # another test may have switched the check on
        raw = b"".join(p.read_bytes() for p in store.path().parent.glob("accounts.db*"))
    assert b"Bob" in raw and not any(token.encode() in raw for token in tokens)


def test_a_sign_in_link_works_once(bob):
    link = store.issue(bob.id, "signin")
    person, session = store.redeem(link)
    assert person == bob and store.who(session, "browser") == bob
    assert store.redeem(link) is None and store.redeem(session) is None


def test_a_paused_person_cannot_use_a_link(bob):
    link = store.issue(bob.id, "signin")
    store.set_status(bob.id, "paused")
    assert store.redeem(link) is None


def test_a_new_laptop_code_ends_the_old_one(bob, on_server):
    old, new = store.issue(bob.id, "laptop"), store.issue(bob.id, "laptop")
    assert store.who(old, "laptop") is None and store.who(new, "laptop") == bob
    assert store.who(on_server.headers["X-RT-Token"], "laptop").name == "Ann"  # hers stays


def test_browsers_expire_unused_and_laptops_do_not(bob, monkeypatch):
    browser, laptop = store.issue(bob.id, "browser"), store.issue(bob.id, "laptop")
    start = datetime.now(UTC)
    for days, works in ((20, True), (45, True), (90, False)):  # day 20 and 45 renew it
        monkeypatch.setattr(store, "_now", lambda days=days: start + timedelta(days=days))
        assert bool(store.who(browser, "browser")) is works, days
    assert store.who(laptop, "laptop") == bob


def test_signing_out_is_for_one_person(bob, on_server):
    session = store.issue(bob.id, "browser")
    store.issue(bob.id, "laptop")
    assert store.sign_out(bob.id, "browser") == 1 and store.who(session, "browser") is None
    assert store.sign_out(bob.id) == 1
    assert store.who(on_server.headers["X-RT-Token"], "laptop")


def test_names_are_unique_whatever_their_case(bob):
    with pytest.raises(store.AccountError):
        store.add_person(" BOB ")
    with pytest.raises(store.AccountError):
        store.add_person("  ")
    assert store.find("bob") == store.find(bob.id) == bob


# --- The command on the server's own terminal --------------------------------------------


def test_the_command_manages_an_account(on_server, capsys):
    def run(*args):
        code = command.main(list(args))
        return code, capsys.readouterr()

    assert run("add", "Cy", "--email", "Cy@Example.com")[0] == 0
    cy = store.find("cy")
    assert cy == store.by_email("cy@example.com")
    assert run("id", "Cy")[1].out.strip() == cy.id
    link = run("link", "Cy", "https://a.example/")[1].out.strip()
    assert link.startswith("https://a.example/?t=") and store.redeem(link.split("t=")[1])
    code = link_settings.read_code(run("code", "Cy", "https://a.example")[1].out)
    assert store.who(code.token, "laptop") == cy and code.url == "https://a.example"
    assert run("pause", "Cy")[0] == 0 and not store.get(cy.id).active
    listed = run("list")[1].out
    assert "Cy  (member, paused)  browsers: 1, laptop: yes" in listed and code.token not in listed
    assert run("resume", "Cy")[0] == 0 and store.get(cy.id).active
    assert run("sign-out", "Cy")[0] == 0 and store.who(code.token, "laptop") is None
    assert run("link", "Cy", "http://a.example")[0] == 1  # readable on the way
    assert run("pause", "nobody")[0] == 1
    assert run("run", "Cy", "os")[0] == 1


def test_a_code_for_the_public_address_opens_cloudflare_too(bob, capsys, monkeypatch):
    for name, value in {"PUBLIC_ADDRESS": "https://public.test", "ACCESS_CLIENT_ID": "id",
                        "ACCESS_CLIENT_SECRET": "secret"}.items():
        monkeypatch.setenv(f"RESUME_TAILOR_{name}", value)
    for address, wanted in (("https://public.test/", ("id", "secret")),
                            ("https://home.ts.net", ("", ""))):
        assert command.main(["code", "Bob", address]) == 0
        code = link_settings.read_code(capsys.readouterr().out)
        assert (code.access_id, code.access_secret) == wanted


def test_a_module_runs_as_the_person_named(on_server, bob, capsys):
    from resume_tailor import workspace

    seen = []
    with pytest.MonkeyPatch.context() as m:
        m.setattr(workspace, "list_workspaces", lambda: seen.append(config.current_person()) or [])
        assert command.main(["run", "Bob", "resume_tailor.content.stored_paths"]) == 0
    assert seen == [bob.id]


def test_a_desktop_has_no_accounts(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(config._ROOTS, "DATA_ROOT", tmp_path / "data")
    assert command.main(["add", "Ann"]) == 1
    assert not (tmp_path / "data").exists()
