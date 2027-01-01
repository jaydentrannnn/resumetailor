#!/usr/bin/env bash
source "$(dirname "$0")/backup.sh"
lock_server
nft list table inet resumetailor >/dev/null || die "Install the firewall first."
docker build -t "$image:candidate" "$deploy/.."
backup_all
docker tag "$image:current" "$image:previous"
docker tag "$image:candidate" "$image:current"
changed=()
for dir in "$people"/*; do
    [[ -d $dir ]] || continue
    person "${dir##*/}"
    changed+=("${dir##*/}")
    if ! start_person; then
        echo "Update failed for ${dir##*/}. Returning to the previous image." >&2
        docker tag "$image:previous" "$image:current"
        for name in "${changed[@]}"; do
            person "$name"
            start_person || echo "Check $name. You may need the pre-update backup." >&2
        done
        exit 1
    fi
done
echo "All copies are healthy."
