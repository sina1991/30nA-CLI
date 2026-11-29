import json
import unittest
from unittest.mock import Mock, patch

from thirtyna.telegram_menu import Menu


class TelegramMenuTests(unittest.TestCase):
    def setUp(self):
        self.request = Mock()
        self.menu = Menu(self.request, "dummy", 42, (None, 18443),
                         lambda: "192.0.2.10", lambda port: "direct" if port is None else str(port))

    def message(self, text):
        self.menu.handle(18443, {"message": {
            "chat": {"type": "private", "id": 42}, "from": {"id": 42}, "text": text,
        }})

    def click(self, data, sender=42):
        self.menu.handle(18443, {"callback_query": {
            "id": "callback", "from": {"id": sender}, "data": data,
            "message": {"chat": {"type": "private", "id": 42}},
        }})

    def test_start_has_usable_buttons(self):
        self.message("/start")
        markup = json.loads(self.request.call_args.kwargs["reply_markup"])
        self.assertEqual(markup["inline_keyboard"][0][0]["callback_data"], "ip")

    def test_callback_requires_owner(self):
        self.click("ip", sender=43)
        self.request.assert_not_called()
        self.click("ip")
        self.assertEqual(self.request.call_args_list[0].args[1], "answerCallbackQuery")
        self.assertEqual(self.request.call_args.kwargs["text"], "192.0.2.10")

    def test_show_reports_active_path(self):
        self.message("/show")
        self.assertIn("● 18443", self.request.call_args.kwargs["text"])

    @patch("thirtyna.telegram_menu.cli_output", return_value="30")
    def test_buttons_and_text_use_same_cli(self, output):
        self.click("host_list")
        self.message("30na -host -list -ids")
        self.assertEqual(output.call_count, 2)
        self.assertTrue(all(call.args == (("-host", "-list", "-ids"),) for call in output.call_args_list))
        self.message("/cli -host -remove -ip example.com")
        self.assertEqual(output.call_count, 2)

    @patch("thirtyna.telegram_menu.cli_output", return_value="30")
    def test_calculator_accepts_operands(self, output):
        self.click("calc_add")
        self.message("10 20")
        output.assert_called_once_with(("-calc", "-add", "10", "20"))

    @patch("thirtyna.telegram_menu.cli_output", return_value="listeners")
    def test_legacy_section_button_returns_result_with_full_keyboard(self, output):
        self.click("tunnels")
        output.assert_called_once_with(("-tunnel", "-list"))
        result = self.request.call_args.kwargs
        self.assertEqual(result["text"], "listeners")
        markup = json.loads(result["reply_markup"])
        keys = {button["callback_data"] for row in markup["inline_keyboard"] for button in row}
        self.assertTrue({"ip", "port_list", "tunnel_list", "calc_add", "help"} <= keys)
        self.assertNotIn("home", keys)
