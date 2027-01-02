"""Linux-only tests. Also runnable as a script in a disposable python:3.13-slim container."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


@unittest.skipUnless(sys.platform == "linux", "Linux request slot and host utilities")
class HostService(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.deploy = self.base / "deploy"
        shutil.copytree(DEPLOY, self.deploy)
        self.root = self.base / "server"
        self.slot = self.root / "inbox/requests/task"
        self.slot.parent.mkdir(parents=True)
        self.report = self.root / "reports/status.json"
        self.report.parent.mkdir()
        self.app = self.root / "app"
        self.app.mkdir()
        (self.app / "secrets").write_text("RESUME_TAILOR_SECRET_KEY=" + "x" * 43 + "=\n")
        self.log = self.base / "calls"
        self.log.touch()
        for file in self.deploy.iterdir():
            if file.suffix in (".py", ".sh"):
                text = file.read_text().replace("/srv/resumetailor", str(self.root))
                text = text.replace("/etc/systemd/system/", str(self.base) + "/")
                text = text.replace("(( EUID == 0 ))", "true")
                text = text.replace("[[ -t 1 ]]", "true")
                file.write_text(text)
        spec = importlib.util.spec_from_file_location("rt_host", self.deploy / "host.py")
        self.host = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.host)
        self.env = dict(os.environ, PATH=f"{self.base}:/usr/bin:/bin",
                        LOG=str(self.log), ROOT=str(self.root))
        (self.base / "python3").symlink_to(sys.executable)
        for cmd in ("mountpoint", "docker", "restic", "nft", "systemctl", "git"):
            stub = self.base / cmd
            stub.write_text("""#!/bin/bash
set -eu
echo "${0##*/} $*" >> "$LOG"
case "${0##*/} $*" in
    'docker image inspect -f '{{.Id}}' '*previous)
        if [[ "$*" == *current* ]]; then echo current; fi
        [[ ! -f "$ROOT/removed" ]] || exit 1
        echo old ;;
    'docker image inspect -f '*candidate) echo candidate ;;
    'docker image inspect -f '*) echo current ;;
    'docker run '*) cat >/dev/null; echo "${DAMAGED:-}"; exit "${CHECK:-0}" ;;
    'docker image rm '*) touch "$ROOT/removed" ;;
    'docker compose '*" ps -q app") echo app-id ;;
    'docker compose '*" up "*)
        if [[ -n ${FAIL_ONCE:-} && ! -f "$ROOT/failed" ]]; then
            touch "$ROOT/failed"; exit 1
        fi ;;
    'restic backup '*)
        [[ ! -e "$ROOT/inbox/requests/task" && ! -e "$ROOT/inbox/taken" ]]
        [[ ! -e app/requests && ! -e app/reports ]]
        echo private-raw-output; exit "${FAIL:-0}" ;;
    'git '*pull*) [[ "$GIT_TERMINAL_PROMPT" == 0 ]]; exit "${GIT_FAIL:-0}" ;;
