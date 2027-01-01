#!/usr/bin/env bash
# The directory above each person's mounts is root-only, even for host uid 1000.
set -euo pipefail
umask 077
export LC_ALL=C
deploy=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=/srv/resumetailor
people=$root/people
image=resumetailor-server
export RT_IMAGE=$image:current
export RESTIC_REPOSITORY=/mnt/rt-backup/repo
export RESTIC_PASSWORD_FILE=/etc/resumetailor/restic-password

die() { echo "$*" >&2; exit 1; }

check_name() {
    [[ ${1:-} =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]] || die "Use a short name with a-z, 0-9 and hyphens."
}

check_address() {
    [[ $1 =~ ^[1-9][0-9]{3,4}$ ]] || die "Invalid port."
    (( 1024 <= $1 && $1 <= 65535 )) || die "Invalid port."
    [[ $2 =~ ^([a-z0-9][a-z0-9-]*\.)+[a-z]{2,}$ ]] || die "Use a full, lower-case hostname."
}

lock_server() {
    (( EUID == 0 )) || die "Run with sudo."
    install -d -m 700 "$root" "$people"
    exec 9>"$root/lock"
    flock -n 9 || die "Another server script is running."
}

# Keep settings out of the shell parser. Never load the project's .env.
person() {
    check_name "$1"
    export RT_PERSON="$people/$1"
    read -r RT_PORT RT_HOST < "$RT_PERSON/address"
    check_address "$RT_PORT" "$RT_HOST"
    export RT_PORT RT_HOST
}

compose() {
    docker compose --env-file /dev/null -p "rt-${RT_PERSON##*/}" -f "$deploy/compose.yaml" "$@"
}

start_person() {
    local secrets=$RT_PERSON/secrets
    if ! grep -Eq '^RESUME_TAILOR_TOKEN=[0-9a-f]{64}$' "$secrets" ||
        ! grep -Eq '^RESUME_TAILOR_SECRET_KEY=[a-zA-Z0-9_-]{43}=$' "$secrets"; then
        echo "Missing or damaged secrets. Restore the backup." >&2
        return 1
    fi
    compose up -d --wait --wait-timeout 120
}

# Work only on a private copy. SQLite replays committed WAL frames when it opens
# the database. A checkpoint leaves one self-contained file for each workspace.
check_copy() {
    python3 - "$1" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

people = Path(sys.argv[1])
if not people.is_dir() or not any(people.iterdir()):
    raise SystemExit("No people to back up or restore.")
for path in people.rglob("*"):
    if path.is_symlink():
        raise SystemExit("Unexpected symbolic link in the copy.")
for person in people.iterdir():
    if not (person / "secrets").is_file():
        raise SystemExit("Missing server secrets.")
for path in people.rglob("*.db"):
    with closing(sqlite3.connect(path)) as db:
        if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise SystemExit("Could not checkpoint the backup.")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise SystemExit("Database check failed.")
        print("Checked", path.relative_to(people))
PY
}
