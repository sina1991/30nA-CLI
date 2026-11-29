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
    def test_remote_install_validates_without_starting(self, run, prompt, load, probe, validate):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            telegram.setup(remote=True)
        validate.assert_called_once_with(18443, "1:dummy", 42)
        self.assertIn("SSH tunnel", output.getvalue())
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
