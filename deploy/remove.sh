#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
[[ $# == 1 ]] || die "Usage: remove.sh name"
check_name "$1"
lock_server
[[ -d $people/$1 ]] || { echo "Already absent."; exit 0; }
person "$1"
read -r -p "Stop $1 and move the files aside? Type the name to continue: " answer
[[ $answer == "$1" ]] || die "Cancelled."
compose down
archive=$(mktemp -d "$root/removed.XXXXXX")
mv -T "$RT_PERSON" "$archive/$1"
echo "Files saved in $archive/$1"
