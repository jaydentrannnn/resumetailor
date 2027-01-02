"""Nobody's data without a person, and never another person's."""

import os
import shutil
import threading
from pathlib import Path

import pytest

from resume_tailor import accounts, config
from resume_tailor.accounts import fence, store
from resume_tailor.infra import secret_store
from resume_tailor.infra.per_person import PerPerson, PersonDict, PersonLock, PersonSet


@pytest.fixture
def bob(on_server):
    return store.add_person("Bob").id


def _nobody(fn):
    """What ``fn`` does on a thread that was given no person."""
    caught = []

    def run():
        try:
            caught.append(fn())
        except Exception as exc:  # noqa: BLE001 - handed to the test
            caught.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(10)
    return caught[0]


@pytest.mark.parametrize("name", [
    *config._ROOT_NAMES, "MASTER_RESUME_PATH", "OUTPUT_DIR", "APPLICATIONS_PATH", "SETTINGS_PATH",
    "TAG_ALIASES", "CHARS_PER_LINE", "_ACTIVE_WORKSPACE_ID",
])
def test_nothing_is_readable_without_a_person(on_server, name):
    getattr(config, name)
    assert isinstance(_nobody(lambda: getattr(config, name)), config.NoPerson)


def test_everyone_gets_their_own_folders(on_server, bob):
    mine = {name: getattr(config, name) for name in (*config._ROOT_NAMES, *config._PATH_NAMES)}
    with accounts.acting_as(bob):
        theirs = {name: getattr(config, name) for name in mine}
    for name, path in mine.items():
        assert on_server.id in Path(path).parts and bob in Path(theirs[name]).parts, name
        assert bob not in Path(path).parts


def test_a_thread_carries_its_person_only_when_told(on_server):
    assert _nobody(config.carry_person(config.current_person)) == on_server.id
    assert isinstance(_nobody(config.current_person), config.NoPerson)


def test_settings_changed_for_one_are_not_the_others(on_server, bob):
    config.set_vocabulary({"js": "mine"}, {})
    config.resolve("ollama", overrides={})
    with accounts.acting_as(bob):
        assert config.TAG_ALIASES.get("js") != "mine"
        with pytest.raises(config.NoPerson), config.use_context(mine := config.RunContext(
            None, {}, {}, (), person=on_server.id,
        )):
            pass
    with config.use_context(mine):
        pass


@pytest.mark.parametrize("name", ["", "..", "../x", "ABC", "0" * 15, "0" * 16 + "/..", "a\x00"])
def test_only_an_account_id_can_be_bound(on_server, name):
    with pytest.raises(config.NoPerson), accounts.acting_as(name):
        pass
    with pytest.raises(config.NoPerson), accounts.acting_as(None):
        pass


def test_one_failure_does_not_stop_the_others(on_server, bob, caplog):
    done = []

    def step():
        done.append(config.current_person())
        if len(done) == 1:
            raise RuntimeError("broken for the first")

    accounts.each_person(step, "the test step")
    assert done == [on_server.id, bob] and "the test step failed" in caplog.text
    store.set_status(bob, "paused")
    assert accounts.everyone() == [on_server.id]


def test_a_desktop_has_one_user_and_no_binding():
    done = []
    accounts.each_person(lambda: done.append(config.person_or_none()), "step")
    with accounts.acting_as(None):
        assert done == [None] and config.base_root("DATA_ROOT") == config.DATA_ROOT
    assert config.shared_dir() == config.DATA_ROOT and config.own_path("/anywhere")


# --- State that lives in memory ----------------------------------------------------------


def test_state_in_memory_is_kept_apart(on_server, bob):
    items, members, lock, own = PersonDict(), PersonSet(), PersonLock(), PerPerson(list)
    items["a"] = 1
    members.add("a")
    own.get().append(1)
    with lock, accounts.acting_as(bob):
        assert not items and not members and not own.get()
        assert not lock.locked() and lock.acquire(blocking=False)
        lock.release()
        items["a"] = 2
        members.discard("a")
    assert dict(items) == {"a": 1} and set(members) == {"a"} and not lock.locked()
    assert isinstance(_nobody(lambda: len(items)), config.NoPerson)


