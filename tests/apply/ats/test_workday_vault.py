"""The Workday credential vault under parallel fills."""

from __future__ import annotations

import json
import threading

import pytest

from resume_tailor import config
from resume_tailor.apply.answers.profile import ApplicantProfile
from resume_tailor.apply.ats import workday_auth
from resume_tailor.infra import atomic, secret_store

_URL = "https://aptiv.wd5.myworkdayjobs.com/en-US/aptiv_careers/job/A_J1"


def test_parallel_fills_on_a_new_site_share_one_password(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APPLICATIONS_OUTPUT_DIR", tmp_path)
    profile = ApplicantProfile(email="applicant@example.com")
    start = threading.Barrier(6, timeout=5)
    seen: list[str] = []

    def fill() -> None:
        start.wait()
        seen.append(workday_auth.get_tenant_credentials(_URL, profile)[1])

    threads = [threading.Thread(target=fill) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(set(seen)) == 1
    stored = workday_auth._load_vault()["aptiv.wd5.myworkdayjobs.com"]
    assert stored["password"] == seen[0]


def test_flags_written_concurrently_are_all_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APPLICATIONS_OUTPUT_DIR", tmp_path)
    tenants = [f"site{i}.wd5.myworkdayjobs.com" for i in range(8)]
    threads = [threading.Thread(target=workday_auth._mark_created, args=(t,)) for t in tenants]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    vault = workday_auth._load_vault()
    assert all(vault[tenant]["created"] for tenant in tenants)
    assert not list(tmp_path.glob("*.tmp"))


def test_a_stale_fixed_temp_file_does_not_block_saving(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APPLICATIONS_OUTPUT_DIR", tmp_path)
    # The old writer's fixed name; a leftover (or a file another writer holds) is ignored.
    (tmp_path / "workday_vault.tmp").write_text("{", encoding="utf-8")
    workday_auth._mark_signed_in("acme.wd5.myworkdayjobs.com")
    assert workday_auth._load_vault()["acme.wd5.myworkdayjobs.com"]["signed_in"] is True


def test_atomic_write_retries_a_briefly_locked_destination(tmp_path, monkeypatch):
    target = tmp_path / "data.json"
    real = atomic.os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("in use")
        real(src, dst)

    monkeypatch.setattr(atomic.os, "replace", flaky)
    monkeypatch.setattr(atomic.time, "sleep", lambda _s: None)
    atomic.write_text(target, "{}\n")
    assert target.read_text(encoding="utf-8") == "{}\n"
    assert calls["n"] == 3
    assert not list(tmp_path.glob("*.tmp"))


def _refuse(*_args, **_kwargs):
    raise secret_store.SecretStoreError("locked")


def _vault_text(tmp_path) -> str:
    path = tmp_path / "workday_vault.json"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_a_locked_store_never_puts_a_password_in_the_file(tmp_path, monkeypatch):
    """The applicant's own password still signs this fill in; it just isn't saved."""
    monkeypatch.setattr(config, "APPLICATIONS_OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(secret_store, "set", _refuse)
    profile = ApplicantProfile(email="applicant@example.com", workday_password="Own!Pass123")
    assert workday_auth.get_tenant_credentials(_URL, profile)[1] == "Own!Pass123"
    workday_auth._mark_signed_in("aptiv.wd5.myworkdayjobs.com")
    assert "Own!Pass123" not in _vault_text(tmp_path)
    assert json.loads(_vault_text(tmp_path))["aptiv.wd5.myworkdayjobs.com"]["signed_in"] is True


def test_a_new_password_that_cannot_be_saved_is_never_handed_out(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APPLICATIONS_OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(secret_store, "set", _refuse)
    with pytest.raises(workday_auth.PasswordNotSaved):
        workday_auth.get_tenant_credentials(_URL, ApplicantProfile(email="applicant@example.com"))
    assert "password" not in _vault_text(tmp_path)


def test_an_older_password_in_the_file_is_kept_until_the_store_takes_it(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APPLICATIONS_OUTPUT_DIR", tmp_path)
    site = "aptiv.wd5.myworkdayjobs.com"
    (tmp_path / "workday_vault.json").write_text(
        json.dumps({site: {"email": "a@example.com", "password": "Old!Pass12", "created": True}}),
        encoding="utf-8",
    )
    with monkeypatch.context() as locked:
        locked.setattr(secret_store, "set", _refuse)
        workday_auth._mark_signed_in(site)
    assert json.loads(_vault_text(tmp_path))[site]["password"] == "Old!Pass12"
    workday_auth._mark_signed_in(site)
    assert "Old!Pass12" not in _vault_text(tmp_path)
    assert workday_auth._load_vault()[site]["password"] == "Old!Pass12"
