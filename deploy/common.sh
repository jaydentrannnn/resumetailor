#!/usr/bin/env bash
# Shared by the other scripts. Only root sees the env files.
set -euo pipefail
umask 077
export LC_ALL=C
deploy=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=/srv/resumetailor
app=$root/app
# shellcheck disable=SC2034  # used by setup.sh and update.sh
image=resumetailor-server
export RESTIC_REPOSITORY=/mnt/rt-backup/repo
export RESTIC_PASSWORD_FILE=/etc/resumetailor/restic-password

die() { echo "$*" >&2; exit 1; }

check_host() {
    [[ ${1:-} =~ ^([a-z0-9][a-z0-9-]*\.)+[a-z]{2,}$ ]] ||
        die "Use the full address in small letters, without https:// or a slash."
}

lock_server() {
    (( EUID == 0 )) || die "Run with sudo."
    install -d -m 700 "$root"
    # The service holds this lock through git pull, the script and the final report.
    if [[ -z ${RT_LOCK_FD:-} ]]; then
        exec 9>"$root/lock"
        RT_LOCK_FD=9
    fi
    flock -n "$RT_LOCK_FD" || die "Another server script is running."
}

# Without these rules the app could reach the home network.
check_firewall() {
    nft list table inet resumetailor >/dev/null || die "Install the firewall first."
    nft list table bridge resumetailor >/dev/null || die "Install the tunnel firewall first."
}

private_name() {
    sed -n 's/^RESUME_TAILOR_ALLOWED_HOSTS=\([^,]*\).*/\1/p' "$app/address"
}

public_name() {
    sed -n 's/^RESUME_TAILOR_ALLOWED_HOSTS=[^,]*,//p' "$app/address"
}

compose() {
    local args=(-f "$deploy/compose.yaml")
    if [[ -f $app/tunnel ]]; then args+=(--profile public); fi
    docker compose "${args[@]}" "$@"
}

# Older images have no office package. The current compose file still names that service.
image_has_office() {
    docker run --rm --network none --entrypoint python "$image:current" \
        -c "import resume_tailor.office" >/dev/null 2>&1
}

different_previous() {
    local current previous
    current=$(docker image inspect -f '{{.Id}}' "$image:current") || return 1
    previous=$(docker image inspect -f '{{.Id}}' "$image:previous" 2>/dev/null) || return 1
    [[ -n $previous && $previous != "$current" ]]
}

# The accounts command inside the running app (`python -m resume_tailor.accounts`).
accounts() {
    compose exec -T app python -m resume_tailor.accounts "$@"
}

start_app() {
    # A new key could not read the passwords that are saved.
    if ! grep -Eq '^RESUME_TAILOR_SECRET_KEY=[a-zA-Z0-9_-]{43}=$' "$app/secrets"; then
        echo "Missing or damaged secrets. Restore the backup." >&2
        return 1
    fi
    if image_has_office; then
        compose up -d --wait --wait-timeout 120
    else
        # A rollback to a version without the office service must still start the app.
        compose stop office >/dev/null 2>&1 || true
        compose rm -f office >/dev/null 2>&1 || true
        compose up -d --wait --wait-timeout 120 app
        if [[ -f $app/tunnel ]]; then
            compose up -d cloudflared
        fi
    fi
}

# Work only on a private copy. SQLite replays committed WAL frames when it opens
# the database. A checkpoint leaves one self-contained file for each profile.
check_copy() {
    python3 - "$1" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

copy = Path(sys.argv[1])
if not (copy / "secrets").is_file():
    raise SystemExit("The copy has no secrets file.")
for path in copy.rglob("*"):
    # SQLite also opens side files (-wal, -shm and -journal) by name.
    if path.is_symlink() or not (path.is_dir() or path.is_file()):
        raise SystemExit("The copy contains links or special files.")
for path in copy.rglob("*.db"):
    with closing(sqlite3.connect(path)) as db:
        if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise SystemExit("Could not checkpoint the backup.")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise SystemExit("Database check failed.")
    print("Checked", ascii(str(path.relative_to(copy))))
PY
}
