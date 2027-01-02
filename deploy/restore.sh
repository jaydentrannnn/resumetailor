#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
[[ $# == 1 || $# == 2 ]] || die "Usage: restore.sh empty-folder [snapshot-id]"
[[ $1 == /* && ! -L $1 ]] || die "Use an absolute path to an empty folder."
lock_server
mkdir -p -- "$1"
[[ -z $(find "$1" -mindepth 1 -print -quit) ]] || die "The folder is not empty."
chmod 700 "$1"
restic restore "${2:-latest}" --tag resumetailor --target "$1" --overwrite never --verify
# The databases were checked before this backup was stored, and --verify compared the files.
check_files "$1/app"
[[ -f $1/app/secrets ]] || die "The backup has no secrets file."
echo "Checked restored files in $1/app"
