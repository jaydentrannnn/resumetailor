#!/usr/bin/env bash
# Add people and make their sign-ins: add, list, link, code, pause, resume, sign-out.
source "$(dirname "$0")/common.sh"
(( EUID == 0 )) || die "Run with sudo."
[[ $# != 0 ]] || die "Usage: accounts.sh add|list|link|code|pause|resume|sign-out [name]"
if [[ $1 == link || $1 == code ]]; then
    [[ $# == 2 ]] || die "Usage: accounts.sh $1 name"
    [[ -t 1 ]] || die "Use a private terminal. This opens someone's account."
    set -- "$@" "https://$(sed -n 's/^RESUME_TAILOR_ALLOWED_HOSTS=//p' "$app/address")"
fi
accounts "$@"
