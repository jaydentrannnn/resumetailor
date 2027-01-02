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
    compose up -d --wait --wait-timeout 120
}

# A copy with a link could send a later step to a file outside it.
check_files() {
    [[ -z $(find "$1" ! -type d ! -type f -print -quit) ]] ||
        die "The copy contains links or special files."
}

# Make each database in a private copy one self-contained file, and check it. People choose
# the files in their folders, and opening a database can delete a file that the one beside
# it names. So root never opens one: the app's image does, and it sees only this copy.
# Prints the accounts whose own database is damaged.
check_databases() {
    local name mounts=()
    for name in data templates output cache; do
        if [[ -d $1/$name ]]; then mounts+=(-v "$1/$name:/check/$name"); fi
    done
    docker run --rm -i --network none --read-only --user 1000:1000 --cap-drop ALL \
        --security-opt no-new-privileges --memory 1g --tmpfs /tmp:rw,nosuid,nodev \
        "${mounts[@]}" "$image:current" python -I - < "$deploy/check_databases.py"
}
