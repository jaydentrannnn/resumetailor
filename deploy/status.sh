#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
lock_server
for dir in "$people"/*; do
    [[ -d $dir ]] || continue
    person "${dir##*/}"
    echo "${dir##*/}  https://$RT_HOST  127.0.0.1:$RT_PORT"
    compose ps -a
done
