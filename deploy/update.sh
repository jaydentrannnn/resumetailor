#!/usr/bin/env bash
source "$(dirname "$0")/backup.sh"
source "$deploy/rollback.sh"
lock_server
check_firewall
if [[ ! -d $app ]] || ! docker image inspect "$image:current" >/dev/null 2>&1; then
    die "Run setup.sh first. It builds the first image."
fi
docker build -t "$image:candidate" "$deploy/.."
if [[ $(docker image inspect -f '{{.Id}}' "$image:candidate") == \
      "$(docker image inspect -f '{{.Id}}' "$image:current")" ]]; then
    echo "This version is already installed."
    exit 0
fi
backup_app
docker tag "$image:current" "$image:previous"
docker tag "$image:candidate" "$image:current"
if ! start_app; then
    echo "The new version did not start. Going back to the previous one." >&2
    go_back yes
    exit 21
fi
echo "The new version is healthy."
