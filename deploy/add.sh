#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
[[ $# == 3 ]] || die "Usage: add.sh name port hostname"
check_name "$1"
check_address "$2" "$3"
lock_server
nft list table inet resumetailor >/dev/null || die "Install the firewall first."
dir=$people/$1
if [[ -e $dir ]]; then
    [[ $(<"$dir/address") == "$2 $3" ]] || die "This name already has another address."
else
    for address in "$people"/*/address; do
        [[ -f $address ]] || continue
        read -r port host < "$address"
        [[ $port != "$2" && $host != "$3" ]] || die "Port or host already in use."
    done
    # Rename only after both secrets and all the mounts are ready.
    tmp=$(mktemp -d "$root/new.XXXXXX")
    install -d -m 700 -o 1000 -g 1000 "$tmp"/{data,templates,output,cache}
    printf '%s %s\n' "$2" "$3" > "$tmp/address"
    python3 -c '
import base64, secrets
print("RESUME_TAILOR_TOKEN=" + secrets.token_hex(32))
print("RESUME_TAILOR_SECRET_KEY=" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
' > "$tmp/secrets"
    mv -T "$tmp" "$dir"
fi
person "$1"
start_person
[[ -t 1 ]] || die "Use a private terminal to see the connection code."
if [[ $RT_HOST != *.ts.net ]]; then
    read -rs -p "Cloudflare Access client ID: " client
    echo
    read -rs -p "Cloudflare Access client secret: " secret
    echo
    [[ -n $client && -n $secret ]] || die "Both Access values are required."
fi
echo "Copy this private code to Settings > Home server."
{
    sed -n 's/^RESUME_TAILOR_TOKEN=//p' "$dir/secrets"
    if [[ $RT_HOST != *.ts.net ]]; then printf '%s\n' "$client" "$secret"; fi
} | compose exec -T app python -m resume_tailor.link.settings "https://$RT_HOST"
