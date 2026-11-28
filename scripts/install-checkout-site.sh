#!/usr/bin/env bash
set -euo pipefail
umask 022

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
readonly domain=chitoproject.ir ipv4=46.249.107.214
readonly caddy_config=/etc/caddy/Caddyfile
readonly caddy_site=/etc/caddy/conf.d/chitoproject-standalone.caddy
readonly site_dir=/var/www/chitoproject-site
readonly source_dir

fail() { printf '%s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || fail 'Run as root.'
[[ $# -eq 0 ]] || fail 'Usage: install-checkout-site.sh'
for file in site/checkout/index.html site/checkout/Caddyfile app/static/checkout.css; do
    [[ -f "$source_dir/$file" ]] || fail "Missing release file: $file"
done
resolved=$(getent ahostsv4 "$domain." | awk '{print $1}' | sort -u) || resolved=''
[[ "$resolved" == "$ipv4" ]] || fail "DNS is not ready: $domain must resolve to $ipv4."
systemctl is-active --quiet caddy.service || fail 'Caddy is not active.'
grep -Eq '^[[:space:]]*import[[:space:]]+/etc/caddy/conf\.d/\*\.caddy([[:space:]]|$)' "$caddy_config" \
    || fail 'Caddy does not import /etc/caddy/conf.d/*.caddy.'
exec 9>/run/lock/chitoproject-domain-443.lock
flock -n 9 || fail 'Another checkout domain operation is running.'
[[ ! -e /etc/caddy/conf.d/chitoproject-domain-443.caddy ]] \
    || fail 'The existing HTTPS/443 checkout configuration is present. Review it before adding another site.'

if [[ -e "$caddy_site" ]] && ! cmp -s "$source_dir/site/checkout/Caddyfile" "$caddy_site"; then
    fail "A different site configuration exists at $caddy_site."
fi

install -d -m 0755 "$site_dir"
if [[ -e "$site_dir/current" && ! -L "$site_dir/current" ]]; then
    fail "$site_dir/current must be a symbolic link."
fi
previous=$(readlink -- "$site_dir/current" || true)
config_added=0
switched=0
release=''
link_dir=$(mktemp -d "$site_dir/.link.XXXXXX")
cleanup() {
    local code=$?
    trap - EXIT
    if ((code != 0)); then
        if ((config_added)); then rm -f -- "$caddy_site"; fi
        if ((switched)); then
            if [[ -n "$previous" ]]; then
                ln -s -- "$previous" "$link_dir/current"
                mv -Tf -- "$link_dir/current" "$site_dir/current"
            else
                rm -f -- "$site_dir/current"
            fi
        fi
        if [[ -n "$release" ]]; then rm -rf -- "$release"; fi
    fi
    rm -rf -- "$link_dir"
    exit "$code"
}
trap cleanup EXIT

if ! cmp -s "$source_dir/site/checkout/index.html" "$site_dir/current/index.html" ||
   ! cmp -s "$source_dir/app/static/checkout.css" "$site_dir/current/static/checkout.css"; then
    release=$(mktemp -d "$site_dir/release.XXXXXX")
    chmod 0755 "$release"
    install -d -m 0755 "$release/static"
    install -m 0644 "$source_dir/site/checkout/index.html" "$release/index.html"
    install -m 0644 "$source_dir/app/static/checkout.css" "$release/static/checkout.css"
    ln -s -- "$release" "$link_dir/current"
    mv -Tf -- "$link_dir/current" "$site_dir/current"
    switched=1
fi

if [[ ! -e "$caddy_site" ]]; then
    config_added=1
    install -m 0644 "$source_dir/site/checkout/Caddyfile" "$caddy_site"
fi
caddy validate --config "$caddy_config" --adapter caddyfile
systemctl reload caddy.service

printf 'Caddy loaded the standalone site. Test https://%s:9443/ after certificate issuance.\n' "$domain"
