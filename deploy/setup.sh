#!/usr/bin/env bash
# First start, and every later "show me the code again". It never replaces a token or key.
source "$(dirname "$0")/common.sh"
[[ $# == 1 ]] || die "Usage: setup.sh address"
check_host "$1"
[[ -t 1 ]] || die "Use a private terminal to see the connection code."
lock_server
check_firewall
docker image inspect "$image:current" >/dev/null 2>&1 ||
    docker build -t "$image:current" "$deploy/.."
if [[ ! -e $app ]]; then
    # Rename only after the folders and both secrets are ready.
    tmp=$(mktemp -d "$root/new.XXXXXX")
    install -d -m 700 -o 1000 -g 1000 "$tmp"/{data,templates,output,cache}
    python3 -c '
import base64, secrets
print("RESUME_TAILOR_TOKEN=" + secrets.token_hex(32))
print("RESUME_TAILOR_SECRET_KEY=" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
' > "$tmp/secrets"
    mv -T "$tmp" "$app"
fi
printf 'RESUME_TAILOR_ALLOWED_HOSTS=%s\n' "$1" > "$app/address"
start_app
echo "Your private connection code:"
sed -n 's/^RESUME_TAILOR_TOKEN=//p' "$app/secrets" |
    compose exec -T app python -m resume_tailor.link.settings "https://$1"
