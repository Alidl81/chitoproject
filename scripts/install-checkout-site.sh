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
assets=(site.css site.js mascot.webp badge.webp vazirmatn.woff2)
for file in site/checkout/index.html site/checkout/Caddyfile app/static/checkout.css "${assets[@]/#/site/checkout/assets/}"; do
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

install -d -m 0755 "$site_dir"
if [[ -e "$site_dir/current" && ! -L "$site_dir/current" ]]; then
    fail "$site_dir/current must be a symbolic link."
fi
previous=$(readlink -- "$site_dir/current" || true)
config_changed=0
switched=0
release=''
link_dir=$(mktemp -d "$site_dir/.link.XXXXXX")
cleanup() {
    local code=$?
    trap - EXIT
    if ((code != 0)); then
        if ((config_changed)); then
            if [[ -f "$link_dir/original.caddy" ]]; then
                cp -a -- "$link_dir/original.caddy" "$caddy_site"
            else
                rm -f -- "$caddy_site"
            fi
        fi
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

install -m 0644 "$source_dir/site/checkout/Caddyfile" "$link_dir/new.caddy"
public_https=0
if [[ -f /var/backups/chitoproject-domain-443/installed ]]; then
    systemctl is-active --quiet chitoproject-checkout-proxy.service || fail 'The installed HTTPS proxy is inactive.'
    sed -i 's|redir https://chitoproject.ir:9443|redir https://chitoproject.ir|' "$link_dir/new.caddy"
    public_https=1
fi
if [[ -e "$caddy_site" ]]; then
    [[ -f "$caddy_site" && ! -L "$caddy_site" ]] || fail "Expected a regular configuration at $caddy_site."
    if ! cmp -s "$link_dir/new.caddy" "$caddy_site"; then
        read -r config_hash _ < <(sha256sum < "$caddy_site")
        case "$config_hash" in
            6553be2c7adefc0d44d96b29dcb3548a2bda26bff2fe5558622bfcad9ceae0d9|            582fea7ed96061e60f62c92bf7dfea71e928472d39d02cbc3fc3113a38717c47|            9bea0a69105a4e949bbd6bf097c88b0c95b36fd3328cd7a0a044fad5d7dbae80) ;;
            *) fail "A different site configuration exists at $caddy_site." ;;
        esac
    fi
    cp -a -- "$caddy_site" "$link_dir/original.caddy"
fi

release=$(mktemp -d "$site_dir/release.XXXXXX")
chmod 0755 "$release"
install -d -m 0755 "$release/static" "$release/assets"
install -m 0644 "$source_dir/site/checkout/index.html" "$release/index.html"
install -m 0644 "$source_dir/app/static/checkout.css" "$release/static/checkout.css"
for asset in "${assets[@]}"; do
    install -m 0644 "$source_dir/site/checkout/assets/$asset" "$release/assets/$asset"
done
if ! cmp -s "$link_dir/new.caddy" "$caddy_site"; then
    config_changed=1
    install -m 0644 "$link_dir/new.caddy" "$caddy_site"
fi
caddy validate --config "$caddy_config" --adapter caddyfile
systemctl reload caddy.service
ln -s -- "$release" "$link_dir/current"
mv -Tf -- "$link_dir/current" "$site_dir/current"
switched=1

if ((public_https)); then
    printf 'Caddy loaded the standalone site. Test https://%s/.\n' "$domain"
    exit
fi
printf 'Caddy loaded the standalone site. Test https://%s:9443/ after certificate issuance.\n' "$domain"
