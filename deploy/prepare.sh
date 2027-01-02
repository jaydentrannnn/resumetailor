#!/usr/bin/env bash
# Run before Docker restores containers at boot, and on the first setup.
source "$(dirname "$0")/common.sh"
install -d -m 700 "$root" "$root/inbox"
install -d -m 755 "$root/reports"
if ! mountpoint -q "$root/inbox"; then
    mount -t tmpfs -o size=1m,nr_inodes=64,nosuid,nodev,noexec,mode=0700 tmpfs "$root/inbox"
fi
install -d -m 770 -g 1000 "$root/inbox/requests"
