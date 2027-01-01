#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"

# Only this container writes its files. Freeze it just for the local copy, including
# every database's WAL. Verify the copy and encrypt it after the app is running again.
backup_all() (
    set -e
    restic cat config >/dev/null
    local stage paused="" dir id
    stage=$(mktemp -d "$root/backup.XXXXXX")
    trap 'if [[ -n $paused ]]; then docker unpause "$paused"; fi; rm -rf -- "$stage"' EXIT
    mkdir "$stage/people"
    for dir in "$people"/*; do
        [[ -d $dir ]] || continue
        person "${dir##*/}"
        id=$(compose ps -a -q app)
        if [[ -n $id && $(docker inspect -f '{{.State.Running}}' "$id") == true ]]; then
            docker pause "$id" >/dev/null
            paused=$id
        fi
        cp -a --reflink=auto "$dir" "$stage/people/"
        if [[ -n $paused ]]; then
            docker unpause "$paused" >/dev/null
            paused=""
        fi
    done
    cd "$stage"
    check_copy people
    restic backup --tag resumetailor people
    restic check --read-data
    restic forget --tag resumetailor --group-by tags --keep-daily 7 --keep-weekly 4 --prune
)

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    lock_server
    backup_all
fi
