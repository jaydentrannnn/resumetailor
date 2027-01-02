#!/usr/bin/env bash
# Install or refresh the two timers and the request watcher.
source "$(dirname "$0")/common.sh"
lock_server
install -m 644 "$deploy"/resumetailor-{host,backup}.{timer,service} \
    "$deploy/resumetailor-host.path" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now resumetailor-backup.timer resumetailor-host.timer resumetailor-host.path
systemctl list-timers resumetailor-backup.timer resumetailor-host.timer
