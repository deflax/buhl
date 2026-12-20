WEB_CADDY_CONFIG=/etc/caddy/Caddyfile
WEB_CA_CERT=/var/lib/caddy/buhl/pki/authorities/local/root.crt
WEB_BOOT_CERT=/boot/firmware/buhl-local-ca.crt

web_validate_host() {
  local host=$1
  local label='[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?'
  local pattern="^($label\\.)*$label\$"
  if [[ ${#host} -gt 253 || ! $host =~ $pattern ]]; then
    echo "ERROR: WEB_HOST must be a hostname or reserved IPv4 address without a port" >&2
    return 1
  fi
}

web_login_hash() {
  local file=$1 bcrypt='^pi:\$2[aby]\$1[0-4]\$[./a-zA-Z0-9]{53}$'
  local -a lines
  # htpasswd -n prints an extra newline after the login record.
  if ! [[ -f $file ]] || ! mapfile -t lines < "$file" ||
     [[ ! ${lines[0]:-} =~ $bcrypt || ${#lines[@]} -gt 2 || -n ${lines[1]:-} ]]; then
    echo "ERROR: WEB_AUTH_PATH must contain one pi bcrypt login (use htpasswd -nBC 12 pi)" >&2
    return 1
  fi
  printf '%s\n' "${lines[0]#pi:}"
}

web_caddyfile() {
  local host=$1 hash=$2
  cat <<EOF
{
	admin off
	auto_https disable_redirects
	skip_install_trust
	storage file_system {
		root /var/lib/caddy/buhl
	}
	pki {
		ca local {
			name "buhl ($host)"
		}
	}
}

https://$host {
	tls internal
	basicauth bcrypt "buhl" {
		pi $hash
	}
	handle /terminal/* {
		reverse_proxy unix//run/buhl-terminal/ttyd.sock {
			header_up -Authorization
		}
	}
	handle {
		reverse_proxy 127.0.0.1:8420 {
			header_up -Authorization
		}
	}
}
EOF
}

web_install_gateway() (
  local config=$1 staged
  staged=$(mktemp /etc/caddy/.buhl.XXXXXXXX) || return 1
  trap 'rm -f -- "$staged"' EXIT
  install -d -m 0700 -o caddy -g caddy /var/lib/caddy/buhl &&
  install -m 0640 -o root -g caddy "$config" "$staged" &&
  runuser -u caddy -- /usr/bin/caddy validate --config "$staged" --adapter caddyfile &&
  cp --no-preserve=mode "$WEB_CA_CERT" "$WEB_BOOT_CERT" &&
  mv -fT -- "$staged" "$WEB_CADDY_CONFIG"
)

web_systemd_overrides() {
  local host=$2 units="$1/etc/systemd/system"
  printf '[Service]\nEnvironment=VCPI_WEB_TERMINAL_URL=https://%s/terminal/\n' "$host" |
    install -Dm0644 /dev/stdin "$units/payload.service.d/terminal-https.conf" &&
  # In HTTPS mode only Caddy can reach ttyd; leave no TCP bypass on loopback.
  printf '[Service]\nGroup=caddy\nRuntimeDirectory=buhl-terminal\nRuntimeDirectoryMode=0750\nUMask=0007\nEnvironment=TTYD_INTERFACE=/run/buhl-terminal/ttyd.sock\n' |
    install -Dm0644 /dev/stdin "$units/buhl-terminal.service.d/https.conf" &&
  # Caddy's admin API is disabled; configuration changes require a restart.
  printf '[Service]\nExecReload=\n' |
    install -Dm0644 /dev/stdin "$units/caddy.service.d/buhl.conf"
}
