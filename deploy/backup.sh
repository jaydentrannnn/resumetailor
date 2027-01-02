#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"

# Only this container writes its files. Freeze it just for the local copy, including
# every database's WAL. Verify the copy and encrypt it after the app is running again.
backup_app() (
    set -e
    local stage="" paused="" damaged="" id
    finish_backup() {
        local result=$?
        if [[ -n $paused ]]; then docker unpause "$paused" || result=1; fi
        if [[ -n $stage ]]; then rm -rf -- "$stage" || result=1; fi
        # shellcheck disable=SC2086  # one argument for each account
        python3 -I "$deploy/host.py" backup-result "$result" $damaged
        exit "$result"
    }
    trap finish_backup EXIT
    mountpoint -q /mnt/rt-backup || die "The backup disk is missing."
    restic cat config >/dev/null
    # A power cut can leave an unencrypted copy behind. The lock makes it ours to remove.
    rm -rf -- "$root"/backup.??????
    stage=$(mktemp -d "$root/backup.XXXXXX")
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
    check_files "$stage/app"
    [[ -f $stage/app/secrets ]] || die "The copy has no secrets file."
    # One person's damaged database must not stop everyone's backup. The admin page says so.
    damaged=$(check_databases "$stage/app")
    cd "$stage"
    restic backup --tag resumetailor app
    restic check --read-data
    restic forget --tag resumetailor --group-by tags --keep-daily 7 --keep-weekly 4 --prune
)

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    lock_server
    [[ -d $app ]] || die "Run setup.sh first."
    backup_app
fi
