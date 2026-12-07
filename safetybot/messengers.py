"""Team chat connections: Telegram and WhatsApp, behind one small interface.

The rules (engine.py, team.py) never talk to a chat app directly. They emit
"team_post" (to the team chat) and "team_reply" (to one person or chat), and
incoming commands arrive as Incoming(...) on a queue. So another app
(Signal, Discord...) only needs one more class here.

Each connection runs in its own background threads, so a slow network never
holds up the meeting. Nothing here keeps messages: they're passed on and gone.

Telegram (recommended)
  - Make a bot with @BotFather; put its key in .env as TELEGRAM_BOT_TOKEN.
  - Leave privacy mode ON (the default) and never make the bot a group admin:
    then Telegram only delivers messages starting with "/" to it, so it can't
    read the rest of the team's conversation.
  - Add it to the team chat; put the chat's number in [telegram] team_chat_ids.
  - Outgoing connections only: no web address or server setup needed.

WhatsApp (official Cloud API only)
  - Needs a Meta business account and a phone number used only for the bot.
    Put WHATSAPP_TOKEN, WHATSAPP_APP_SECRET and WHATSAPP_VERIFY_TOKEN in .env,
    and phone_number_id and team_numbers in [whatsapp].
  - One-to-one messages only: alerts go to each number in team_numbers.
  - Incoming messages arrive by webhook, so WhatsApp needs a public https
    address pointing at webhook_port (for example a reverse proxy on a VPS).
    Without one, alerts still go out but commands can't come in.
  - WhatsApp only allows free-form messages within 24 hours of the person's
    last message to the bot. Outside that, set alert_template to an approved
    template with one {{1}} variable, and alerts go out as that template.
  - Never use unofficial WhatsApp Web automation: it breaks WhatsApp's terms,
    and Meta bans those numbers.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer


@dataclass
class Incoming:
    channel: str      # "telegram" or "whatsapp"
    account: str      # the sender's account number (Telegram) or phone number (WhatsApp)
    reply_to: str     # where a reply goes, like "telegram:-1001234567890"
    text: str
    display: str = ""
    admin: bool = False   # Telegram: the sender is an admin of the team group


def _post_json(url: str, body: dict, headers: dict | None = None, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


# ---------------------------------------------------------------- Telegram

def parse_telegram_update(update: dict, team_chats: set[str]) -> Incoming | None:
    """One getUpdates item -> Incoming, or None if it isn't a text message the bot should hear.
    Accepted: the team chats, and private chats with the bot."""
    m = update.get("message") or update.get("edited_message")
    if not m or "text" not in m:
        return None
    chat = m.get("chat", {})
    cid = str(chat.get("id", ""))
    if chat.get("type") != "private" and cid not in team_chats:
        return None
    sender = m.get("from", {})
    return Incoming("telegram", str(sender.get("id", "")), f"telegram:{cid}", m["text"],
                    sender.get("first_name", ""))


class Telegram:
    channel = "telegram"

    def __init__(self, cfg: dict, env: dict, inbox: queue.Queue, log=print):
        self.token = env.get("TELEGRAM_BOT_TOKEN", "")
        t = cfg.get("telegram", {})
        ids = list(t.get("team_chat_ids", []))
        self.team_chats = {str(i) for i in ids}
        self.inbox, self.log = inbox, log
        self.admins: dict[str, tuple[float, set]] = {}   # chat -> (when read, admin account numbers)
        self.out: queue.Queue = queue.Queue()
        self.stopping = False

    def url(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.token}/{method}"

    def start(self):
        threading.Thread(target=self._listen, daemon=True, name="telegram-in").start()
        threading.Thread(target=self._sender, daemon=True, name="telegram-out").start()

    def _listen(self):
        offset = 0
        while not self.stopping:
            try:
                q = urllib.parse.urlencode({"timeout": 50, "offset": offset, "allowed_updates": json.dumps(["message"])})
                with urllib.request.urlopen(self.url("getUpdates") + "?" + q, timeout=70) as r:
                    data = json.load(r)
                for u in data.get("result", []):
                    offset = u["update_id"] + 1
                    msg = parse_telegram_update(u, self.team_chats)
                    if msg:
                        chat = msg.reply_to.split(":", 1)[1]
                        if msg.text.startswith("/") and chat in self.team_chats:
                            msg.admin = msg.account in self.group_admins(chat)
                        self.inbox.put(msg)
            except Exception as e:
                self.log(f"FAILED Telegram listen: {type(e).__name__}")
                time.sleep(10)

    def group_admins(self, chat: str) -> set:
        """Account numbers of the team group's admins, asked of Telegram (kept a minute,
        never saved). Making someone a group admin in Telegram is what gives them the
        admin-only commands."""
        now = time.time()
        when, ids = self.admins.get(chat, (0.0, set()))
        if now - when < 60:
            return ids
        try:
            with urllib.request.urlopen(self.url("getChatAdministrators") + "?" +
                                        urllib.parse.urlencode({"chat_id": chat}), timeout=15) as r:
                ids = {str(m["user"]["id"]) for m in json.load(r).get("result", []) if not m["user"].get("is_bot")}
        except Exception as e:
            self.log(f"FAILED Telegram admin list: {type(e).__name__}")
        self.admins[chat] = (now, ids)
        return ids

    def _sender(self):
        while True:
            chat, text = self.out.get()
            for _ in range(5):
                try:
                    _post_json(self.url("sendMessage"), {"chat_id": chat, "text": text[:4000],
                                                         "disable_web_page_preview": True})
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 429:       # too fast: Telegram says how long to wait
                        try:
                            wait = json.load(e).get("parameters", {}).get("retry_after", 5)
                        except Exception:
                            wait = 5
                        time.sleep(wait)
                        continue
                    self.log(f"FAILED Telegram send (HTTP {e.code})")
                    break
                except Exception as e:
                    self.log(f"FAILED Telegram send: {type(e).__name__}")
                    time.sleep(5)

    def send(self, chat: str, text: str):
        self.out.put((chat, text))

    def post_team(self, text: str):
        for chat in self.team_chats:
            self.send(chat, text)

    def send_now(self, chat: str, text: str):
        """Blocking send, for last words when the program is stopping."""
        try:
            _post_json(self.url("sendMessage"), {"chat_id": chat, "text": text[:4000]}, timeout=10)
        except Exception:
            pass


# ---------------------------------------------------------------- WhatsApp (Cloud API)

def whatsapp_signature_ok(body: bytes, header: str, app_secret: str) -> bool:
    if not app_secret or not header.startswith("sha256="):
        return False
    good = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, header[7:])


def parse_whatsapp_webhook(payload: dict) -> list[Incoming]:
    out = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c.get("wa_id"): c.get("profile", {}).get("name", "") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                if m.get("type") != "text":
                    continue
                frm = str(m.get("from", ""))
                out.append(Incoming("whatsapp", frm, f"whatsapp:{frm}", m.get("text", {}).get("body", ""), names.get(frm, "")))
    return out


class WhatsApp:
    channel = "whatsapp"

    def __init__(self, cfg: dict, env: dict, inbox: queue.Queue, log=print):
        w = cfg.get("whatsapp", {})
        self.token = env.get("WHATSAPP_TOKEN", "")
        self.app_secret = env.get("WHATSAPP_APP_SECRET", "")
        self.verify_token = env.get("WHATSAPP_VERIFY_TOKEN", "")
        self.phone_id = str(w.get("phone_number_id", ""))
        self.team_numbers = [str(n) for n in w.get("team_numbers", [])]
        self.port = int(w.get("webhook_port", 0))
        self.version = w.get("api_version", "v21.0")
        self.template = w.get("alert_template", {})
        self.inbox, self.log = inbox, log
        self.out: queue.Queue = queue.Queue()

    def start(self):
        threading.Thread(target=self._sender, daemon=True, name="whatsapp-out").start()
        if self.port:
            threading.Thread(target=self._serve, daemon=True, name="whatsapp-in").start()

    def _serve(self):
        wa = self

        class Hook(BaseHTTPRequestHandler):
            def log_message(self, *a):      # no request logging: it would include phone numbers
                pass

            def do_GET(self):               # Meta's one-time check of the webhook address
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if q.get("hub.mode", [""])[0] == "subscribe" and wa.verify_token and \
                        hmac.compare_digest(q.get("hub.verify_token", [""])[0], wa.verify_token):
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(q.get("hub.challenge", [""])[0].encode())
                else:
                    self.send_response(403)
                    self.end_headers()

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                if not whatsapp_signature_ok(body, self.headers.get("X-Hub-Signature-256", ""), wa.app_secret):
                    self.send_response(403)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                try:
                    for msg in parse_whatsapp_webhook(json.loads(body)):
                        wa.inbox.put(msg)
                except Exception as e:
                    wa.log(f"FAILED reading a WhatsApp webhook: {type(e).__name__}")

        # Only reachable from this machine (Caddy forwards to it); Docker sets WEBHOOK_HOST=0.0.0.0
        # and its port mapping decides who can reach it.
        host = os.environ.get("WEBHOOK_HOST") or "127.0.0.1"
        HTTPServer((host, self.port), Hook).serve_forever()

    def _api(self, body: dict) -> dict:
        url = f"https://graph.facebook.com/{self.version}/{self.phone_id}/messages"
        return _post_json(url, {"messaging_product": "whatsapp", **body}, {"Authorization": f"Bearer {self.token}"})

    def _sender(self):
        while True:
            to, text = self.out.get()
            try:
                self._api({"to": to, "type": "text", "text": {"body": text[:4000], "preview_url": False}})
            except urllib.error.HTTPError as e:
                try:
                    code = json.load(e).get("error", {}).get("code")
                except Exception:
                    code = None
                if code == 131047 and self.template.get("name"):
                    # outside the 24-hour window: only an approved template may be sent
                    try:
                        self._api({"to": to, "type": "template", "template": {
                            "name": self.template["name"], "language": {"code": self.template.get("language", "en_US")},
                            "components": [{"type": "body", "parameters": [{"type": "text", "text": text[:1000]}]}]}})
                    except Exception as e2:
                        self.log(f"FAILED WhatsApp template send: {type(e2).__name__}")
                else:
                    self.log(f"FAILED WhatsApp send (HTTP {e.code}, error {code})")
            except Exception as e:
                self.log(f"FAILED WhatsApp send: {type(e).__name__}")

    def send(self, to: str, text: str):
        self.out.put((to, text))

    def post_team(self, text: str):
        for n in self.team_numbers:
            self.send(n, text)

    def send_now(self, to: str, text: str):
        try:
            self._api({"to": to, "type": "text", "text": {"body": text[:4000]}})
        except Exception:
            pass


# ---------------------------------------------------------------- all of them together

class Messengers:
    """Every connection turned on in the settings, behind one post/reply interface."""

    def __init__(self, cfg: dict, env: dict, log=print):
        self.inbox: queue.Queue = queue.Queue()
        self.all = []
        if cfg.get("telegram", {}).get("enabled") and env.get("TELEGRAM_BOT_TOKEN"):
            self.all.append(Telegram(cfg, env, self.inbox, log))
        if cfg.get("whatsapp", {}).get("enabled") and env.get("WHATSAPP_TOKEN"):
            self.all.append(WhatsApp(cfg, env, self.inbox, log))

    def start(self):
        for m in self.all:
            m.start()

    def post_team(self, text: str):
        for m in self.all:
            m.post_team(text)

    def reply(self, to: str, text: str):
        channel, _, addr = to.partition(":")
        for m in self.all:
            if m.channel == channel:
                m.send(addr, text)

    def last_words(self, text: str):
        """Blocking: used when the program stops, so the team hears it even as it exits."""
        for m in self.all:
            for addr in (m.team_chats if m.channel == "telegram" else m.team_numbers):
                m.send_now(addr, text)

    def incoming(self) -> list[Incoming]:
        out = []
        while True:
            try:
                out.append(self.inbox.get_nowait())
            except queue.Empty:
                return out
