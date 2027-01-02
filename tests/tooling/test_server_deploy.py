"""Deployment checks that need neither a Docker daemon nor a running server."""

import os
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
import yaml

from deploy import check_databases
from tests import evil_journal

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
    assert set(config["services"]) == {"app", "office", "cloudflared"}
    app = config["services"]["app"]
    office = config["services"]["office"]
    assert office["network_mode"] == "none" and office["read_only"]
    assert office["cap_drop"] == ["ALL"] and office["user"] == "1000:1000"
    assert "no-new-privileges:true" in office["security_opt"]
    assert office["mem_limit"] == "1g" and office["tmpfs"]
    assert office["volumes"] == ["office-socket:/run/office"]
    assert "office-socket:/run/office:ro" in app["volumes"]
    assert "env_file" not in office and office["healthcheck"]["test"][-1] == "health"
    assert app["depends_on"]["office"] == {"condition": "service_healthy", "required": False}
    assert app["ports"] == ["127.0.0.1:18081:8080"]
    assert app["user"] == "1000:1000"
    assert app["read_only"] and app["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in app["security_opt"]
    assert app["restart"] == "unless-stopped"
    assert app["mem_limit"] and app["logging"]["options"]["max-size"]
    assert app["networks"] == ["private"]
    assert not any(key in raw for key in ("_TOKEN", "_SECRET_KEY", "_API_KEY", "docker.sock"))
    assert "/srv/resumetailor/app/secrets" in app["env_file"]
    env = app["environment"]
    assert env["RESUME_TAILOR_ROLE"] == "server"
    assert env["RESUME_TAILOR_PDF_BACKEND"] == "soffice"
    assert env["OLLAMA_BASE_URL"] == "https://ollama.com/v1"
    # The secrets file is never mounted: only these folders are.
    clock, *folders = [v for v in app["volumes"] if isinstance(v, str) and v.startswith("/")]
    assert clock == "/etc/localtime:/etc/localtime:ro" and folders == [
        f"/srv/resumetailor/app/{name}:/app/{name}"
        for name in ("data", "templates", "output", "cache")
    ]
    assert app["command"] == ["python", "-m", "resume_tailor.web.serve"]


def test_firewall_precedes_docker():
    config = yaml.safe_load((DEPLOY / "compose.yaml").read_text())
    bridge = config["networks"]["private"]["driver_opts"]["com.docker.network.bridge.name"]
    rules = (DEPLOY / "firewall.nft").read_text()
    assert "flush ruleset" not in rules
    assert set(re.findall(r'iifname "([^"]+)"', rules)) == {bridge}
    assert f'iifname "{bridge}" counter drop' in rules
    assert "hook input" in rules and "hook forward" in rules
    assert "10.0.0.0/8" in rules and "172.16.0.0/12" in rules and "192.168.0.0/16" in rules
    assert "100.64.0.0/10" in rules and "nfproto ipv6 counter drop" in rules
    assert "ExecStartPre=/usr/sbin/nft -f " in (DEPLOY / "firewall.conf").read_text()


def test_scripts_use_lf():
    assert "*.sh text eol=lf" in (ROOT / ".gitattributes").read_text()
    for path in DEPLOY.glob("*.sh"):
        assert b"\r" not in path.read_bytes(), path


def _bash(script: str) -> None:
    bash = shutil.which("bash")
    if os.name == "nt":
        # Plain `bash` may be WSL; Git's own is some folders above git.exe.
        git = Path(shutil.which("git") or "git")
        bash = next((p / "bin/bash.exe" for p in git.parents if (p / "bin/bash.exe").exists()), None)
    if not bash:
        pytest.skip("Bash unavailable")
    subprocess.run([bash, "-c", script], cwd=ROOT, check=True)


def test_scripts_parse():
    _bash('for file in deploy/*.sh; do bash -n "$file" || exit 1; done')


def test_bad_addresses_refused():
    # Only source pure checks. A broken check must never run a real command.
    _bash("""
        source deploy/common.sh
        check_host machine.network.ts.net
        for bad in '' '*' 'localhost' 'https://a.ts.net' 'a.ts.net/' 'A.ts.net' \\
            'a.ts.net,*' 'a b.ts.net' $'a.ts.net\\nX=1' '-a.ts.net'; do
            if (check_host "$bad" 2>/dev/null); then echo "accepted: $bad"; exit 1; fi
        done
    """)


def test_setup_keeps_existing_secrets():
    """The only place that writes the key is behind "no app folder yet"."""
    script = (DEPLOY / "setup.sh").read_text()
    guarded = script.split("if [[ ! -e $app ]]; then")[1].split("\nfi\n")[0]
    assert script.count("RESUME_TAILOR_SECRET_KEY=") == 1
    assert "RESUME_TAILOR_SECRET_KEY=" in guarded and '> "$tmp/secrets"' in guarded


def _copy(folder: Path, where: str) -> Path:
    path = folder / where
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_backup_preserves_committed_wal_rows(tmp_path, capsys):
    source = tmp_path / "app.db"
    dest = _copy(tmp_path / "copy", "data/people/0123456789abcdef/app.db")
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE example(value)")
        db.execute("INSERT INTO example VALUES (42)")
        db.commit()
        db.execute("INSERT INTO example VALUES (43)")
        # Windows locks the shared memory file. SQLite rebuilds it from the WAL.
        for name in ("app.db", "app.db-wal"):
            shutil.copyfile(tmp_path / name, dest.with_name(name))
    check_databases.main(tmp_path / "copy")
    assert capsys.readouterr().out == "\n"
    with closing(sqlite3.connect(dest)) as restored:
        assert restored.execute("SELECT * FROM example").fetchall() == [(42,)]


def test_one_persons_files_cannot_spoil_the_backup(tmp_path, capsys):
    """Nor delete another person's file from it (see `tests/evil_journal.py`)."""
    healthy = evil_journal.database(tmp_path)
    root = tmp_path / "copy"
    accounts = _copy(root, "data/server/accounts.db")
    friend = _copy(root, "data/people/aaaaaaaaaaaaaaaa/workspaces/default/app.db")
    mine = _copy(root, "data/people/bbbbbbbbbbbbbbbb/workspaces/default/x.db")
    for path in (accounts, friend, mine):
        path.write_bytes(healthy)
    mine.with_name("x.db-journal").write_bytes(evil_journal.journal(healthy, friend))
    mine.with_name("broken.db").write_bytes(b"not a database")
    check_databases.main(root)
    assert capsys.readouterr().out == "bbbbbbbbbbbbbbbb\n"
    assert friend.read_bytes()[:16] == healthy[:16]
    accounts.write_bytes(b"not a database")
    with pytest.raises(SystemExit, match="accounts.db"):
        check_databases.main(root)


def test_root_never_opens_a_database():
    """People choose the files in their folders; only a container without rights opens them."""
    for path in (*DEPLOY.glob("*.sh"), DEPLOY / "host.py"):
        assert "sqlite" not in path.read_text(encoding="utf-8").lower(), path
    check = (DEPLOY / "common.sh").read_text().split("check_databases() {")[1]
    for flag in ("--network none", "--read-only", "--user 1000:1000", "--cap-drop ALL",
                 "no-new-privileges", "--rm"):
        assert flag in check, flag
