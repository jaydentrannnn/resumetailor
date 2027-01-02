"""Removing someone: a zip of their work stays a year, their secrets go at once."""

import threading
import zipfile

import pytest

from resume_tailor import accounts, config, workspace
from resume_tailor.accounts import archive, store
from resume_tailor.apply.funnel import mail_inbox, mail_store, mail_sync
from resume_tailor.infra import secret_store
from resume_tailor.storage import db


@pytest.fixture
def bea(on_server):
    """Bea, with work, a key and a mailbox."""
    config.DATA_ROOT.mkdir(parents=True, exist_ok=True)  # Ann's
    person = store.add_person("Bea", email="bea@example.com")
    with accounts.acting_as(person.id):
        workspace.activate(workspace.create("First").id)
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        (config.DATA_DIR / "master_resume.json").write_text('{"who": "Bea"}', encoding="utf-8")
        for folder, name in ((config.OUTPUT_DIR, "run.json"), (config.CACHE_DIR, "answer.json")):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text("{}", encoding="utf-8")
        secret_store.set("api_key:GEMINI_API_KEY", "secret-key")
        secret_store.set(mail_sync._secret_name(), "mail-password")
        mail_store.save([mail_inbox.IncomingMail(
            message_id="<1@example.com>", sender="hr@example.com", subject="Interview",
            date="Fri, 1 Jan 2027 10:00:00 +0000", body="private words " * 250,
        )], [])
    store.issue(person.id, "laptop")
    return person


def _folders(person):
    with config.as_person(person.id):
        return [folder for folder in archive._folders(person.id) if folder.exists()]


def test_work_is_kept_and_secrets_are_not(bea, on_server):
    with accounts.acting_as(bea.id):
        assert mail_store.search("private")
    kept = archive.remove(bea)
    assert store.get(bea.id) is None and not _folders(bea)
    assert archive.archives() == [kept] and kept.size > 0
    assert kept.delete_on[:4] == str(int(kept.removed_at[:4]) + 1)
    with store.private_files(), zipfile.ZipFile(archive._file(bea.id)) as held:
        names = held.namelist()
        content = b"".join(held.read(name) for name in names)
    assert any(name.endswith("master_resume.json") for name in names)
    assert any(name.startswith("output/") for name in names)
    assert not any("cache" in name or "secret" in name or "answer.json" in name for name in names)
    for private in (b"secret-key", b"mail-password", b"private words"):
        assert private not in content
    with accounts.acting_as(on_server.id):
        assert config.DATA_ROOT.is_dir()  # nobody else's


def test_an_idle_thread_keeps_no_deleted_file_open(bea):
    """Windows would refuse to delete it; Linux would keep its contents until a restart."""
    opened, leave = threading.Event(), threading.Event()
    held = []

    def page():
        with accounts.acting_as(bea.id):
            held.append(db.connect(db.db_path(config.APPLICATIONS_PATH.parent)))
        opened.set()
        leave.wait(10)

    reader = threading.Thread(target=page)
    reader.start()
    assert opened.wait(10)
    archive.remove(bea)
    with pytest.raises(db.sqlite3.ProgrammingError):
        held[0].execute("SELECT 1")
    leave.set()
    reader.join()
    assert not _folders(bea)


def test_a_failed_archive_deletes_nothing(bea, monkeypatch):
    def full(*_args, **_kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(zipfile.ZipFile, "write", full)
    with pytest.raises(OSError):
        archive.remove(bea)
    assert store.get(bea.id) and not archive.archives()
    with accounts.acting_as(bea.id):
        assert (config.DATA_DIR / "master_resume.json").exists()


def test_a_removal_cut_short_is_finished_at_the_next_start(bea, on_server, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(archive, "_delete_folders", lambda _person: None)
        archive.remove(bea)
    assert _folders(bea)
    archive.finish()
    assert not _folders(bea)
    with config.as_person(on_server.id):
        assert config.DATA_ROOT.is_dir()


def test_an_archive_goes_when_its_year_is_over_or_sooner(bea):
    kept = archive.remove(bea)
    archive.delete_old(kept.removed_at[:10])
    assert archive.archives()
    archive.delete_old(kept.delete_on)
    with store.private_files():
        assert not archive.archives() and not archive._file(kept.id).exists()
    with pytest.raises(store.AccountError):
        archive.delete(kept.id)


def test_one_folder_that_stays_does_not_keep_the_others(bea, monkeypatch):
    cal = store.add_person("Cal")
    with accounts.acting_as(cal.id):
        config.DATA_ROOT.mkdir(parents=True, exist_ok=True)
    stuck, other = archive.remove(bea), archive.remove(cal)
    for person in (bea, cal):  # a task of theirs wrote one more file
        with config.as_person(person.id):
            config.DATA_ROOT.mkdir(parents=True)
    delete = archive.shutil.rmtree

    def rmtree(folder):
        if bea.id in str(folder):
            raise PermissionError("in use")
        delete(folder)

    with monkeypatch.context() as patch:
        patch.setattr(archive.shutil, "rmtree", rmtree)
        archive.finish()
        assert _folders(bea) and not _folders(cal)
        archive.delete_old(stuck.delete_on)
        assert archive.archives() == [stuck]  # so its folder is not forgotten
        with store.private_files():
            assert not archive._file(stuck.id).exists() and not archive._file(other.id).exists()
    archive.delete_old(stuck.delete_on)
    assert not archive.archives() and not _folders(bea)
