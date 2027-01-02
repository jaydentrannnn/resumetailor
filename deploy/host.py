"""Root's end of the single request slot. Uses only Ubuntu's Python standard library."""

import fcntl
import json
import os
import shutil
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path("/srv/resumetailor")
REPORT = ROOT / "reports/status.json"
SLOT = ROOT / "inbox/requests/task"
DEPLOY = Path(__file__).resolve().parent
BACKUP = Path("/mnt/rt-backup")
ACTIONS = {b"backup": "backup", b"update": "update", b"rollback": "rollback"}
MESSAGES = {
    "backup": "Backup checked.",
    "update": "Update complete.",
    "rollback": "The previous version is running again.",
}
BUSY = "Another server task was running, so this one did not start. Try again in five minutes."
COOLDOWN = timedelta(minutes=5)


def now():
    return datetime.now(UTC)


def take():
    # Rename once into a root-only folder on the same small tmpfs. The app can
    # replace the slot, but cannot change which inode we inspect or remove.
    taken = SLOT.parent.parent / "taken"
    try:
        SLOT.rename(taken)
        info = taken.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 8:
            return None
        fd = os.open(taken, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            data = os.read(fd, 9)
            if len(data) != info.st_size or os.fstat(fd).st_ctime_ns != info.st_ctime_ns:
                return None
            return ACTIONS.get(data)
        finally:
            os.close(fd)
    except OSError:
        return None
    finally:
        try:
            taken.unlink(missing_ok=True)
        except IsADirectoryError:
            shutil.rmtree(taken, ignore_errors=True)


def read():
    try:
        result = json.loads(REPORT.read_bytes())
        if isinstance(result, dict):
            return result
    except (ValueError, OSError):
        pass
    return {}


def previous():
    result = subprocess.run(
        ["docker", "image", "inspect", "-f", "{{.Id}}", "resumetailor-server:current",
         "resumetailor-server:previous"],
        capture_output=True,
    )
    return result.returncode == 0 and len(set(result.stdout.splitlines())) == 2


def publish(**changes):
    disk = shutil.disk_usage(ROOT)
    changes.update(
        reported_at=now().isoformat(),
        disk_total_gb=round(disk.total / 1e9, 2),
        disk_free_gb=round(disk.free / 1e9, 2),
        backup_free_gb=round(shutil.disk_usage(BACKUP).free / 1e9, 2)
        if BACKUP.is_mount() else None,
        can_roll_back=previous(),
    )
    # A refused click is reported while another script holds the server lock.
    with (ROOT / "report.lock").open("a") as turn:
        fcntl.flock(turn, fcntl.LOCK_EX)
        tmp = REPORT.with_suffix(".tmp")
        tmp.write_text(json.dumps(read() | changes), encoding="utf-8")
        tmp.chmod(0o644)
        tmp.replace(REPORT)


def backup_result(success, damaged):
    # backup.sh holds the same lock, whether called by hand, on a timer or by update.
    if success:
        publish(last_backup_at=now().isoformat(), backup_error="", damaged_accounts=damaged)
    else:
        publish(backup_error="Backup failed. Check the backup disk and the backup log.")


def run(action, lock):
    if action == "update":
        git = ["git", "-C", str(DEPLOY.parent)]
        changes = subprocess.run([*git, "status", "--porcelain"], capture_output=True)
        if changes.returncode or changes.stdout:
            return False, "Check the server's copy of the project for local changes."
        pull = subprocess.run(
            [*git, "pull", "--ff-only"], env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if pull.returncode:
            return False, "Could not download the update. Check Git in Ubuntu."

    result = subprocess.run(
        ["bash", DEPLOY / (action + ".sh")], pass_fds=(lock,),
        env=dict(os.environ, RT_LOCK_FD=str(lock)), stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if action != "backup" and result.returncode == 20:
        return False, "Cannot verify compatibility. Restore the backup from before the update."
    if action == "update" and result.returncode == 21:
        return False, "The update failed. The previous version is running again."
    if result.returncode:
        return False, "The task failed. Check the server in Ubuntu."
    return True, MESSAGES[action]


def handle(lock):
    report = read()
    task = report.get("task") or {}
    action = take()
    if task.get("state") == "running":
        task.update(state="failed", finished_at=now().isoformat(), message="Task interrupted.")
        publish(task=task)
        return
    finished = task.get("finished_at")
    if action and finished and now() - datetime.fromisoformat(finished) < COOLDOWN:
        action = None
    if not action:
        last = report.get("reported_at")
        if not last or now() - datetime.fromisoformat(last) >= timedelta(minutes=3):
            publish()
        return

    task = {"action": action, "state": "running", "asked_at": now().isoformat()}
    publish(task=task)
    try:
        ok, message = run(action, lock)
    except OSError:
        ok, message = False, "Could not start the task. Check the server in Ubuntu."
    take()  # Drop a second click during the job, even after a long build.
    task.update(state="done" if ok else "failed", finished_at=now().isoformat(), message=message)
    publish(task=task)


def refuse():
    # Not kept for later: an update or rollback could undo what the other script does.
    action = take()
    if action and (read().get("task") or {}).get("state") != "running":
        at = now().isoformat()
        publish(task={"action": action, "state": "failed", "asked_at": at, "finished_at": at,
                      "message": BUSY})


def main():
    if sys.argv[1:2] == ["backup-result"]:
        backup_result(sys.argv[2] == "0", sys.argv[3:])
        return
    with (ROOT / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            refuse()
            return
        handle(lock.fileno())


if __name__ == "__main__":
    main()
