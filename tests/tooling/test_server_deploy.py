"""Deployment checks that need neither a Docker daemon nor a running server."""

import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"


def test_image_and_context():
    ignore = (ROOT / ".dockerignore").read_text().splitlines()
    assert {"data", "templates", "output", ".env", ".claude"} <= set(ignore)
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 1000:1000" in dockerfile
    assert "fc-match Calibri | grep -q Carlito" in dockerfile
    assert "fc-match Cambria | grep -q Caladea" in dockerfile
    assert "RESUME_TAILOR_TOKEN" not in dockerfile
    assert "RESUME_TAILOR_SECRET_KEY" not in dockerfile


def test_server_compose():
    raw = (DEPLOY / "compose.yaml").read_text()
    config = yaml.safe_load(raw)
    app = config["services"]["app"]
    assert app["ports"] == ["127.0.0.1:${RT_PORT:?}:8080"]
    assert app["user"] == "1000:1000"
    assert app["read_only"] and app["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in app["security_opt"]
    assert app["restart"] == "unless-stopped"
    assert app["mem_limit"] and app["logging"]["options"]["max-size"]
    assert app["networks"] == ["private"]
    network = config["networks"]["private"]
    assert "name" not in network and not network.get("external")
    assert network["driver_opts"]["com.docker.network.bridge.name"] == "rt-${RT_PORT:?}"
    assert app["env_file"] == ["${RT_PERSON:?}/secrets"]
    assert not any(key in raw for key in ("_TOKEN", "_SECRET_KEY", "_API_KEY", "docker.sock"))
    env = app["environment"]
    assert env["RESUME_TAILOR_ROLE"] == "server"
    assert env["RESUME_TAILOR_PDF_BACKEND"] == "soffice"
    assert env["RESUME_TAILOR_ALLOWED_HOSTS"] == "${RT_HOST:?}"
    assert env["OLLAMA_BASE_URL"] == "https://ollama.com/v1"
    for folder in ("data", "templates", "cache", "output"):
        assert f"${{RT_PERSON:?}}/{folder}:/app/{folder}" in app["volumes"]
    assert "--no-access-log" in app["command"][-1] and ">/dev/null" in app["command"][-1]


def test_firewall_precedes_docker():
    rules = (DEPLOY / "firewall.nft").read_text()
    assert "flush ruleset" not in rules
    assert 'iifname "rt-*" counter drop' in rules
    assert "hook input" in rules and "hook forward" in rules
    assert "10.0.0.0/8" in rules and "172.16.0.0/12" in rules and "192.168.0.0/16" in rules
    assert "100.64.0.0/10" in rules and "nfproto ipv6 counter drop" in rules
    assert "ExecStartPre=/usr/sbin/nft -f " in (DEPLOY / "firewall.conf").read_text()


def test_scripts_use_lf():
    assert "*.sh text eol=lf" in (ROOT / ".gitattributes").read_text()
    for path in DEPLOY.glob("*.sh"):
        assert b"\r" not in path.read_bytes(), path


def test_bad_names_rejected_before_running_docker():
    bash = shutil.which("bash")
    if os.name == "nt":
        git = shutil.which("git")
        bash = Path(git).parents[1] / "bin/bash.exe" if git else None
    if not bash or not Path(bash).exists():
        pytest.skip("Bash unavailable")
    # Only source pure checks. A broken name check must never run a real command.
    script = """
        source deploy/common.sh
        check_name student-2
        for bad in '' '..' '../data' '/tmp' '-x' 'Jane' 'two words' 'a_b' 'a;id'; do
            if (check_name "$bad"); then exit 1; fi
        done
        check_address 18081 student.example.test
        if (check_address 99999 student.example.test); then exit 1; fi
        if (check_address 18081 '*'); then exit 1; fi
    """
    subprocess.run([bash, "-c", script], cwd=ROOT, check=True)


def test_backup_preserves_committed_wal_rows(tmp_path):
    # Exercise the same staged-copy check Bash runs on Ubuntu, using this test's Python.
    check = (DEPLOY / "common.sh").read_text().split("<<'PY'\n")[1].split("\nPY\n")[0]
    source = tmp_path / "app.db"
    dest = tmp_path / "people" / "student"
    dest.mkdir(parents=True)
    (dest / "secrets").touch()
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE example(value)")
        db.execute("INSERT INTO example VALUES (42)")
        db.commit()
        db.execute("INSERT INTO example VALUES (43)")
        # Windows locks the shared memory file. SQLite rebuilds it from the WAL.
        for path in (source, tmp_path / "app.db-wal"):
            shutil.copyfile(path, dest / path.name)
    subprocess.run([sys.executable, "-", str(dest.parent)], input=check, text=True, check=True)
    with closing(sqlite3.connect(dest / "app.db")) as restored:
        assert restored.execute("SELECT * FROM example").fetchall() == [(42,)]