def test_state_in_memory_is_one_thing_on_a_desktop():
    items = PersonDict(lambda: {"first": 0})
    items["a"] = 1
    assert _nobody(lambda: dict(items)) == {"first": 0, "a": 1}


def test_keys_are_kept_apart_and_never_the_servers_own(on_server, bob, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "the-owners")
    assert config.credential("GEMINI_API_KEY") == ""
    secret_store.set("api_key:GEMINI_API_KEY", "anns")
    assert config.credential("GEMINI_API_KEY") == "anns"
    with accounts.acting_as(bob):
        assert config.credential("GEMINI_API_KEY") == ""


# --- The check under the app -------------------------------------------------------------


@pytest.fixture
def fenced(on_server, bob):
    """Ann is bound; Bob has a file. Returns his folder and hers."""
    fence.install()
    with accounts.acting_as(bob):
        theirs = config.DATA_ROOT
        theirs.mkdir(parents=True)
        (theirs / "resume.json").write_text("bobs")
    config.DATA_ROOT.mkdir(parents=True)
    return theirs, config.DATA_ROOT


def test_another_persons_files_cannot_be_touched(fenced):
    theirs, mine = fenced
    file, own = theirs / "resume.json", mine / "own.txt"
    own.write_text("anns")
    sideways = mine / ".." / theirs.name / "resume.json"
    for attempt in (
        file.read_text, sideways.read_text, lambda: file.write_text("x"), file.unlink,
        lambda: os.listdir(theirs), lambda: list(theirs.iterdir()), lambda: list(theirs.glob("*")),
        lambda: os.rename(file, mine / "got.json"), lambda: os.rename(own, theirs / "put.txt"),
        lambda: shutil.copyfile(file, mine / "got.json"), lambda: shutil.rmtree(theirs),
        lambda: os.open(file, os.O_RDONLY), lambda: (theirs / "new").mkdir(),
        lambda: os.listdir(theirs.parent), lambda: os.link(file, mine / "got.json"),
    ):
        with pytest.raises(fence.Refused):
            attempt()
    assert own.read_text() == "anns"


@pytest.mark.skipif(os.name != "posix", reason="Only there do two slashes stay two")
def test_two_leading_slashes_are_the_same_file(fenced):
    theirs, mine = fenced
    (mine / "own.txt").write_text("anns")
    for path in (f"/{theirs}/resume.json", "//proc/self/environ", f"//proc/self/root{theirs}"):
        with pytest.raises(fence.Refused):
            os.open(path, os.O_RDONLY)
    with open(f"/{mine}/own.txt") as own:
        assert own.read() == "anns"


def test_the_accounts_the_log_and_older_files_cannot_be_read(fenced, on_server):
    root, output = config.base_root("DATA_ROOT"), config.base_root("OUTPUT_ROOT")
    (output / "logs").mkdir(parents=True)
    with (output / "logs" / "app.log").open("a") as log:  # adding to it is how it is written
        log.write("bob did something\n")
    for attempt in (
        lambda: (output / "logs" / "app.log").read_text(), lambda: os.listdir(output / "logs"),
        lambda: store.path().read_bytes(), lambda: os.listdir(root),
        lambda: (root / "master_resume.json").read_text(),
        lambda: (root / "settings.json").write_text("{}"),
    ):
        with pytest.raises(fence.Refused):
            attempt()
    assert store.who(on_server.headers["X-RT-Token"], "laptop")  # its own module still can
    assert isinstance(_nobody((fenced[1] / "own.txt").read_text), fence.Refused)


def test_the_check_does_nothing_on_a_desktop(tmp_path):
    fence.install()
    (tmp_path / "people").mkdir()
    assert os.listdir(tmp_path / "people") == []


def test_only_own_paths_are_opened_from_saved_data(fenced):
    from resume_tailor.apply.funnel.store_models import Application

    theirs, mine = fenced
    row = {"source": "t", "source_job_id": "a", "company": "Acme", "role": "Engineer"}
    for path, kept in ((mine / "jd.txt", True), (theirs / "jd.txt", False),
                       (mine / ".." / theirs.name / "jd.txt", False), ("/etc/passwd", False),
                       (str(mine) + "-else/jd.txt", False)):
        assert config.own_path(path) is kept, path
        assert bool(Application(**row, jd_text_path=str(path)).jd_text_path) is kept, path
