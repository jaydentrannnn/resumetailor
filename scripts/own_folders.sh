#!/bin/sh
# Runs as root before the app in docker-compose.yml. On Linux, Docker makes a missing folder
# as root, and so did older images with their files: give those to the app's user. Files of
# anybody else stay theirs.
set -eu
uid=$1 gid=$2
for name in data templates output; do
    # Docker Desktop on Windows: everybody can write, and looking at every file is slow.
    if [ -n "$(find "$name" -prune -perm -0002)" ]; then continue; fi
    find "$name" -uid 0 ! -perm -0002 -exec chown -h "$uid:$gid" {} +
    if ! setpriv --reuid "$uid" --regid "$gid" --clear-groups test -w "$name"; then
        owner=$(stat -c %u "$name") group=$(stat -c %g "$name")
        echo "The app cannot write to the $name folder, which belongs to user $owner." \
            "Add APP_UID=$owner and APP_GID=$group to .env, then start again." >&2
        exit 1
    fi
done
