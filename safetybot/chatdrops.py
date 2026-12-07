"""Chat drops added from the team chat while the bot runs.

The settings file can hold chat drops ([[chat_drops]]), but changing it means
editing the server. Drops added with /add_chat are kept here instead, in
logs/chat-drops.json, so they survive a restart. A drop added here with the same
name as one in the settings replaces it.

These are plain messages meant for everyone in the meeting, so they're stored
as readable text (unlike the remove list).

    /add_chat chat_big_book "If you'd like a Big Book, fill out the form at ..." none
    /add_chat chat_voa_closed "Verification is closed. Next chance: {next_meeting} US Eastern time." +15
    /chat_big_book        posts it now
    /remove_chat chat_big_book

Only the team group's admins can add or remove them from the chat. Anyone with
access to the server can do the same from the bot folder:

    python3 -m safetybot.chatdrops add chat_big_book "If you'd like a Big Book, ..." none
    python3 -m safetybot.chatdrops remove chat_big_book
    python3 -m safetybot.chatdrops list
"""
from __future__ import annotations

import json
import os
import re
import sys

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")   # what Telegram allows in a command
TIME_RE = re.compile(r"^(:\d{1,2}|\d{1,2}:\d{2}|\+\d{1,3})$")
NO_TIME = {"none", "null", "no", "-"}
QUOTES = {'"': '"', "'": "'", "“": "”", "‘": "’"}


def parse_add(arg: str) -> tuple[dict | None, str]:
    """'NAME TEXT [TIME ...]' -> (drop, "") or (None, what's wrong).
    The text can be in quotes. Times at the end: ":15" (15 past every hour),
    "19:30" (that time each day), "+15" (15 minutes after each meeting starts),
    or none. Square brackets around a time are fine."""
    arg = arg.strip()
    name, _, rest = arg.partition(" ")
    name = name.lstrip("/").lower()
    if not NAME_RE.match(name):
        return None, ("The name goes first, in lowercase with underscores and no spaces, "
                      "like chat_big_book (2 to 32 letters, starting with a letter).")
    rest = rest.strip()
    at: list[str] = []
    if rest[:1] in QUOTES:
        close = rest.rfind(QUOTES[rest[0]])
        if close <= 0:
            return None, "The text is missing its closing quote mark."
        text, tail = rest[1:close], rest[close + 1:].split()
    else:
        words = rest.split(" ")
        tail = []
        while words and _time_word(words[-1]) is not None:
            tail.insert(0, words.pop())
        text = " ".join(words)
    for w in tail:
        t = _time_word(w)
        if t is None:
            return None, f"I don't understand the time \"{w}\". Use :15, 19:30, +15, or none."
        if t:
            at.append(t)
    text = text.strip().replace("\\n", "\n")
    if not text:
        return None, "The message text is missing."
    return {"name": name, "text": text, "at": at}, ""


def _time_word(w: str) -> str | None:
    """A time word -> the time ("" for none), or None if it isn't one."""
    w = w.strip().strip("[]()").lower()
    if w in NO_TIME:
        return ""
    if TIME_RE.match(w):
        if ":" in w and not w.startswith(":"):
            h, m = w.split(":")
            if int(h) > 23 or int(m) > 59:
                return None
            return f"{int(h):02d}:{m}"
        if w.startswith(":") and int(w[1:]) > 59:
            return None
        return w
    return None


class DropStore:
    def __init__(self, path: str):
        self.path = path
        self.items: list[dict] = []
        self.mtime = None
        self._reload()

    def _reload(self) -> None:
        """Read the file again if it changed (another copy of the bot may have saved it)."""
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            self.items, self.mtime = [], None
            return
        if m == self.mtime:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                self.items = [d for d in json.load(f).get("drops", []) if d.get("name") and d.get("text")]
            self.mtime = m
        except (OSError, ValueError):
            pass

    def all(self) -> list[dict]:
        self._reload()
        return list(self.items)

    def put(self, drop: dict) -> bool:
        """Add or replace. True if it replaced one."""
        self._reload()
        old = any(d["name"] == drop["name"] for d in self.items)
        self.items = [d for d in self.items if d["name"] != drop["name"]] + [drop]
        self._save()
        return old

    def remove(self, name: str) -> bool:
        self._reload()
        keep = [d for d in self.items if d["name"] != name]
        if len(keep) == len(self.items):
            return False
        self.items = keep
        self._save()
        return True

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"drops": self.items}, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)
        self.mtime = os.path.getmtime(self.path)


def _cli(argv: list[str]) -> int:
    log_dir = os.path.dirname(os.environ.get("ACTION_LOG", os.path.join("logs", "actions.log"))) or "."
    store = DropStore(os.path.join(log_dir, "chat-drops.json"))
    cmd = argv[0] if argv else ""
    if cmd == "add" and len(argv) >= 3:
        rest = " ".join(argv[2:])
        if " " in argv[2] and argv[2][:1] not in QUOTES:     # the shell already took the quotes off
            rest = '"' + argv[2] + '" ' + " ".join(argv[3:])
        drop, problem = parse_add(argv[1] + " " + rest)
        if not drop:
            print(problem)
            return 1
        print(("Replaced" if store.put(drop) else "Saved") + f" {drop['name']}: {drop['text']} "
              f"({', '.join(drop['at']) or 'by command only'}). A running bot picks it up on its own.")
        return 0
    if cmd == "remove" and len(argv) >= 2:
        print("Removed." if store.remove(argv[1].lstrip("/").lower()) else "There's no added chat post by that name.")
        return 0
    if cmd == "list":
        items = store.all()
        for d in items:
            print(f"{d['name']} ({', '.join(d.get('at', [])) or 'by command only'}): {d['text']}")
        print(f"{len(items)} added chat post(s). Ones in config.toml aren't listed here.")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
