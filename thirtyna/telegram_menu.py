"""Owner-only Telegram menus and the corresponding text commands."""
import json
import re
import socket
import subprocess
import sys
from pathlib import Path


SECTIONS = {
    "home": ("مدیریت سرور", (
        ("وضعیت سرور", "system"), ("میزبان‌ها", "hosts"),
        ("تونل‌های SSH", "tunnels"), ("مسیرهای تلگرام", "routes"),
        ("سرویس‌ها و پورت‌ها", "services"), ("تست پروفایل‌ها", "profiles"),
        ("ماشین‌حساب", "calculator"), ("راهنما", "help"),
    )),
    "system": ("وضعیت سرور", (("IP عمومی", "ip"), ("اطلاعات سیستم", "sys_info"))),
    "hosts": ("میزبان‌ها", (("فهرست میزبان‌ها", "host_list"),)),
    "tunnels": ("تونل‌های SSH", (("فهرست تونل‌ها", "tunnel_list"),)),
    "routes": ("مسیرهای تلگرام", (("مسیر فعال و پورت‌ها", "show"),)),
    "services": ("سرویس‌ها و پورت‌ها", (
        ("سرویس‌های فعال", "service_active"), ("پورت‌های شنونده", "port_list"),
    )),
    "profiles": ("تست پروفایل‌ها", (("فهرست‌های کیفیت", "profile_lists"),)),
    "calculator": ("ماشین‌حساب", (
        ("جمع", "calc_add"), ("تفریق", "calc_sub"),
        ("ضرب", "calc_mul"), ("تقسیم", "calc_div"),
    )),
    "help": ("دستورها", ()),
}

COMMANDS = {
    "sys_info": ("-sys", "-hostname", "-os", "-kernel", "-uptime", "-cpu", "-ram", "-disk"),
    "host_list": ("-host", "-list", "-ids"),
    "tunnel_list": ("-tunnel", "-list"),
    "service_active": ("-service", "-active"),
    "port_list": ("-port", "-list"),
    "profile_lists": ("-test", "-lists"),
}
ALIASES = {args: key for key, args in COMMANDS.items()}
ALIASES[("-telegram", "-tunnel", "-show")] = "show"
ALIASES[("-sys", "-ip")] = "local_ip"
NUMBER = re.compile(r"[+-]?(?:[0-9]{1,64}(?:\.[0-9]{0,64})?|\.[0-9]{1,64})")


def keyboard(buttons):
    buttons = [{"text": title, "callback_data": key} for title, key in buttons]
    return {"inline_keyboard": [buttons[i:i + 2] for i in range(0, len(buttons), 2)]}


def cli_output(args):
    launcher = str(Path(sys.argv[0]).resolve())
    try:
        result = subprocess.run(
            [sys.executable, launcher, *args], stdin=subprocess.DEVNULL,
            capture_output=True, text=True, errors="replace", timeout=12,
        )
    except subprocess.TimeoutExpired:
        return "زمان اجرای دستور به پایان رسید."
    except OSError:
        return "اجرای دستور ممکن نشد."
    output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
    if len(output) > 3500:
        output = output[:3500] + "\n… خروجی کوتاه شد."
    return f"{output or 'خروجی خالی است.'}\n\nExit code: {result.returncode}"


class Menu:
    def __init__(self, request, token, owner, routes, public_ip, label):
        self.request = request
        self.token = token
        self.owner = owner
        self.routes = routes
        self.public_ip = public_ip
        self.label = label
        self.pending_calculation = None

    def send(self, port, text, buttons=()):
        self.request(port, "sendMessage", self.token, chat_id=self.owner, text=text,
                     reply_markup=json.dumps(keyboard(buttons), ensure_ascii=False))

    def render(self, port, key):
        title, buttons = SECTIONS[key]
        if key == "home":
            title = f"{title} · {socket.gethostname()}\nمسیر فعال: {self.label(port)}"
        elif key == "help":
            title += "\n/menu · /ip · /show · /cancel\n\n" + "\n".join(
                "/cli " + " ".join(args) for args in (*COMMANDS.values(), ("-calc", "-add", "10", "20"))
            )
        if key != "home":
            buttons = (*buttons, ("منوی اصلی", "home"))
        self.send(port, title, buttons)

    def action(self, port, key):
        if key in SECTIONS:
            self.render(port, key)
        elif key == "ip":
            self.send(port, self.public_ip())
        elif key == "show":
            routes = [
                ("● " if candidate == port else "○ ") + self.label(candidate)
                for candidate in self.routes
            ]
            self.send(port, "مسیر فعلی و مسیرهای تنظیم‌شده\n" + "\n".join(routes),
                      (("بازگشت", "routes"), ("منوی اصلی", "home")))
        elif key in COMMANDS or key == "local_ip":
            args = COMMANDS[key] if key in COMMANDS else ("-sys", "-ip")
            self.send(port, cli_output(args), (("منوی اصلی", "home"),))
        elif key.startswith("calc_") and key[5:] in ("add", "sub", "mul", "div"):
            self.pending_calculation = "-" + key[5:]
            self.send(port, "دو عدد را با فاصله بفرست. نمونه 10 20",
                      (("لغو", "cancel"),))
        elif key == "cancel":
            self.send(port, "عملیات لغو شد.", (("منوی اصلی", "home"),))
        else:
            self.send(port, "این گزینه در دسترس نیست.", (("منوی اصلی", "home"),))

    def owned(self, message, sender):
        chat = message.get("chat", {})
        return (chat.get("type") == "private" and chat.get("id") == self.owner
                and sender.get("id") == self.owner)

    def handle(self, port, update):
        callback = update.get("callback_query")
        if callback:
            if self.owned(callback.get("message", {}), callback.get("from", {})):
                self.request(port, "answerCallbackQuery", self.token,
                             callback_query_id=callback["id"])
                self.pending_calculation = None
                self.action(port, callback.get("data", ""))
            return

        message = update.get("message", {})
        if not self.owned(message, message.get("from", {})) or "text" not in message:
            return
        text = message["text"].split()
        if not text:
            return
        command = text[0].split("@", 1)[0]
        aliases = {"/start": "home", "/menu": "home", "/ip": "ip", "/show": "show",
                   "/help": "help", "/cancel": "cancel"}
        if command in aliases:
            self.pending_calculation = None
            self.action(port, aliases[command])
            return
        if command in ("/cli", "30na"):
            self.pending_calculation = None
            args = tuple(text[1:])
            if args in ALIASES:
                self.action(port, ALIASES[args])
            elif (len(args) == 4 and args[0] == "-calc"
                  and args[1] in ("-add", "-sub", "-mul", "-div")
                  and all(NUMBER.fullmatch(value) for value in args[2:])):
                self.send(port, cli_output(args), (("بازگشت", "calculator"),))
            else:
                self.send(port, "این دستور در رابط تلگرام در دسترس نیست.", (("راهنما", "help"),))
            return
        if self.pending_calculation:
            if len(text) != 2 or not all(NUMBER.fullmatch(value) for value in text):
                self.send(port, "دو عدد معتبر بفرست. نمونه 10 20", (("لغو", "cancel"),))
                return
            output = cli_output(("-calc", self.pending_calculation, *text))
            self.pending_calculation = None
            self.send(port, output, (("بازگشت", "calculator"), ("منوی اصلی", "home")))
            return
        self.send(port, "برای دیدن گزینه‌ها /menu را بفرست.", (("منوی اصلی", "home"),))
