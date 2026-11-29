import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from thirtyna.agents import telegram


class TelegramInstallTests(unittest.TestCase):
    @patch.object(telegram, "request")
    def test_direct_and_tunnel_probe(self, request):
        request.return_value = 302
        self.assertIsNone(telegram.probe((None, 18443)))
        request.assert_called_once_with(None, "")
        request.reset_mock()
        request.side_effect = [telegram.TelegramError("offline"), 302]
        self.assertEqual(telegram.probe((None, 18443)), 18443)

    @patch.object(telegram, "validate")
    @patch.object(telegram, "probe", return_value=18443)
    @patch.object(telegram, "load_config", return_value=("1:dummy", 42, (18443,)))
    @patch("builtins.input", side_effect=AssertionError("remote must not prompt"))
    @patch.object(telegram.subprocess, "run", side_effect=AssertionError("remote must not start"))
    def test_remote_install_defaults_to_no_without_probing(self, run, prompt, load, probe, validate):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            telegram.setup(remote=True)
        validate.assert_not_called()
        probe.assert_not_called()
        self.assertIn("[y/N] n", output.getvalue())

    def test_existing_private_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bot-config.txt"
            path.write_text("BOT_TOKEN=1:dummy\nOWNER_ID=42\nTUNNEL_PORTS=19443 18443\n")
            path.chmod(0o600)
            self.assertEqual(telegram.load_config(path), ("1:dummy", 42, (19443, 18443)))
            path.chmod(0o644)
            with self.assertRaises(telegram.TelegramError):
                telegram.load_config(path)

    def test_home_config_takes_precedence(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            legacy = home / "iranVps/tgbot/bot-config.txt"
            legacy.parent.mkdir(parents=True)
            legacy.touch()
            primary = home / "bot-config.txt"
            primary.touch()
            with patch.object(telegram.Path, "home", return_value=home):
                self.assertEqual(telegram.config_path(), primary)

    def test_installer_protects_existing_config_without_rewriting_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bot-config.txt"
            content = "BOT_TOKEN=1:dummy\nOWNER_ID=42\n"
            path.write_text(content)
            path.chmod(0o644)
            self.assertEqual(telegram.load_config(path, prepare=True), ("1:dummy", 42, (18443,)))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_text(), content)
            alias = path.with_name("alias.txt")
            alias.symlink_to(path)
            with self.assertRaises(OSError):
                telegram.load_config(alias, prepare=True)

    def test_occupied_port_gets_an_available_suggestion(self):
        with telegram.socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            port = occupied.getsockname()[1]
            self.assertNotEqual(telegram.suggest_port(port), port)

    def test_tunnel_creation_requires_confirmation(self):
        with patch.object(telegram, "ask", side_effect=["x.example.test", "n"]), \
                patch.object(telegram, "suggest_port", return_value=19443), \
                patch.object(telegram, "enable_unit") as enable:
            self.assertIsNone(telegram.provision_tunnel(18443))
            enable.assert_not_called()
        with patch.object(telegram, "ask", side_effect=["x.example.test", "y"]), \
                patch.object(telegram, "suggest_port", return_value=19443), \
                patch.object(telegram, "enable_unit") as enable:
            self.assertEqual(telegram.provision_tunnel(18443), 19443)
            self.assertIn("127.0.0.1:19443:api.telegram.org:443", enable.call_args.args[1])

    def test_start_consent_precedes_probe_and_tunnel_creation(self):
        with patch.object(telegram.sys.stdin, "isatty", return_value=True), \
                patch.object(telegram, "ask", return_value="y") as ask, \
                patch.object(telegram, "load_config", return_value=("1:dummy", 42, (18443,))), \
                patch.object(telegram.Path, "exists", return_value=False), \
                patch.object(telegram.Path, "is_file", return_value=True), \
                patch.object(telegram.os, "geteuid", return_value=0), \
                patch.object(telegram, "provision_tunnel", return_value=19443) as tunnel, \
                patch.object(telegram, "validate") as validate, \
                patch.object(telegram, "enable_unit") as enable:
            def probe(routes):
                ask.assert_called_once()
                if routes[0] is None:
                    raise telegram.TelegramError("offline")
                return routes[0]

            with patch.object(telegram, "probe", side_effect=probe):
                telegram.setup(remote=False)
            tunnel.assert_called_once_with(18443)
            validate.assert_called_once_with(19443, "1:dummy", 42)
            self.assertIn("THIRTYNA_TELEGRAM_TUNNEL_PORT=19443", enable.call_args.args[1])

    def test_confirmation_retries_invalid_input(self):
        with patch("builtins.input", side_effect=["wrong", " Y "]) as prompt:
            self.assertTrue(telegram.confirm("Start? "))
            self.assertEqual(prompt.call_count, 2)
        with patch("builtins.input", side_effect=EOFError):
            self.assertFalse(telegram.confirm("Start? "))
