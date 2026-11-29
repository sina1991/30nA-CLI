"""Install-time Telegram connectivity checks and the local bot worker."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

SWITCH = "-telegram"
NAME = "Telegram Bot and connection check"
HOST = "api.telegram.org"
CONFIG = Path("/etc/30na/bot-config.txt")
UNIT = Path("/etc/systemd/system/30na-telegram.service")
TUNNEL_UNIT = UNIT.with_name("30na-telegram-tunnel.service")


class TelegramError(RuntimeError):
    pass


def load_config(path, *, prepare=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise TelegramError("bot-config.txt must be an owned regular file with one link.")
        if prepare:
            os.fchmod(stream.fileno(), 0o600)
        elif info.st_mode & 0o077:
            raise TelegramError("bot-config.txt must be private.")
        values = {}
        for line in stream:
            line = line.strip()
            if line and not line.startswith("#"):
                key, sep, value = line.partition("=")
                if not sep:
                    raise TelegramError("Invalid line in bot-config.txt.")
                values[key.strip()] = value.strip()
    token = values.get("BOT_TOKEN", "")
    owner = values.get("OWNER_ID", "")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise TelegramError("Invalid BOT_TOKEN.")
    if not re.fullmatch(r"[1-9][0-9]{0,18}", owner):
        raise TelegramError("Invalid OWNER_ID.")
    ports = values.get("TUNNEL_PORTS", "18443").split()
    if any(not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535 for port in ports):
        raise TelegramError("TUNNEL_PORTS requires space-separated local TCP ports.")
    return token, int(owner), tuple(dict.fromkeys(map(int, ports)))


def request(port, method, token=None, **fields):
    polling = method == "getUpdates"
    args = ["curl", "-q", "--silent", "--noproxy", "*", "--connect-timeout", "4",
            "--max-time", "35" if polling else "7", "--write-out", "\n%{http_code}",
            "--config", "-"]
    if port:
        args += ["--connect-to", f"{HOST}:443:127.0.0.1:{port}"]
    url = f"https://{HOST}/"
    if token:
        url += f"bot{token}/{method}"
        args += ["--data", urlencode(fields)]
    try:
        result = subprocess.run(args, input=f'url = "{url}"\n', text=True,
                                capture_output=True, timeout=38 if polling else 9)
    except (OSError, subprocess.TimeoutExpired):
        raise TelegramError("HTTPS request failed.") from None
    body, _, status = result.stdout.rpartition("\n")
    if result.returncode or not status.isdigit() or status == "000":
        raise TelegramError("HTTPS request failed.")
    if not token:
        return int(status)
    if status != "200":
        raise TelegramError(f"Telegram HTTP {status}.")
    try:
        payload = json.loads(body)
        if payload["ok"] is True:
            return payload["result"]
    except (ValueError, KeyError, TypeError):
        pass
    raise TelegramError("Invalid Telegram response.")


def label(port):
    return f"SSH tunnel via 127.0.0.1:{port}" if port else "direct HTTPS"


def probe(routes):
    for port in routes:
        try:
            status = request(port, "")
            if 200 <= status < 400:
                return port
        except TelegramError:
            continue
    raise TelegramError("Telegram Bot API unreachable over direct HTTPS and configured tunnels.")


def validate(port, token, owner):
    request(port, "getMe", token)
    chat = request(port, "getChat", token, chat_id=owner)
    if chat.get("type") != "private" or chat.get("id") != owner:
        raise TelegramError("OWNER_ID must identify the owner's private bot chat.")


def config_path():
    # Prefer the operator home, beside the management keys.
    home = Path.home()
    for path in (home / "bot-config.txt", CONFIG, home / "iranVps/tgbot/bot-config.txt",
                 home / "xVps/tgbot/bot-config.txt"):
        if path.is_file():
            return path
    return CONFIG


def ask(question, default=""):
    try:
        return input(question).strip() or default
    except EOFError:
        return default


def confirm(question):
    while True:
        answer = ask(question).casefold()
        if answer in ("y", "yes"):
            return True
        if answer in ("", "n", "no"):
            return False
        print("Enter y or n.", flush=True)


def suggest_port(preferred):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind(("127.0.0.1", preferred))
        except OSError:
            listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def systemctl(*args):
    result = subprocess.run(["systemctl", *args], timeout=25)
    if result.returncode:
        raise TelegramError("systemctl failed: " + " ".join(args))


def remove_unit(path):
    try:
        systemctl("disable", "--now", path.name)
    finally:
        path.unlink(missing_ok=True)
        systemctl("daemon-reload")


def enable_unit(path, contents):
    with path.open("x", encoding="utf-8") as stream:
        stream.write(contents)
    try:
        systemctl("daemon-reload")
        systemctl("enable", "--now", path.name)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        remove_unit(path)
        raise


def provision_tunnel(preferred):
    host = ask("SSH relay hostname: ")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", host):
        raise TelegramError("Enter a valid SSH relay hostname.")
    port = suggest_port(preferred)
    if port != preferred:
        print(f"Local port {preferred} is busy. Suggested free port: {port}.")
    else:
        print(f"Local port {port} is available.")
    if not confirm(f"Create SSH tunnel via {host} on 127.0.0.1:{port}? [y/N] "):
        print("Telegram SSH tunnel creation declined.", flush=True)
        return None
    unit = (
        "[Unit]\nDescription=30na Telegram SSH tunnel\nAfter=network-online.target\n"
        "Wants=network-online.target\n\n[Service]\nType=simple\n"
        "ExecStart=/usr/bin/ssh -NT -o BatchMode=yes -o StrictHostKeyChecking=yes "
        "-o ExitOnForwardFailure=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 "
        "-o ServerAliveCountMax=3 -o ControlPath=none "
        f"-L 127.0.0.1:{port}:{HOST}:443 root@{host}\n"
        "Restart=on-failure\nRestartSec=5\n\n[Install]\nWantedBy=multi-user.target\n"
    )
    enable_unit(TUNNEL_UNIT, unit)
    return port


def setup(remote):
    interactive = not remote and sys.stdin.isatty()
    question = "Do you want to start Telegram Bot on this VPS? [y/N] "
    if interactive:
        selected = confirm(question)
    else:
        print(question + "n")
        selected = False

    if selected:
        print("Telegram setup accepted. Checking local configuration.", flush=True)
    else:
        print("Telegram Bot startup skipped.", flush=True)

    path = config_path()
    try:
        token, owner, ports = load_config(path, prepare=True)
    except FileNotFoundError:
        if selected:
            raise TelegramError(f"Telegram credentials not configured ({path}).") from None
        return
    if not selected:
        return
    if UNIT.exists():
        print("Telegram Bot service is already configured on this VPS.")
        return
    if os.geteuid() != 0 or not Path("/usr/local/bin/30na").is_file():
        raise TelegramError("Automatic service setup requires a root installation in /usr/local.")

    print("Checking Telegram Bot API over direct HTTPS and configured tunnels.", flush=True)
    provisioned_port = None
    try:
        try:
            port = probe((None, *ports))
        except TelegramError:
            print("Direct HTTPS and configured tunnels are unavailable.")
            provisioned_port = provision_tunnel(ports[0] if ports else 18443)
            if provisioned_port is None:
                return
            for attempt in range(3):
                try:
                    port = probe((provisioned_port,))
                    break
                except TelegramError:
                    if attempt == 2:
                        raise TelegramError(f"New tunnel failed. Check SSH access to the relay and journalctl -u {TUNNEL_UNIT.name}.") from None
                    time.sleep(1)
        print(f"Telegram Bot API reachable via {label(port)}.")
        validate(port, token, owner)
        print("Telegram Bot API token and private chat ID validated.")
        dependency = f"After={TUNNEL_UNIT.name}\n" if provisioned_port else ""
        environment = f"Environment=THIRTYNA_TELEGRAM_TUNNEL_PORT={provisioned_port}\n" if provisioned_port else ""
        unit = (
            "[Unit]\nDescription=30na Telegram Bot\nAfter=network-online.target\n"
            f"Wants=network-online.target\n{dependency}\n[Service]\nType=simple\n"
            f"{environment}ExecStart=/usr/local/bin/30na -telegram -run\nRestart=on-failure\n"
            "RestartSec=5\n\n[Install]\nWantedBy=multi-user.target\n"
        )
        enable_unit(UNIT, unit)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        if provisioned_port:
            remove_unit(TUNNEL_UNIT)
        raise
    print("Telegram Bot service started on this VPS.")


def public_ip():
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open("https://api.ipify.org/", timeout=8) as response:
            return str(ipaddress.IPv4Address(response.read(64).decode().strip()))
    except (OSError, ValueError):
        return "Public IPv4 is unavailable."


def poll(token, owner, routes):
    offset = 0
    route_index = 0
    while True:
        port = routes[route_index]
        try:
            updates = request(port, "getUpdates", token, offset=offset, timeout=25,
                              allowed_updates='["message"]')
            for update in updates:
                message = update.get("message", {})
                chat = message.get("chat", {})
                if (chat.get("type") == "private" and chat.get("id") == owner
                        and message.get("from", {}).get("id") == owner):
                    command = message.get("text", "").strip()
                    if command == "/ip":
                        request(port, "sendMessage", token, chat_id=owner, text=public_ip())
                    if command in ("/start", "/menu"):
                        request(port, "sendMessage", token, chat_id=owner,
                                text=f"{socket.gethostname()} · {label(port)}\n/ip")
                offset = update["update_id"] + 1
        except TelegramError as exc:
            if str(exc) in ("Telegram HTTP 401.", "Telegram HTTP 404.", "Telegram HTTP 409."):
                raise
            print(f"Telegram {label(port)}: {exc}", file=sys.stderr, flush=True)
            route_index = (route_index + 1) % len(routes)
            if route_index == 0:
                time.sleep(5)


def run(argv):
    parser = argparse.ArgumentParser(prog="30na -telegram")
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("-install-check", action="store_true")
    flags.add_argument("-remote-install-check", action="store_true")
    flags.add_argument("-run", action="store_true")
    if argv == ["-help"]:
        argv = ["--help"]
    args = parser.parse_args(argv)
    if args.install_check or args.remote_install_check:
        setup(args.remote_install_check)
    elif args.run:
        token, owner, ports = load_config(config_path())
        try:
            managed_port = os.environ.get("THIRTYNA_TELEGRAM_TUNNEL_PORT")
            routes = (*ports, int(managed_port)) if managed_port else ports
            poll(token, owner, (None, *dict.fromkeys(routes)))
        except KeyboardInterrupt:
            return
    else:
        print("Use -install-check to check connectivity and -run to run in the foreground.")
