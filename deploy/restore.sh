#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
[[ $# == 1 || $# == 2 ]] || die "Usage: restore.sh empty-folder [snapshot-id]"
lock_server
[[ $1 == /* && ! -L $1 ]] || die "Use an absolute path to an empty folder."
mkdir -p -- "$1"
[[ -z $(find "$1" -mindepth 1 -print -quit) ]] || die "The folder is not empty."
chmod 700 "$1"
restic restore "${2:-latest}" --tag resumetailor --target "$1" --overwrite never --verify
check_copy "$1/people"
echo "Checked restored files in $1/people"
