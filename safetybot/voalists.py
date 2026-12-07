"""The only things kept about email addresses, and only as fingerprints:

  remembered  addresses whose owner confirmed and asked to be remembered (expire after N days)
  blocked     addresses whose owner replied STOP (expire after a year)
  codes       when code emails went to each address (forgotten after a day), to cap them

A fingerprint is a keyed hash (HMAC-SHA256) of the address, using a secret key
from .env (VOA_HASH_KEY). The file can say "this address was confirmed" when the
same address comes back, but nobody can read addresses out of it, and without
the key nobody can test guesses against it. Expired entries are deleted every
time the file is read or saved.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time

DAY = 86400


class VoaLists:
    def __init__(self, key: str, path: str | None = None, clock=time.time):
        self.key = key.encode()
        self.path = path
        self.clock = clock
        self.lock = threading.Lock()
        self.data = {"remembered": {}, "blocked": {}, "codes": {}}
        if path and os.path.exists(path):
            try:
                with open(path) as f:
                    loaded = json.load(f)
                for k in self.data:
                    self.data[k].update(loaded.get(k, {}))
            except (OSError, ValueError):
                pass
        self.purge()

    def fp(self, address: str) -> str:
        return hmac.new(self.key, address.strip().lower().encode(), hashlib.sha256).hexdigest()

    def purge(self):
        now = self.clock()
        with self.lock:
            d = self.data
            d["remembered"] = {k: v for k, v in d["remembered"].items() if v > now}
            d["blocked"] = {k: v for k, v in d["blocked"].items() if v > now}
            d["codes"] = {k: [t for t in v if now - t < DAY] for k, v in d["codes"].items()}
            d["codes"] = {k: v for k, v in d["codes"].items() if v}
        self.save()

    def save(self):
        if not self.path:
            return
        from .namelists import key_check
        with self.lock:
            text = json.dumps({**self.data, "check": key_check(self.key.decode())})
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as f:
                f.write(text)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            pass

    # ---- questions
    def is_remembered(self, address: str) -> bool:
        return self.data["remembered"].get(self.fp(address), 0) > self.clock()

    def is_blocked(self, address: str) -> bool:
        return self.data["blocked"].get(self.fp(address), 0) > self.clock()

    def codes_today(self, address: str) -> int:
        now = self.clock()
        return sum(1 for t in self.data["codes"].get(self.fp(address), []) if now - t < DAY)

    # ---- changes
    def remember(self, address: str, days: int):
        with self.lock:
            self.data["remembered"][self.fp(address)] = self.clock() + days * DAY
        self.save()

    def forget(self, address: str):
        with self.lock:
            self.data["remembered"].pop(self.fp(address), None)
        self.save()

    def block(self, address: str, days: int = 365):
        with self.lock:
            self.data["blocked"][self.fp(address)] = self.clock() + days * DAY
            self.data["remembered"].pop(self.fp(address), None)
        self.save()

    def note_code(self, address: str):
        with self.lock:
            self.data["codes"].setdefault(self.fp(address), []).append(self.clock())
        self.save()
