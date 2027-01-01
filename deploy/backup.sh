#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"

# Only this container writes its files. Freeze it just for the local copy, including
# every database's WAL. Verify the copy and encrypt it after the app is running again.
backup_app() (
    set -e
    restic cat config >/dev/null
    local stage paused="" id
    # A power cut can leave an unencrypted copy behind. The lock makes it ours to remove.
    rm -rf -- "$root"/backup.??????
    stage=$(mktemp -d "$root/backup.XXXXXX")
    trap 'if [[ -n $paused ]]; then docker unpause "$paused"; fi; rm -rf -- "$stage"' EXIT
    id=$(compose ps -q app)
    if [[ -n $id ]]; then
        paused=$id
        docker pause "$id" >/dev/null
    fi
    cp -a --reflink=auto "$app" "$stage/app"
    if [[ -n $paused ]]; then
        docker unpause "$paused" >/dev/null
        paused=""
    fi
    cd "$stage"
    check_copy app
    restic backup --tag resumetailor app
    restic check --read-data
    restic forget --tag resumetailor --group-by tags --keep-daily 7 --keep-weekly 4 --prune
)

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    lock_server
    [[ -d $app ]] || die "Run setup.sh first."
    backup_app
fi
