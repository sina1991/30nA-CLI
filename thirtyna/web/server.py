"""HTTPS administration API for the local 30na installation."""
import base64
import hmac
import json
import os
from contextlib import ExitStack
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import ssl
import subprocess
import tempfile
from threading import BoundedSemaphore, Lock

from thirtyna.address import host_address
from thirtyna.agents.systemctl import unit_name
from thirtyna.core import UsageError

ROOT = Path(__file__).parent
CONFIG = Path("/etc/30na/web")
LAUNCHER = "/usr/local/bin/30na"
READ = {
    "system": ("-sys", "-hostname", "-os", "-kernel", "-uptime", "-cpu", "-ram", "-disk", "-ip"),
    "hosts": ("-host", "-list", "-ids"),
    "tunnels": ("-tunnel", "-list", "-json"),
    "ports": ("-port", "-list", "-json"),
    "services": ("-service", "-list"),
    "telegram": ("-service", "-status", "-unit", "30na-telegram.service"),
    "telegram-tunnel": ("-service", "-status", "-unit", "30na-telegram-tunnel.service"),
}
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
WRITE_LOCK = Lock()


def arguments(data):
    action = data.pop("action", None)
    if action in ("host-add", "host-remove"):
        address = host_address(data.pop("address", ""))
        args = ("-host", "-" + action[5:], "-ip", address)
    elif action == "tunnel-add":
        mode = data.pop("mode", "")
        if mode not in ("forward", "reverse"):
            raise ValueError("Select Forward or Reverse.")
        remote_id = data.pop("remote_id", "")
        local_port = data.pop("local_port", "")
        remote_port = data.pop("remote_port", "")
        if not all(isinstance(value, str) and re.fullmatch(r"[0-9]{1,8}", value)
                   for value in (remote_id, local_port, remote_port)):
            raise ValueError("Enter numeric host ID and ports.")
        if int(remote_id) < 2 or any(not 1 <= int(value) <= 65535 for value in (local_port, remote_port)):
            raise ValueError("Enter remote host ID ≥ 2 and ports from 1 to 65535.")
        bind = data.pop("bind", "")
        args = ("-tunnel", "-" + mode, "-remote-id", remote_id,
                "-local-port", local_port, "-remote-port", remote_port)
        args += ("-ip", bind) if bind else ("-localhost",)
        if mode == "forward":
            args += ("-persistent",)
    elif action in ("tunnel-start", "tunnel-stop", "tunnel-restart", "tunnel-delete"):
        identity = data.pop("id", "")
        if not re.fullmatch(r"[0-9a-f]{24}", identity):
            raise ValueError("Invalid tunnel ID.")
        args = ("-tunnel", "-" + action[7:], "-id", identity)
    elif action in ("service-start", "service-stop", "service-restart", "service-status", "service-logs"):
        unit = unit_name(data.pop("unit", ""))
        if unit == "30na-web.service" and action in ("service-stop", "service-restart"):
            raise ValueError("Manage the web panel service from the VPS terminal.")
        args = ("-service", "-" + action[8:], "-unit", unit)
    else:
        raise ValueError("Unknown operation.")
    if data:
        raise ValueError("Unexpected input field.")
    return args


def execute(args):
    timeout = 940 if args[:2] == ("-host", "-add") else 120
    with ExitStack() as stack:
        out, err = [stack.enter_context(tempfile.TemporaryFile()) for _ in range(2)]
        try:
            result = subprocess.run([LAUNCHER, *args], stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=err, timeout=timeout,
                                    env=dict(os.environ, LC_ALL="C.UTF-8"))
            code = result.returncode
        except subprocess.TimeoutExpired:
            code = 124
        streams = []
        for stream in (out, err):
            stream.seek(0)
            streams.append(stream.read(2_000_001))
    truncated = any(len(stream) > 2_000_000 for stream in streams)
    stdout, stderr = (stream[:2_000_000].decode("utf-8", "replace") for stream in streams)
    if code == 124:
        stderr += "\nCommand timed out. Check current state before retrying."
    return {"code": code, "output": stdout, "error": stderr, "truncated": truncated}


class Handler(BaseHTTPRequestHandler):
    server_version = "30na-web"

    def log_message(self, *_args):
        pass

    def reply(self, status, body, content_type="application/json; charset=utf-8"):
        self.send_response(status)
        if status == HTTPStatus.UNAUTHORIZED:
            self.send_header("WWW-Authenticate", 'Basic realm="30na"')
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, data):
        self.reply(status, json.dumps(data, ensure_ascii=False).encode())

    def authorized(self):
        candidate = self.headers.get("Authorization", "").encode("latin-1")
        if hmac.compare_digest(candidate, self.server.authorization):
            return True
        self.json(HTTPStatus.UNAUTHORIZED, {"error": "Authentication required."})
        return False

    def do_GET(self):
        if not self.authorized():
            return
        if self.path in ASSETS:
            filename, content_type = ASSETS[self.path]
            self.reply(HTTPStatus.OK, (ROOT / filename).read_bytes(), content_type)
            return
        name = self.path.removeprefix("/api/")
        if self.path.startswith("/api/") and name in READ:
            self.run_command(READ[name])
            return
        self.json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})

    def do_POST(self):
        if not self.authorized():
            return
        if (self.path != "/api/action" or self.headers.get("X-30na-Action") != "1"
                or self.headers.get_content_type() != "application/json"
                or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin")):
            self.json(HTTPStatus.FORBIDDEN, {"error": "Invalid action request."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError("Invalid request size.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or any(not isinstance(value, str) for value in data.values()):
                raise ValueError("Invalid action fields.")
            args = arguments(data)
        except (UsageError, ValueError) as exc:
            self.json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        if not WRITE_LOCK.acquire(blocking=False):
            self.json(HTTPStatus.CONFLICT, {"error": "A management operation is already running."})
            return
        try:
            self.run_command(args)
        finally:
            WRITE_LOCK.release()

    def run_command(self, args):
        try:
            result = execute(args)
        except OSError:
            self.json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Could not run 30na."})
            return
        self.json(HTTPStatus.OK, result)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, context, password):
        self.context = context
        self.authorization = b"Basic " + base64.b64encode(b"admin:" + password)
        self.slots = BoundedSemaphore(12)
        super().__init__(address, Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            request.settimeout(10)
            with self.context.wrap_socket(request, server_side=True) as secure:
                super().process_request_thread(secure, address)
        except OSError:
            self.shutdown_request(request)
        finally:
            self.slots.release()


def run():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(CONFIG / "cert.pem", CONFIG / "key.pem")
    password = (CONFIG / "password").read_bytes().strip()
    if not re.fullmatch(rb"[0-9a-f]{64}", password):
        raise RuntimeError("Invalid web panel password file.")
    with Server(("0.0.0.0", int(os.environ.get("THIRTYNA_WEB_PORT", "8443"))), context, password) as server:
        server.serve_forever()
