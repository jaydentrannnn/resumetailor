#!/usr/bin/env bash
# Add people and make their sign-ins: add, list, link, code, pause, resume, sign-out.
source "$(dirname "$0")/common.sh"
(( EUID == 0 )) || die "Run with sudo."
[[ $# != 0 ]] || die "Usage: accounts.sh add|list|link|code|pause|resume|sign-out [name]"
if [[ $1 == link || $1 == code ]]; then
    [[ $# == 2 || ( $# == 3 && $3 == --public ) ]] || die "Usage: accounts.sh $1 name [--public]"
    [[ -t 1 ]] || die "Use a private terminal. This opens someone's account."
    name=$(private_name)
    if [[ $# == 3 ]]; then
        [[ -f $app/tunnel ]] || die "Run public.sh first."
        name=$(public_name)
    fi
    check_host "$name"
    if [[ $# == 3 && $1 == code ]]; then
        # The code and the service credential never go through a command argument.
        accounts code "$2" "https://$name" | compose exec -T app python -c '
import os, sys
from dataclasses import replace
from resume_tailor.link.settings import make_code, read_code
print(make_code(replace(read_code(sys.stdin.read().strip()),
    access_id=os.environ["RESUME_TAILOR_ACCESS_CLIENT_ID"],
    access_secret=os.environ["RESUME_TAILOR_ACCESS_CLIENT_SECRET"])))
'
        exit
    fi
    set -- "$1" "$2" "https://$name"
fi
accounts "$@"
