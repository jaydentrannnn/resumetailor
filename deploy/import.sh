#!/usr/bin/env bash
# Put a copy of someone's laptop data into their account, in place of what is there.
source "$(dirname "$0")/common.sh"
[[ $# == 2 && -f $2 ]] || die "Usage: import.sh name copy.tgz"
lock_server
check_firewall
id=$(accounts id "$1")
[[ $id =~ ^[0-9a-f]{16}$ ]] || die "There is no account with that name."
stage=$(mktemp -d "$root/import.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
tar -xzf "$2" -C "$stage" --no-same-owner
[[ -d $stage/data ]] || die "That file is not a copy of ResumeTailor data."
[[ -z $(find "$stage" ! -type d ! -type f -print -quit) ]] || die "The copy contains links."
chown -R 1000:1000 "$stage"
compose stop
# What the account held until now is kept beside the app, for you to delete later.
before=$root/before-import/$id-$(date +%Y%m%d-%H%M%S)
for name in data templates output cache; do
    mine=$app/$name/people/$id
    install -d -m 700 -o 1000 -g 1000 "$app/$name/people"
    if [[ -e $mine ]]; then
        mkdir -p "$before"
        mv -T "$mine" "$before/$name"
    fi
    if [[ -d $stage/$name ]]; then mv -T "$stage/$name" "$mine"; fi
done
as_them() { compose run --rm -T app python -m resume_tailor.accounts run "$1" "${@:2}"; }
# The copy names files by their Windows paths, and its template was measured with Word.
as_them "$1" resume_tailor.content.stored_paths
as_them "$1" resume_tailor.document.calibrate ||
    echo "Could not measure the template. Use Settings on the server page later." >&2
start_app
echo "Done. The old files of this account are in $before."
