"""The remove list, kept as fingerprints instead of readable names.

A name is first evened out the same way the bot compares names (case, spaces,
punctuation and accents ignored, so "Ben Dover", "bendover" and "Ben.Dover" are
one name), then turned into a keyed hash (HMAC-SHA256) with the secret key in
.env (VOA_HASH_KEY, made automatically on first run). The file can answer "is
this name on the list?", but nobody can read the names out of it, and without
the key nobody can test guesses against it.

Spelling variants are separate names: "Mike Hunt" and "Micheal Hunt" each need
adding. The team adds names while the bot runs (/remove_list_add NAME in the team
chat), or from the command line:

    python3 -m safetybot.namelists add remove "Ben Dover"
    python3 -m safetybot.namelists delete remove "Ben Dover"
    python3 -m safetybot.namelists check "Ben Dover"
    python3 -m safetybot.namelists count
    python3 -m safetybot.namelists import    # moves names from config.toml [lists] into the file

(In Docker: docker compose run --rm safetybot /venv/bin/python -m safetybot.namelists ...)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import threading
import time

from .engine_base import normalize

LISTS = ("remove",)


def key_check(key: str) -> str:
    """A short value saved with the fingerprints, made from the key. If the key in .env is
    lost or changed, this no longer matches, and the self-check says so (otherwise the
    lists would just quietly stop matching anyone)."""
    return hmac.new(key.encode(), b"safety-helper key check", hashlib.sha256).hexdigest()[:16]


def file_key_status(path: str, key: str) -> tuple[str, int]:
    """("none" no file or empty | "missing key" | "wrong key" | "ok", number of entries)."""
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return "none", 0
    n = sum(len(v) for k, v in data.items() if isinstance(v, dict))
    if not n:
        return "none", 0
    if not key:
        return "missing key", n
    if data.get("check") and data["check"] != key_check(key):
        return "wrong key", n
    return "ok", n


class NameLists:
    def __init__(self, key: str, path: str | None = None, clock=time.time):
        self.key = key.encode()
        self.path = path
        self.clock = clock
        self.lock = threading.Lock()
        self.data: dict[str, dict[str, float]] = {k: {} for k in LISTS}
        self.mtime = None
        self._reload()

    def _reload(self):
        """Read the file again if something else changed it (the command line tool, while
        the bot runs), so the bot sees those names and never saves over them."""
        if not self.path:
            return
        try:
            mtime = os.stat(self.path).st_mtime_ns
        except OSError:
            return
        if mtime == self.mtime:
            return
        try:
            with open(self.path) as f:
                loaded = json.load(f)
        except (OSError, ValueError):
            return
        with self.lock:
            self.data = {k: dict(loaded.get(k, {})) for k in LISTS}
            self.mtime = mtime

    def fp(self, name: str) -> str:
        return hmac.new(self.key, normalize(name).encode(), hashlib.sha256).hexdigest()

    def save(self):
        if not self.path:
            return
        with self.lock:
            text = json.dumps({**self.data, "check": key_check(self.key.decode())})
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as f:
                f.write(text)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self.mtime = os.stat(self.path).st_mtime_ns
        except OSError:
            pass

    def has(self, which: str, name: str) -> bool:
        self._reload()
        return bool(normalize(name)) and self.fp(name) in self.data[which]

    def count(self, which: str) -> int:
        self._reload()
        return len(self.data[which])

    def add(self, which: str, name: str) -> bool:
        """True if the name is new on that list."""
        if not normalize(name):
            return False
        f = self.fp(name)
        self._reload()
        with self.lock:
            new = f not in self.data[which]
            self.data[which][f] = self.clock()
        self.save()
        return new

    def drop(self, which: str, name: str) -> bool:
        self._reload()
        with self.lock:
            gone = self.data[which].pop(self.fp(name), None) is not None
        self.save()
        return gone


def clean_name(arg: str) -> str:
    """Accept NAME or "NAME" (straight or curly quotes)."""
    return arg.strip().strip('"“”\'‘’').strip()


def _cli(argv: list[str]) -> int:
    from .config import load_config, load_env
    here = os.getcwd()
    env = load_env(os.path.join(here, ".env"))
    key = env.get("VOA_HASH_KEY", "")
    if not key:                                   # same key the bot makes on its first start
        import secrets
        from .obf import save_env_value
        key = secrets.token_hex(32)
        save_env_value("VOA_HASH_KEY", key)
    log_dir = os.path.dirname(os.environ.get("ACTION_LOG", os.path.join("logs", "actions.log"))) or "."
    os.makedirs(log_dir, exist_ok=True)
    lists = NameLists(key, os.path.join(log_dir, "name-lists.json"))
    cmd = argv[0] if argv else ""
    if cmd in ("add", "delete") and len(argv) >= 3 and argv[1] in LISTS:
        name = clean_name(" ".join(argv[2:]))
        done = lists.add(argv[1], name) if cmd == "add" else lists.drop(argv[1], name)
        verb = ("added" if done else "was already on it") if cmd == "add" else ("taken off" if done else "wasn't on it")
        print(f"{verb}. The {argv[1]} list has {lists.count(argv[1])} names.")
        return 0
    if cmd == "check" and len(argv) >= 2:
        name = clean_name(" ".join(argv[1:]))
        on = [w for w in LISTS if lists.has(w, name)]
        print("On the remove list." if on else "Not on the remove list.")
        return 0
    if cmd == "count":
        print(", ".join(f"{w}: {lists.count(w)}" for w in LISTS))
        return 0
    if cmd == "import":
        cfg = load_config(os.path.join(here, "config.toml")).get("lists", {})
        n = sum(lists.add("remove", x) for x in cfg.get("remove_list", []))
        print(f"{n} new names moved into the hashed list. Now empty remove_list in config.toml.")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