esac
""")
            stub.chmod(0o755)

    def run_script(self, script, *args, expected=0, stdin="", **env):
        cmd = ["python3", "-I"] if script.endswith(".py") else ["bash"]
        result = subprocess.run([*cmd, self.deploy / script, *args], env=self.env | env,
                                text=True, input=stdin, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_hostile_slot(self):
        target = self.base / "outside"
        target.write_bytes(b"backup")
        self.slot.symlink_to(target)
        self.assertIsNone(self.host.take())
        self.assertEqual(target.read_bytes(), b"backup")
        os.link(target, self.slot)
        self.assertIsNone(self.host.take())
        self.slot.mkdir()
        (self.slot / "child").symlink_to(target)
        self.assertIsNone(self.host.take())
        self.assertTrue(target.exists())
        os.mkfifo(self.slot)
        self.assertIsNone(self.host.take())
        with self.slot.open("wb") as stream:
            stream.truncate(2**34)
        self.assertIsNone(self.host.take())
        for raw in (b"", b"upgrade", b"backup\n", b"'backup'", b"backup\0", b"$(id)", b"BACKUP"):
            self.slot.write_bytes(raw)
            self.assertIsNone(self.host.take())
            self.assertFalse(self.slot.exists())

    def test_swap_while_reading(self):
        original = os.read

        def swap(fd, size):
            self.slot.symlink_to(self.base / "private")
            return original(fd, size)

        self.slot.write_bytes(b"update")
        with patch.object(os, "read", swap):
            self.assertEqual(self.host.take(), "update")
        self.assertIsNone(self.host.take())
        self.assertFalse(self.slot.is_symlink())

    def test_nightly_and_failed_backup(self):
        self.run_script("backup.sh")
        before = json.loads(self.report.read_text())
        self.assertTrue(before["last_backup_at"])
        self.assertFalse(before["backup_error"])
        self.assertEqual(before["damaged_accounts"], [])
        calls = self.log.read_text()
        self.assertIn("docker run --rm -i --network none --read-only --user 1000:1000", calls)
        self.run_script("backup.sh", CHECK="1", expected=1)
        self.assertEqual(self.log.read_text().count("restic backup"), 1)
        self.run_script("backup.sh", DAMAGED="aaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbb")
        before = json.loads(self.report.read_text())
        self.assertEqual(before["damaged_accounts"], ["aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb"])
        self.assertEqual(self.log.read_text().count("restic backup"), 2)
        self.run_script("backup.sh", FAIL="1", expected=1)
        after = json.loads(self.report.read_text())
        self.assertEqual(before["last_backup_at"], after["last_backup_at"])
        self.assertTrue(after["backup_error"])
        self.assertNotIn("private-raw-output", self.report.read_text())
        self.assertFalse(list(self.root.glob("backup.??????")))

    def test_update_and_burst(self):
        self.slot.write_bytes(b"update")
        self.run_script("host.py")
        calls = self.log.read_text()
        self.assertLess(calls.index("pull --ff-only"), calls.index("docker build"))
        self.assertLess(calls.index("restic check"), calls.index("docker tag"))
        report = json.loads(self.report.read_text())
        self.assertTrue(report["last_backup_at"])
        self.assertEqual(report["task"]["state"], "done")
        self.slot.write_bytes(b"rollback")
        self.run_script("host.py")
        self.assertEqual(calls, self.log.read_text())
        self.assertFalse(self.slot.exists())

    def test_a_click_while_another_script_runs_is_answered(self):
        import fcntl

        self.run_script("backup.sh")
        before = json.loads(self.report.read_text())
        calls = self.log.read_text()
        with (self.root / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.run_script("host.py")  # the timer, with nobody asking
            self.assertEqual(json.loads(self.report.read_text()), before)
            self.slot.write_bytes(b"rollback")
            self.run_script("host.py")
            after = json.loads(self.report.read_text())
            self.assertEqual((after["task"]["action"], after["task"]["state"]),
                             ("rollback", "failed"))
            self.assertIn("Try again", after["task"]["message"])
            self.assertEqual(after["last_backup_at"], before["last_backup_at"])
            self.assertFalse(self.slot.exists())
            # A task that is still running keeps its own report.
            after["task"] = {"action": "update", "state": "running", "asked_at": "now"}
            self.report.write_text(json.dumps(after))
            self.slot.write_bytes(b"backup")
            self.run_script("host.py")
            self.assertEqual(json.loads(self.report.read_text())["task"]["action"], "update")
        ran = self.log.read_text().removeprefix(calls)
        self.assertNotIn("docker tag", ran)
        self.assertNotIn("restic", ran)

    def test_failed_pull_does_not_build(self):
        self.slot.write_bytes(b"update")
        self.run_script("host.py", GIT_FAIL="1")
        self.assertEqual(json.loads(self.report.read_text())["task"]["state"], "failed")
        self.assertNotIn("docker build", self.log.read_text())

    def test_rollback_and_second_click(self):
        self.run_script("rollback.sh", CHECK="1", expected=20)
        self.assertNotIn("docker tag", self.log.read_text())
        self.assertIn("start app", self.log.read_text())
        self.run_script("rollback.sh")
        self.run_script("rollback.sh", expected=1)
        self.assertEqual(self.log.read_text().count("docker run"), 2)
        self.assertEqual(self.log.read_text().count("docker image rm"), 1)

    def test_automatic_rollback(self):
        self.run_script("update.sh", FAIL_ONCE="1", expected=21)
        self.assertIn("docker run", self.log.read_text())
        self.assertEqual(self.log.read_text().count(" up -d "), 2)

    def test_service_install(self):
        self.run_script("services.sh")
        self.assertIn("systemctl daemon-reload", self.log.read_text())
        for unit in ("host.path", "host.timer", "backup.timer"):
            self.assertIn("resumetailor-" + unit, self.log.read_text())

    def test_public_setup_and_rotation(self):
        address = self.app / "address"
        address.write_text("RESUME_TAILOR_ALLOWED_HOSTS=test.net.ts.net\n")
        tunnel = self.app / "tunnel"
        self.run_script("accounts.sh", "code", "Guest", "--public", expected=1)
        inputs = "our-team\naud\nclient.access\npass-secret\ntunnel-key==\n"
        result = self.run_script("public.sh", "resume.example.com", stdin=inputs)
        self.assertEqual(tunnel.read_text(), "TUNNEL_TOKEN=tunnel-key==\n")
        self.assertIn("test.net.ts.net,resume.example.com", address.read_text())
        self.assertIn("RESUME_TAILOR_PUBLIC_PORT=8081", address.read_text())
        self.assertIn("RESUME_TAILOR_ACCESS_CLIENT_SECRET=pass-secret", address.read_text())
        self.assertNotIn("tunnel-key", address.read_text())
        for path in (address, tunnel):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.run_script("public.sh", "new.example.com", stdin=inputs.replace("pass-", "new-"))
        self.assertIn("new-secret", address.read_text())
        self.assertNotIn("resume.example.com", address.read_text())
        self.run_script("public.sh", "new.example.com", stdin=inputs.replace("aud", "$(id)"),
                        expected=1)
        self.assertIn("new-secret", address.read_text())
        # Links work over Tailscale only: on the public address Cloudflare signs people in.
        self.run_script("accounts.sh", "link", "Guest", "--public", expected=1)
        self.run_script("accounts.sh", "link", "Guest")
        self.run_script("accounts.sh", "code", "Guest")
        self.run_script("accounts.sh", "code", "Guest", "--public")
        calls = self.log.read_text()
        self.assertIn("--profile public", calls)
        for made in ("link Guest https://test.net.ts.net", "code Guest https://test.net.ts.net",
                     "code Guest https://new.example.com"):
            self.assertIn(made, calls)
        self.assertNotIn("link Guest https://new.example.com", calls)
        for secret in ("pass-secret", "tunnel-key", "new-secret"):
            self.assertNotIn(secret, calls + result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
