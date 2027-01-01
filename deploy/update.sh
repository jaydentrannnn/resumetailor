#!/usr/bin/env bash
source "$(dirname "$0")/backup.sh"
lock_server
check_firewall
if [[ ! -d $app ]] || ! docker image inspect "$image:current" >/dev/null 2>&1; then
    die "Run setup.sh first. It builds the first image."
fi
docker build -t "$image:candidate" "$deploy/.."
backup_app
docker tag "$image:current" "$image:previous"
docker tag "$image:candidate" "$image:current"
if ! start_app; then
    echo "The new version did not start. Going back to the previous one." >&2
    docker tag "$image:previous" "$image:current"
    start_app || die "The previous version did not start either. You may need the backup made just now."
    die "The previous version is running again."
fi
echo "The new version is healthy."
