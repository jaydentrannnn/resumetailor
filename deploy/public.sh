#!/usr/bin/env bash
# Turn on the second listener and the tunnel together, or replace their credentials.
source "$(dirname "$0")/common.sh"
[[ $# == 1 ]] || die "Usage: public.sh resume.example.com"
check_host "$1"
lock_server
check_firewall
private=$(private_name)
check_host "$private"
[[ $private != "$1" ]] || die "The public address must be different."

IFS= read -rp "Cloudflare team name (first part only): " team
[[ $team =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || die "Check the team name."
read_secret() {
    local value
    IFS= read -rsp "$1: " value
    echo >&2
    [[ $value =~ ^[a-zA-Z0-9_./+=-]+$ ]] || die "Paste just the value, without spaces or quotes."
    printf '%s' "$value"
}
aud=$(read_secret "Application Audience (AUD) Tag")
client=$(read_secret "Service token Client ID")
secret=$(read_secret "Service token Client Secret")
tunnel=$(read_secret "Tunnel token")

stage=$(mktemp -d "$root/public.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
{
    printf 'RESUME_TAILOR_ALLOWED_HOSTS=%s,%s\n' "$private" "$1"
    printf 'RESUME_TAILOR_PUBLIC_ADDRESS=https://%s\n' "$1"
    printf 'RESUME_TAILOR_PUBLIC_PORT=8081\n'
    printf 'RESUME_TAILOR_ACCESS_TEAM=%s\n' "$team"
    printf 'RESUME_TAILOR_ACCESS_AUD=%s\n' "$aud"
    printf 'RESUME_TAILOR_ACCESS_CLIENT_ID=%s\n' "$client"
    printf 'RESUME_TAILOR_ACCESS_CLIENT_SECRET=%s\n' "$secret"
} > "$stage/address"
printf 'TUNNEL_TOKEN=%s\n' "$tunnel" > "$stage/tunnel"
mv -T "$stage/address" "$app/address"
mv -T "$stage/tunnel" "$app/tunnel"
start_app
echo "Check the tunnel in Cloudflare, then open https://$1 in a private window."
