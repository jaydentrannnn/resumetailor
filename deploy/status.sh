#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
(( EUID == 0 )) || die "Run with sudo."
compose ps -a
echo "Last backup:"
restic snapshots --no-lock --tag resumetailor --group-by tags --latest 1 || echo "No backup found." >&2
df -h "$root"
