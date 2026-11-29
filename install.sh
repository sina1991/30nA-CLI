#!/usr/bin/env bash
set -euo pipefail

REPOSITORY=https://github.com/sina1991/30nA-CLI.git

fail() { echo "30na installer: $*" >&2; exit 1; }

platform_setup() {
    python_bin=$(command -v python3 || true)
    ubuntu=false
    if [[ -r /etc/os-release ]]; then
        . /etc/os-release
        if [[ ${ID:-} == ubuntu ]]; then
            ubuntu=true
            python_bin=/usr/bin/python3
        fi
    fi
}

ready() {
    [[ -x "$python_bin" ]] &&
        "$python_bin" -c 'import sys, sqlite3, curses, tkinter, tkinter.ttk; sys.exit(sys.version_info < (3, 10))' &&
        command -v nano >/dev/null &&
        command -v git >/dev/null &&
        command -v ssh >/dev/null &&
        command -v ssh-keygen >/dev/null &&
        command -v ssh-copy-id >/dev/null &&
        command -v ss >/dev/null &&
        { ! "$ubuntu" || command -v xauth >/dev/null; }
}

apt_prepare() {
    local -a elevate=() missing=()
    local package
    if (( EUID != 0 )); then
        command -v sudo >/dev/null || fail "Run as root or install sudo."
        elevate=(sudo)
    fi
    # Refresh package indexes; install missing prerequisites only, not a
    # distribution upgrade or an indiscriminate upgrade of running services.
    "${elevate[@]}" apt-get update
    for package in "$@"; do
        if [[ $(dpkg-query -W -f='${Status}' "$package" 2>/dev/null || true) != "install ok installed" ]]; then
            missing+=("$package")
        fi
    done
    if (( ${#missing[@]} )); then
        "${elevate[@]}" env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
            apt-get install -y --no-install-recommends "${missing[@]}"
    fi
}

check_sshd() {
    # Fresh installs may not have created the volatile privsep directory yet.
    [[ -d /run/sshd ]] || install -d -m 0755 /run/sshd
    /usr/sbin/sshd -t
}

prepare_ssh() {
    command -v systemctl >/dev/null || fail "systemd is required for the SSH server."
    check_sshd
    # Preserve Ubuntu's socket activation and existing active SSH sessions.
    if systemctl is-active --quiet ssh.socket; then
        systemctl is-enabled --quiet ssh.socket || systemctl enable ssh.socket
    elif systemctl is-active --quiet ssh.service; then
        systemctl is-enabled --quiet ssh.service || systemctl enable ssh.service
    else
        systemctl enable --now ssh.service
    fi
    if ! systemctl is-active --quiet ssh.socket && ! systemctl is-active --quiet ssh.service; then
        fail "SSH server activation was not confirmed."
    fi
    echo "SSH server ready (existing active service not restarted)."
}

prepare_keys() {
    # Only the root operator's existing files, never downloaded keys.
    (cd "$1" && PYTHONDONTWRITEBYTECODE=1 "$python_bin" - <<'PY'
import os
from pathlib import Path
import stat
from thirtyna.ssh_identity import import_identity

home = Path("/root")
source = home / "30na_windows"
public = source.with_suffix(".pub")
present = [p.exists() or p.is_symlink() for p in (source, public)]
if not any(present):
    print("NOTICE: no legacy key pair; Host enrollment can prepare a management identity.")
elif not all(present):
    raise SystemExit("Incomplete /root/30na_windows key pair; supply both files.")
else:
    try:
        for path, mode in ((source, 0o600), (public, 0o644)):
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1:
                    raise RuntimeError("Key must be a root-owned regular file without additional hard links")
                os.fchmod(fd, mode)
            finally:
                os.close(fd)
        import_identity(home)
        print("Management key pair validated and copied locally.")
    except (OSError, RuntimeError) as exc:
        raise SystemExit("Management key preparation failed: " + str(exc))
PY
    )
}

bootstrap_checkout() {
    local checkout="$1"
    if [[ -e "$checkout" || -L "$checkout" ]]; then
        [[ ! -L "$checkout" && -d "$checkout/.git" && ! -L "$checkout/.git" ]] || fail "Existing checkout path is not an ordinary Git checkout."
        [[ $(git -C "$checkout" remote get-url origin) == "$REPOSITORY" ]] || fail "Existing checkout has a different origin."
        [[ $(git -C "$checkout" branch --show-current) == main ]] || fail "Existing checkout is not on main."
        [[ -z $(git -C "$checkout" status --porcelain) ]] || fail "Existing checkout has local changes."
        git -C "$checkout" pull --ff-only origin main
        [[ $(git -C "$checkout" rev-parse HEAD) == "$(git -C "$checkout" rev-parse origin/main)" ]] || fail "Existing checkout is not exactly origin/main."
    else
        git clone --branch main --single-branch "$REPOSITORY" "$checkout"
    fi
}

select_web_port() {
    "$python_bin" - "$1" "$2" <<'PYPORT'
import socket
import sys

preferred = int(sys.argv[1])
candidates = (preferred,) if sys.argv[2] == "strict" else range(9443, 9544)
for port in candidates:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind(("0.0.0.0", port))
        except OSError:
            continue
        print(port)
        break
else:
    sys.exit("No available web panel port among the requested candidates.")
PYPORT
}

prepare_web() (
    set -e
    umask 077
    local config=/etc/30na/web unit=/etc/systemd/system/30na-web.service
    local port=${THIRTYNA_WEB_PORT:-} previous= address names work response attempt public_ip interface_ips panel_ip
    install -d -m 0700 -- "$config"
    exec 9>"$config/.install.lock"
    flock -x 9
    if [[ -f $unit ]]; then
        previous=$(sed -n 's/^Environment=THIRTYNA_WEB_PORT=//p' "$unit")
    fi
    port=${port:-${previous:-9443}}
    [[ $port =~ ^[1-9][0-9]{0,4}$ && $port -le 65535 ]] || fail "Invalid THIRTYNA_WEB_PORT."
    if [[ $port != "$previous" ]] || ! systemctl is-active --quiet 30na-web.service; then
        if [[ -n ${THIRTYNA_WEB_PORT:-} || -n $previous ]]; then
            select_web_port "$port" strict >/dev/null || fail "Requested Web Panel port $port is unavailable."
        else
            port=$(select_web_port 9443 auto) || fail "Set THIRTYNA_WEB_PORT to an available port."
        fi
    fi
    work=$(mktemp -d "$config/.install.XXXXXXXX")
    trap 'rm -rf -- "$work"' EXIT
    if [[ ! -e "$config/password" ]]; then
        openssl rand -hex 32 > "$work/password"
        mv -- "$work/password" "$config/password"
    fi
    interface_ips=$(hostname -I || true)
    public_ip=$("$python_bin" - "${THIRTYNA_WEB_PUBLIC_IP:-}" "$interface_ips" <<'PYIP'
from ipaddress import IPv4Address
import sys

if sys.argv[1]:
    print(IPv4Address(sys.argv[1]))
else:
    for value in sys.argv[2].split():
        try:
            address = IPv4Address(value)
        except ValueError:
            continue
        if address.is_global and not address.is_multicast:
            print(address)
            break
PYIP
    )
    panel_ip=${public_ip:-127.0.0.1}
    if [[ ! -s "$config/cert.pem" || ! -s "$config/key.pem" ]]; then
        names=IP:127.0.0.1
        for address in $interface_ips; do
            [[ $address =~ ^[0-9.]+$ ]] && names+=,IP:"$address"
        done
        if [[ -n $public_ip ]]; then
            names+=,IP:"$public_ip"
        fi
        openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 365 \
            -subj /CN=30na-web -addext "subjectAltName=$names" \
            -keyout "$work/key.pem" -out "$work/cert.pem" >/dev/null 2>&1
        mv -- "$work/key.pem" "$config/key.pem"
        mv -- "$work/cert.pem" "$config/cert.pem"
        echo "TLS: Generated a self-signed certificate."
    else
        echo "TLS: Using the existing certificate and key."
    fi
    chmod 600 "$config/password" "$config/key.pem" "$config/cert.pem"
    local pin
    pin=$(openssl x509 -in "$config/cert.pem" -pubkey -noout |
        openssl pkey -pubin -outform DER | openssl dgst -sha256 -binary | openssl base64 -A)
    cat > "$work/30na-web.service" <<EOF
[Unit]
Description=30na HTTPS Web Panel
After=network-online.target
Wants=network-online.target

[Service]
Type=exec
Environment=THIRTYNA_WEB_PORT=$port
Environment=HOME=/root
WorkingDirectory=/root
UMask=0077
ExecStart=/usr/local/bin/30na -web -run
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
    install -m 0644 -- "$work/30na-web.service" "$unit"
    systemctl daemon-reload
    systemctl enable 30na-web.service
    systemctl restart 30na-web.service
    for attempt in 1 2 3 4 5; do
        response=$(curl -qk --pinnedpubkey "sha256//$pin" --noproxy '*' -s --max-time 2 -o /dev/null -w '%{http_code}' \
            "https://127.0.0.1:$port/" || true)
        [[ $response != 401 ]] || break
        sleep 1
    done
    [[ $response == 401 ]] && systemctl is-active --quiet 30na-web.service || fail "Web Panel failed to listen on port $port. Check journalctl -u 30na-web.service."
    echo "Web Panel URL: https://$panel_ip:$port/"
    if [[ -z $public_ip ]]; then
        echo "No public IPv4 found on the interfaces. For NAT, set THIRTYNA_WEB_PUBLIC_IP to the inbound address."
    fi
    echo "Web Panel login: admin (password file: $config/password)"
    openssl x509 -in "$config/cert.pem" -noout -fingerprint -sha256
)

main() {
    platform_setup
    local src prefix dest release revision
    local -a packages=(git ca-certificates curl openssl python3 python3-tk libpython3-stdlib openssh-client iproute2 nano ncurses-base xauth)
    src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
    if [[ ${1:-} == --bootstrap ]]; then
        [[ $# == 1 && $EUID == 0 ]] || fail "--bootstrap requires root and no additional arguments."
        [[ ${INSTALL_DEPS:-1} == 1 ]] || fail "--bootstrap requires dependency preparation."
        "$ubuntu" || fail "--bootstrap currently supports Ubuntu."
        if ! command -v git >/dev/null || [[ $(dpkg-query -W -f='${Status}' ca-certificates 2>/dev/null || true) != "install ok installed" ]]; then
            apt_prepare git ca-certificates
        fi
        bootstrap_checkout /root/30nA-CLI
        exec bash /root/30nA-CLI/install.sh
    fi
    [[ $# == 0 ]] || fail "Use ./install.sh or --bootstrap."
    [[ -f "$src/30na" && -d "$src/thirtyna" ]] || fail "Standalone installer requires --bootstrap."
    [[ ${INSTALL_DEPS:-1} == 0 || ${INSTALL_DEPS:-1} == 1 ]] || fail "INSTALL_DEPS must be 0 or 1."
    if [[ ${INSTALL_DEPS:-1} == 1 ]] && "$ubuntu"; then
        if (( EUID == 0 )); then
            packages+=(openssh-server)
        fi
        apt_prepare "${packages[@]}"
    fi
    ready || fail "Requires Python 3.10+ with sqlite3, curses and Tk/ttk, Git, nano, OpenSSH client/key tools, iproute2 and (Ubuntu) xauth."
    if [[ ${INSTALL_DEPS:-1} == 1 ]] && "$ubuntu" && (( EUID == 0 )); then
        prepare_ssh
        prepare_keys "$src"
    fi

    prefix=${PREFIX:-/usr/local}
    mkdir -p -- "$prefix/bin" "$prefix/lib/30na"
    dest=$(cd -- "$prefix/lib/30na" && pwd)
    release=$(mktemp -d "$dest/release.XXXXXXXX")
    cp -R -- "$src/thirtyna" "$src/30na" "$release/"
    # Record the exact Git revision when available.
    if [[ -e "$src/.git" ]] && command -v git >/dev/null; then
        revision=$(git -C "$src" rev-parse HEAD)
        if [[ "$revision" =~ ^[0-9a-f]{40}$ ]] && [[ -z $(git -C "$src" status --porcelain) ]]; then
            printf '%s\n' "$revision" > "$release/.revision"
        fi
    fi
    sed -i "1c\\#!$python_bin" "$release/30na"
    chmod -R a+rX "$release"
    chmod 755 "$release"
    PYTHONDONTWRITEBYTECODE=1 "$release/30na" -help >/dev/null
    ln -s -- "$release/30na" "$release/launcher"
    mv -Tf -- "$release/launcher" "$prefix/bin/30na"
    if [[ ${INSTALL_DEPS:-1} == 1 && $prefix == /usr/local ]]; then
        if "$ubuntu" && (( EUID == 0 )); then
            prepare_web
        fi
        local telegram_check=-install-check
        [[ ${THIRTYNA_REMOTE_INSTALL:-0} != 1 ]] || telegram_check=-remote-install-check
        if [[ $telegram_check == -install-check && -t 0 ]]; then
            "$prefix/bin/30na" -telegram "$telegram_check" </dev/tty || echo "Telegram Bot setup incomplete." >&2
        else
            "$prefix/bin/30na" -telegram "$telegram_check" || echo "Telegram Bot setup incomplete." >&2
        fi
    fi
    echo "Installed $prefix/bin/30na using $python_bin."
    [[ ! -f "$release/.revision" ]] || echo "Revision: $(cat "$release/.revision")"
    if [[ -z ${DISPLAY:-} ]]; then
        echo "Interactive SSH: -gui opens the fullscreen terminal interface."
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
