#!/usr/bin/env bash
# Add people and make their sign-ins: add, list, link, code, pause, resume, sign-out.
source "$(dirname "$0")/common.sh"
(( EUID == 0 )) || die "Run with sudo."
[[ $# != 0 ]] || die "Usage: accounts.sh add|list|link|code|pause|resume|sign-out [name]"
if [[ $1 == link || $1 == code ]]; then
    # A link only works over Tailscale: on the public address Cloudflare signs people in.
    [[ $# == 2 || ( $# == 3 && $1 == code && $3 == --public ) ]] ||
        die "Usage: accounts.sh link name, or accounts.sh code name [--public]"
    [[ -t 1 ]] || die "Use a private terminal. This opens someone's account."
    name=$(private_name)
    if [[ $# == 3 ]]; then
        [[ -f $app/tunnel ]] || die "Run public.sh first."
        name=$(public_name)
    fi
    check_host "$name"
    set -- "$1" "$2" "https://$name"
fi
accounts "$@"
