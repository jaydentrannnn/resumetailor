#!/usr/bin/env bash
# First start. Run it again after a restore or to change the address: it never replaces
# the key, an account or a laptop code.
source "$(dirname "$0")/common.sh"
[[ $# == 1 ]] || die "Usage: setup.sh address"
check_host "$1"
lock_server
check_firewall
bash "$deploy/prepare.sh"
docker image inspect "$image:current" >/dev/null 2>&1 ||
    docker build -t "$image:current" "$deploy/.."
if [[ ! -e $app ]]; then
    # Rename only after the folders and the key are ready.
    tmp=$(mktemp -d "$root/new.XXXXXX")
    install -d -m 700 -o 1000 -g 1000 "$tmp"/{data,templates,output,cache}
    python3 -c '
import base64, secrets
print("RESUME_TAILOR_SECRET_KEY=" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
' > "$tmp/secrets"
    mv -T "$tmp" "$app"
fi
if [[ -f $app/tunnel ]]; then
    check_host "$(public_name)"
    sed -i "s/^RESUME_TAILOR_ALLOWED_HOSTS=[^,]*/RESUME_TAILOR_ALLOWED_HOSTS=$1/" "$app/address"
else
    printf 'RESUME_TAILOR_ALLOWED_HOSTS=%s\n' "$1" > "$app/address"
fi
start_app
echo "The app is running. Accounts on it:"
accounts list
