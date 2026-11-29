import base64
import http.client
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from thirtyna.web import server


class WebTests(unittest.TestCase):
    def test_write_arguments(self):
        args = server.arguments({"action": "tunnel-add", "mode": "forward", "remote_id": "2",
                                 "local_port": "443", "remote_port": "443"})
        self.assertEqual(args, ("-tunnel", "-forward", "-remote-id", "2", "-local-port", "443",
                                "-remote-port", "443", "-localhost", "-persistent"))
        with self.assertRaises(ValueError):
            server.arguments({"action": "shell", "command": "id"})
        with self.assertRaises(ValueError):
            server.arguments({"action": "service-stop", "unit": "30na-web.service"})

    def test_https_static_reads_and_guarded_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / "key.pem"
            cert = Path(directory) / "cert.pem"
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                 "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                 "-keyout", key, "-out", cert],
                check=True, capture_output=True,
            )
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            client_tls = ssl.create_default_context(cafile=str(cert))
            with server.Server(("127.0.0.1", 0), tls, b"test-password") as https:
                thread = Thread(target=https.serve_forever)
                thread.start()
                try:
                    auth = "Basic " + base64.b64encode(b"admin:test-password").decode()
                    with patch.object(server, "execute", return_value={
                        "code": 0, "output": "[]", "error": "", "truncated": False,
                    }) as execute:
                        def request(method, path, headers=None, body=None):
                            connection = http.client.HTTPSConnection(
                                "127.0.0.1", https.server_port, context=client_tls, timeout=5,
                            )
                            try:
                                connection.request(method, path, body, headers or {})
                                response = connection.getresponse()
                                return response.status, response.read()
                            finally:
                                connection.close()

                        headers = {"Authorization": auth}
                        self.assertEqual(request("GET", "/api/tunnels")[0], 401)
                        self.assertEqual(request("GET", "/", headers)[0], 200)
                        self.assertEqual(request("GET", "/app.js", headers)[0], 200)
                        self.assertEqual(request("GET", "/api/tunnels", headers)[0], 200)
                        execute.assert_called_once_with(("-tunnel", "-list", "-json"))
                        body = json.dumps({"action": "host-remove", "address": "example.com"})
                        headers["Content-Type"] = "application/json"
                        self.assertEqual(request("POST", "/api/action", headers, body)[0], 403)
                        headers["X-30na-Action"] = "1"
                        headers["Sec-Fetch-Site"] = "cross-site"
                        self.assertEqual(request("POST", "/api/action", headers, body)[0], 403)
                        headers["Sec-Fetch-Site"] = "same-origin"
                        self.assertEqual(request("POST", "/api/action", headers, body)[0], 200)
                        execute.assert_called_with(("-host", "-remove", "-ip", "example.com"))
                        self.assertEqual(execute.call_count, 2)
                finally:
                    https.shutdown()
                    thread.join()
