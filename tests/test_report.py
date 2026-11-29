import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from thirtyna.agents import port, tunnel


class ReportTests(unittest.TestCase):
    def capture(self, command, args):
        out = io.StringIO()
        with redirect_stdout(out):
            command(args)
        return out.getvalue()

    @patch("thirtyna.two_vps.list_rows", return_value=[])
    @patch("thirtyna.persistent_forward.list_rows", return_value=[])
    @patch.object(tunnel, "control", return_value={"tunnel_protocol": 2})
    @patch.object(tunnel, "request")
    def test_tunnel_formats(self, request, control, forward, reverse):
        request.return_value = {"value": [{
            "id": "example", "mode": "forward", "local": "192.0.2.2", "local_port": 443,
            "remote_id": 2, "host": "peer.example", "remote_port": 444, "pid": 42, "state": "ready",
        }]}
        self.assertEqual(self.capture(tunnel.run, ["-list"]),
                         "30na-tunnel forward 192.0.2.2:443 → peer.example:444 state=ready\n")
        self.assertIn("pid=42", self.capture(tunnel.run, ["-list", "-FULL"]))
        record, = json.loads(self.capture(tunnel.run, ["-list", "-json"]))
        self.assertEqual(record["destination"], "peer.example:444")

    @patch.object(port, "sockets")
    @patch.object(port, "managed_listeners", return_value={("192.0.2.2", 443, 42): "peer.example:444"})
    def test_port_formats_require_matching_listener(self, managed, sockets):
        sockets.return_value = [
            port.Endpoint("tcp", "LISTEN", "192.0.2.2", 443, 'users:(("sshd",pid=42,fd=1))', "?"),
            port.Endpoint("tcp", "LISTEN", "192.0.2.2", 6677, 'users:(("sshd",pid=42,fd=2))', "?"),
        ]
        self.assertEqual(self.capture(port.run, ["-list"]),
                         "tcp 30na-tunnel 192.0.2.2:443 → peer.example:444\n"
                         "tcp sshd 192.0.2.2:6677\n")
        self.assertIn("pid=42", self.capture(port.run, ["-list", "-FULL"]))
        records = json.loads(self.capture(port.run, ["-list", "-json"]))
        self.assertNotIn("destination", records[1])
