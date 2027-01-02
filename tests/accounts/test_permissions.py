"""What the owner allows a person, asked where the work is done (the AI: `test_ai_access`)."""

import io
import json
import socket
import zipfile

import pytest
from fastapi.testclient import TestClient

from resume_tailor import accounts, config
from resume_tailor.accounts import archive, permissions, spending, storage, store
from resume_tailor.apply.funnel import mail_imap, mail_sync
from resume_tailor.content import data_transfer
from resume_tailor.web import jobs, schemas
from resume_tailor.web.app import app

ACCOUNT = mail_imap.MailAccount(host="imap.example.com", username="bea@example.com")


@pytest.fixture
def bea(on_server, monkeypatch):
    storage._known.clear()
    person = store.add_person("Bea").id
    store.accept_notice(person)
    return person


@pytest.fixture
def client(bea):
    made = TestClient(app, base_url="http://localhost")
    made.headers["X-RT-Token"] = store.issue(bea, "laptop")
    return made


def allow(person, **what):
    permissions.save(person, permissions.Permissions(**what))


def test_what_was_saved_is_what_counts(bea):
    assert permissions.of(bea) == permissions.Permissions()
    allow(bea, nightly_limit=3, mail=True)
    with accounts.acting_as(bea):
        assert permissions.current().nightly_limit == 3
    archive.remove(store.get(bea))
    assert permissions.of(bea) == permissions.Permissions()


def test_a_desktop_has_no_limits():
    assert permissions.current() is None
    permissions.check("mail")
    storage.check(10**15)


# ---- Mail ------------------------------------------------------------------------------


def test_no_mail_without_permission(bea, client, monkeypatch):
    def reached(*_args, **_kwargs):
        raise AssertionError("the mailbox was opened")

    monkeypatch.setattr(mail_imap, "_Box", reached)
    body = {"host": "imap.example.com", "port": 993, "username": "b@example.com",
            "password": "app-password", "every_hours": 3, "auto_close": False}
    for response in (
        client.put("/api/mail/account", json=body),
        client.post("/api/mail/account/test", json=body),
        client.post("/api/mail/account/check"),
        client.get("/api/mail/mailbox"),
        client.get("/api/mail/mailbox/x"),
    ):
        assert response.status_code == 403
        assert "not turned on" in response.json()["detail"]
    with accounts.acting_as(bea):
        assert mail_sync.password() == ""


def test_mail_turned_off_again_stops_the_checks(bea, monkeypatch):
    checks = []
    monkeypatch.setattr(mail_imap, "fetch", lambda *a, **k: checks.append(1) or [])
    allow(bea, mail=True)
    with accounts.acting_as(bea):
        mail_sync.set_password("app-password")
        mail_sync.update(lambda s: setattr(s, "imap", ACCOUNT))
        mail_sync.tick()
        assert checks == [1]
        allow(bea, mail=False)
        mail_sync.update(lambda s: setattr(s, "last_attempt", ""))
        mail_sync.tick()
    assert checks == [1]


def test_one_mailbox_that_fails_does_not_stop_the_next(bea, monkeypatch):
    allow(bea, mail=True)
    cal = store.add_person("Cal").id
    allow(cal, mail=True)
    read = []

    def fetch(_account, secret, **_kwargs):
        if secret == bea:
            raise RuntimeError("a bug in reading this mailbox")
        read.append(secret)
        return []

    monkeypatch.setattr(mail_imap, "fetch", fetch)
    for person in (bea, cal):
        with accounts.acting_as(person):
            mail_sync.set_password(person)
            mail_sync.update(lambda s: setattr(s, "imap", ACCOUNT))
    accounts.each_person(mail_sync.tick, "mail check tick")
    assert read == [cal]


@pytest.mark.parametrize("port", [993, 143])
@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "100.64.0.1"])
def test_a_mail_server_inside_the_network_is_not_reached(bea, monkeypatch, address, port):
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                                          (address, port))])
    monkeypatch.setattr(socket, "create_connection",
                        lambda *a, **k: pytest.fail("connected"))
    with accounts.acting_as(bea), pytest.raises(mail_imap.MailConnectError):
        mail_imap.test(ACCOUNT.model_copy(update={"port": port}), "secret")


def test_a_mailbox_cannot_keep_the_others_waiting_forever(bea, monkeypatch):
    monkeypatch.setattr(mail_imap, "_PublicImapTls", lambda *a, **k: None)
    with accounts.acting_as(bea):
        box = mail_imap._Box(ACCOUNT)
    box._until = 0
    with pytest.raises(TimeoutError):
        box.examine(b"INBOX")


# ---- Storage ---------------------------------------------------------------------------


def fill(person, mb):
    folder = config.person_root("OUTPUT_ROOT", person)
    with config.as_person(person):
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "big").open("wb") as handle:
            handle.truncate(mb * storage.MB)


def test_a_full_account_gets_no_new_runs_or_uploads_until_it_makes_room(bea, client):
    allow(bea, storage_mb=100)
    with accounts.acting_as(bea):
        storage.check()
    fill(bea, 101)
    storage._known.clear()
    upload = {"files": {"file": ("x.pdf", b"%PDF-1.4", "application/pdf")}}
    refused = client.post("/api/applicant-profile/transcript", **upload)
    assert refused.status_code == 403 and "storage" in refused.json()["detail"]
    with accounts.acting_as(bea), pytest.raises(permissions.NotAllowed):
        jobs.get_queue().submit("a posting", schemas.JobSettings())
    fill(bea, 1)
    assert client.post("/api/applicant-profile/transcript", **upload).status_code != 403


def test_an_import_that_unpacks_to_more_than_the_room_left_is_refused(bea):
    allow(bea, storage_mb=100)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps({"format": data_transfer.FORMAT}))
        archive.writestr("data/big.bin", b"0" * (101 * storage.MB))
    packed.seek(0)
    with accounts.acting_as(bea), pytest.raises(permissions.NotAllowed):
        data_transfer.import_zip(packed)


def test_a_manifest_that_unpacks_to_gigabytes_is_not_read(bea):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", b" " * (2 * storage.MB))
    with pytest.raises(data_transfer.TransferError, match="not made by"):
        data_transfer.read_manifest(packed)


def test_one_persons_files_do_not_count_for_another(bea):
    cal = store.add_person("Cal").id
    fill(bea, 5)
    fill(cal, 7)
    assert (storage.used_mb(bea), storage.used_mb(cal)) == (5, 7)


def test_a_body_without_a_length_is_cut_off_on_a_server(client):
    def endless():
        for _ in range(200):
            yield b"x" * 65536 * 2

    response = client.post("/api/jobs", content=endless(),
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 400


def test_the_admin_log_and_money_outlive_the_person(bea):
    from resume_tailor.accounts import admin_log

    ann = store.find("Ann")
    admin_log.add(ann, "opened work", store.get(bea))
    record = spending.set_aside(bea, "m", (1, 1), input_tokens=1000, output_tokens=0, monthly_usd=1)
    spending.settle(record, (1, 1), 1000, 0)
    archive.remove(store.get(bea))
    assert spending.month_total() == pytest.approx(0.001)
    assert admin_log.entries()[0].person_name == "Bea"
