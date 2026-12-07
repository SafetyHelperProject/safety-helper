"""Self-check: run before a real meeting to see that everything is set up.

    docker compose run --rm safetybot /venv/bin/python -m safetybot.selfcheck
    (or, on a server:  python3 -m safetybot.selfcheck  in the bot folder)

Each line starts with OK, PROBLEM or NOTE. It never prints a key or token.
It does use the Zoom approval once (Zoom then hands out a new one, saved to .env).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

from .config import load_config, load_env

results: list[str] = []


def ok(msg):
    results.append(f"OK: {msg}")


def problem(msg):
    results.append(f"PROBLEM: {msg}")


def note(msg):
    results.append(f"NOTE: {msg}")


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def check_settings(cfg: dict, env: dict):
    m = cfg.get("meeting", {})
    if "".join(c for c in str(m.get("number", "")) if c.isdigit()) in ("", "12345678901"):
        problem("[meeting] number is missing or still the example.")
    else:
        ok("meeting number is set.")
    if cfg.get("rules", {}).get("picture_watch", {}).get("enabled"):
        problem("picture_watch is on. Turn it off: in testing it removed people who had changed nothing.")
    if not m.get("anchors"):
        note("no Anchors listed in [meeting] anchors. The bot won't protect them or say when they leave.")
    team = cfg.get("team", {})
    if team.get("host_mode") == "keep" and not (m.get("claim_host") and env.get("ZOOM_HOST_KEY")):
        note("host_mode is \"keep\" but the bot doesn't claim host (claim_host + ZOOM_HOST_KEY). "
             "/cohost only works when a host makes the bot host.")
    v = cfg.get("verification", {})
    if m.get("zoom_debug_log"):
        note("zoom_debug_log is on. Zoom's debug log can hold participants' names: turn it off when done, "
             "and delete ~/.zoomsdk/logs.")
    if v.get("enabled") and v.get("mode", "link") == "link" and not v.get("form_url"):
        problem("verification is on but [verification] form_url is empty.")
    langs = m.get("languages", [])
    for lang in langs[1:]:
        if not isinstance(cfg.get("messages", {}).get(lang), dict):
            problem(f"language \"{lang}\" is listed but there's no [messages.{lang}] section.")


def check_zoom(cfg: dict, env: dict):
    for k in ("ZOOM_SDK_CLIENT_ID", "ZOOM_SDK_CLIENT_SECRET"):
        if not env.get(k):
            problem(f"{k} is missing from .env.")
            return
    ok("Zoom app keys are in .env.")
    from .obf import get_obf, slots
    found = slots(env)
    if not found:
        problem("no Anchor approval saved. Run: python3 -m safetybot.obf CODE")
        return
    for slot in found:
        try:
            token = get_obf(env, cfg.get("meeting", {}).get("number", ""), slot)
            ok(f"Anchor slot {slot}: Zoom accepted the approval and gave a join token.") if token else \
                problem(f"Anchor slot {slot}: Zoom gave no join token.")
        except Exception as e:
            problem(f"Anchor slot {slot}: Zoom refused ({type(e).__name__}). That Anchor may need to approve the app again.")


def check_telegram(cfg: dict, env: dict):
    t = cfg.get("telegram", {})
    if not t.get("enabled"):
        note("Telegram is off.")
        return
    token = env.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        problem("Telegram is on but TELEGRAM_BOT_TOKEN is missing from .env.")
        return
    base = f"https://api.telegram.org/bot{token}/"
    try:
        me = _get(base + "getMe")["result"]
    except Exception as e:
        problem(f"Telegram refused the key ({type(e).__name__}).")
        return
    ok(f"Telegram key works (bot @{me.get('username')}).")
    if me.get("can_read_all_group_messages"):
        problem("Telegram privacy mode is OFF, so the bot could read the whole team chat. Turn it on in @BotFather "
                "(/setprivacy), then remove the bot from the chat and add it back.")
    else:
        ok("Telegram privacy mode is on: the bot only receives / commands.")
    chats = list(t.get("team_chat_ids", []))
    if not chats:
        problem("no Telegram team chat in [telegram] team_chat_ids.")
    for c in chats:
        try:
            member = _get(base + f"getChatMember?chat_id={c}&user_id={me['id']}")["result"]
            if member.get("status") in ("administrator", "creator"):
                problem(f"the bot is an admin in team chat {c}. Admins receive every message: make it a plain member.")
            else:
                ok(f"the bot is in team chat {c} as a plain member.")
        except Exception as e:
            problem(f"can't reach team chat {c} ({type(e).__name__}). Is the bot in it?")
    if not t.get("servants"):
        note("no [telegram.servants] list: anyone in the team group can give commands there, and says their Zoom name "
             "once a meeting. Keep the group to trained, vetted people.")


def check_whatsapp(cfg: dict, env: dict):
    w = cfg.get("whatsapp", {})
    if not w.get("enabled"):
        note("WhatsApp is off.")
        return
    missing = [k for k in ("WHATSAPP_TOKEN", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN") if not env.get(k)]
    if missing:
        problem("WhatsApp is on but .env is missing: " + ", ".join(missing))
        return
    try:
        _get(f"https://graph.facebook.com/{w.get('api_version', 'v21.0')}/{w.get('phone_number_id')}",
             {"Authorization": f"Bearer {env['WHATSAPP_TOKEN']}"})
        ok("WhatsApp accepted the token and the phone number id.")
    except Exception as e:
        problem(f"WhatsApp refused the token or phone number id ({type(e).__name__}).")
    if not w.get("webhook_port"):
        note("no WhatsApp webhook_port: alerts go out, but commands can't come in.")
    if not w.get("alert_template", {}).get("name"):
        note("no WhatsApp alert_template: alerts reach only people who messaged the bot in the last 24 hours.")


def check_email(cfg: dict, env: dict):
    v = cfg.get("verification", {})
    if not (v.get("enabled") and v.get("mode") == "email"):
        return
    e = cfg.get("email", {})
    if not e.get("username") or not env.get("VOA_EMAIL_PASSWORD"):
        problem("email verification is on, but [email] username or VOA_EMAIL_PASSWORD in .env is missing.")
        return
    import imaplib
    import smtplib
    import ssl
    try:
        with smtplib.SMTP_SSL(e.get("smtp_host", "smtp.gmail.com"), int(e.get("smtp_port", 465)),
                              context=ssl.create_default_context(), timeout=20) as s:
            s.login(e["username"], env["VOA_EMAIL_PASSWORD"])
        ok("the verification mailbox accepts the password for sending.")
    except Exception as ex:
        problem(f"the verification mailbox refused sending ({type(ex).__name__}). For Gmail, use an app password.")
    try:
        with imaplib.IMAP4_SSL(e.get("imap_host", "imap.gmail.com"), 993) as m:
            m.login(e["username"], env["VOA_EMAIL_PASSWORD"])
        ok("the verification mailbox accepts the password for reading (STOP replies, cleanup).")
    except Exception as ex:
        problem(f"the verification mailbox refused reading ({type(ex).__name__}).")


def check_fingerprints(cfg: dict, env: dict):
    """The remove list and remembered addresses are fingerprints made with
    VOA_HASH_KEY. Without the same key they quietly stop matching, so check it."""
    from .namelists import file_key_status
    folder = os.path.dirname(os.environ.get("ACTION_LOG", os.path.join("logs", "actions.log"))) or "."
    key = env.get("VOA_HASH_KEY", "")
    for fname, what in (("name-lists.json", "remove list"), ("voa-lists.json", "remembered and blocked email addresses")):
        status, n = file_key_status(os.path.join(folder, fname), key)
        if status == "missing key":
            problem(f"the {what} ({n} entries) need VOA_HASH_KEY, and it's missing from .env. Put the old key back; "
                    "a new one makes them useless.")
        elif status == "wrong key":
            problem(f"the {what} ({n} entries) were made with a different VOA_HASH_KEY, so they won't match anyone. "
                    "Put the old key back in .env, or start the lists again.")
        elif status == "ok":
            ok(f"the {what} ({n} entries) match the key in .env.")
    if key:
        note("keep a copy of .env somewhere safe (not in git). Losing VOA_HASH_KEY empties the name lists.")


def check_log():
    path = os.environ.get("ACTION_LOG", os.path.join("logs", "actions.log"))
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a"):
            pass
        ok("the action log can be written.")
    except OSError as e:
        problem(f"can't write the action log ({e}).")


def main():
    here = os.getcwd()
    try:
        cfg = load_config(os.path.join(here, "config.toml"))
        ok("config.toml reads correctly.")
    except Exception as e:
        print(f"PROBLEM: config.toml can't be read: {e}")
        sys.exit(1)
    env = load_env(os.path.join(here, ".env"))
    for step in (check_settings, check_zoom, check_telegram, check_whatsapp, check_email, check_fingerprints):
        try:
            step(cfg, env)
        except Exception as e:
            problem(f"{step.__name__} stopped: {type(e).__name__}: {e}")
    check_log()
    print("\n".join(results))
    bad = sum(r.startswith("PROBLEM") for r in results)
    print(f"\n{'All set.' if not bad else f'{bad} problem(s) to fix before a real meeting.'}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
