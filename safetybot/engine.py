"""The bot's rules, with no Zoom code in them.

Every Zoom event comes in as a plain method call (on_chat, on_join, ...),
and every decision goes out as a list of actions. The Zoom side
(zoombot.py) carries the actions out. Keeping the rules here means they
can be read, and tested, without a meeting.

The bot keeps no chat and no names after it's done with them: chat is
held only long enough to spot a repeat, then dropped. Everything goes
when the bot restarts.
"""
from __future__ import annotations

import re
import time
import unicodedata
from collections import deque
from .engine_base import Action, Person, Timer, act, normalize  # noqa: F401  (tests import normalize from here)
from .team import TeamRules


# ---------------------------------------------------------------- engine

class Engine(TeamRules):
    def __init__(self, cfg: dict, clock=time.monotonic):
        self.cfg = cfg
        self.clock = clock
        self.active = False           # nothing happens until the bot is co-host
        self.people: dict[int, Person] = {}
        self.waiting: dict[int, str] = {}
        self.recent_chat: dict[int, deque] = {}   # sender -> (time, normalized, msg_id)
        self.passed_chat: dict[int, deque] = {}     # sender -> (time, normalized, msg_id) of messages that got through
        self.recent_private: dict[int, deque] = {}  # the same, for private messages to the bot
        self.passed_private: dict[int, deque] = {}  # private messages that were passed on
        self.last_private: dict[int, float] = {}    # when each person's last private message was passed on
        self.hands: dict[int, deque] = {}         # user -> times of hand changes
        self.timers: list[Timer] = []
        self.generic_count = 0
        self.generic_from: dict[int, str] = {}  # renamed from a generic name: id -> original name
        self.flagged_waiting: set[int] = set()
        self.admit_queue: deque = deque()      # waiting-room arrivals to admit, in order
        self.arrived: dict[int, float] = {}    # when each person reached the waiting room
        self.last_admit = -1e9
        self.blocked_ids: set[int] = set()     # sent to the waiting room: never auto-admitted
        self.blocked_names: set[str] = set()
        self.seen_ids: set[int] = set()        # everyone who has been in the meeting
        self.seen_names: set[str] = set()
        self.strikes: dict[int, int] = {}      # banned-word tries per person
        self.joined: dict[int, float] = {}     # when each person was admitted, for the newly admitted participant chat wait
        self.last_post: dict[int, float] = {}  # when each person's last message got through, for slow mode
        self.noted: dict[tuple, float] = {}    # last deletion note per (person, reason)
        self.hand_up: dict[int, bool] = {}      # whether each person's hand is up now
        self.time_label = None                 # set by the Zoom side: local time like "10:41 PM EST"
        # Slow-down stages: 0 = standard, 1 = slow, 2 = slower. See [rules.auto_slowdown].
        self.stage = 0
        self.trouble: deque = deque()          # (time, person) for each rule broken, any rule but slow mode / new-arrival wait
        self.chat_times: deque = deque()       # (time, person) for every message to everyone, for the busy-chat check
        self.last_trouble = -1e9
        self.held = False                      # a host set the stage by hand: no automatic changes
        self._team_init()

    # ---- settings with defaults
    def _at(self) -> str:
        """" at 10:41 PM EST" (or EDT in summer), from the Zoom side's clock; "" in tests."""
        label = self.time_label() if self.time_label else ""
        return f" at {label}" if label else ""

    def rule(self, name: str) -> dict:
        """A rule's settings, with the current slow-down stage's changes laid on top."""
        base = self.cfg.get("rules", {}).get(name, {})
        if self.stage:
            over = self.cfg.get("stages", {}).get(f"stage{self.stage}", {}).get(name)
            if over:
                return {**base, **over}
        return base

    def _log_ask(self) -> str:
        """The group's own reminder after a removal, like "Please log it in the incident form."
        ([team] incident_note). Empty by default: not every group keeps a log."""
        note = str(self.cfg.get("team", {}).get("incident_note", "")).strip()
        return " " + note if note else ""

    def on(self, name: str) -> bool:
        return bool(self.rule(name).get("enabled", False))

    def msg(self, key: str, default: str) -> str:
        """A message, plus its translation for each extra language in [meeting] languages
        (from [messages.es] and so on), one per line. An empty message stays empty: it means send nothing."""
        m = self.cfg.get("messages", {})
        base = m.get(key, default)
        if not base:
            return base
        langs = self.cfg.get("meeting", {}).get("languages", [])
        extra = [m[lang][key] for lang in langs[1:] if isinstance(m.get(lang), dict) and m[lang].get(key)]
        return "\n".join([base] + extra)

    # ---- roster
    def set_active(self, active: bool) -> list[Action]:
        if active == self.active:
            return []
        self.active = active
        if active:   # every co-host start begins in standard, except back from a handoff
            self.stage, self.held = self.resume if self.resume else (0, False)
            self.resume = None
            self.trouble.clear()
            self.chat_times.clear()
            self.chat_open = None          # Zoom's setting, read again
            return [act("notify_staff", text="Safety bot is co-host and running.", log="bot became co-host"),
                    act("allow_rename", flag=False, log="participants renaming themselves: turned off")]
        return self.lost_cohost()

    def on_rename_setting(self, allowed: bool) -> list[Action]:
        """Participants renaming themselves stays off while the bot is co-host: it's a condition
        of using the bot (a listed name could otherwise get in under another name and switch).
        Hosts can still rename people. If anyone turns it on, the bot turns it off again."""
        if not (allowed and self.active):
            return []
        return [act("allow_rename", flag=False, log="participants renaming themselves was turned on: turned off again"),
                act("notify_staff", text="Someone turned on \"rename themselves.\" It stays off while the Safety Helper runs; "
                                         "that's a condition of using it. I turned it off again. Hosts can still rename people.")]

    def set_staff(self, user_id: int, staff: bool):
        p = self.people.get(user_id)
        if p:
            p.staff = staff

    def find(self, name: str) -> list[Person]:
        n = name.strip().lower()
        exact = [p for p in self.people.values() if p.name.lower() == n]
        if exact:
            return exact
        return [p for p in self.people.values() if n and n in p.name.lower()]

    def _send_back(self, user_id: int, log: str) -> Action:
        """Send someone to the waiting room and make sure the bot never auto-admits them."""
        self.blocked_ids.add(user_id)
        p = self.people.get(user_id)
        if p:
            self.blocked_names.add(p.name.strip().lower())
        return act("to_waiting_room", user_id=user_id, log=log)

    # ---- people arriving and leaving
    def on_waiting_room(self, user_id: int, name: str) -> list[Action]:
        """Someone is in the waiting room. Called once per new arrival."""
        self.waiting[user_id] = name
        self.arrived[user_id] = self.clock()
        out: list[Action] = []
        if not self.active:
            return out
        hold, team_out = self.team_on_waiting_room(user_id, name)
        out += team_out
        if hold or any(a.kind == "remove" for a in team_out):
            self.flagged_waiting.add(user_id)
            return out
        # Remove list: the whole name must match, ignoring case, spaces and
        # punctuation, so "Pat S" matches "Pat S.".
        remove_names = {normalize(x) for x in self.cfg.get("lists", {}).get("remove_list", [])} - {""}
        flagged = [x.lower() for x in self.cfg.get("lists", {}).get("disruptor_names", [])]
        low = name.strip().lower()
        if self.on("name_lists") and (normalize(name) in remove_names or self.on_list("remove", name)):
            self.flagged_waiting.add(user_id)
            if self.screen_name_action() == "remove":
                out.append(act("remove", user_id=user_id, log="remove-list name removed from waiting room"))
                out.append(act("notify_staff", text=f"Removed a remove-list name from the waiting room: {name}.{self._log_ask()}"))
            else:
                out.append(act("notify_staff", text=f"Remove-list name in the waiting room: {name}. Don't admit. Please remove them.", log="remove-list name waiting"))
        elif self.on("name_lists") and any(f in low for f in flagged):
            self.flagged_waiting.add(user_id)
            if self.rule("name_lists").get("disruptor_action", "alert") == "remove":
                out.append(act("remove", user_id=user_id, log="disruptor-list name removed from waiting room"))
                out.append(act("notify_staff", text=f"Removed a disruptor-list name from the waiting room: {name}.{self._log_ask()}"))
            else:
                out.append(act("notify_staff", text=f"Disruptor-list name in the waiting room: {name}.", log="disruptor-list name waiting"))
        if self.on("rename_generic") and self._generic(name):
            new = self._next_generic()
            self.generic_from[user_id] = name
            self.waiting[user_id] = new
            out.append(act("rename_waiting", user_id=user_id, text=new, log="renamed generic name in waiting room"))
        elif self.on("duplicate_names") and user_id not in self.flagged_waiting:
            new = self._next_duplicate(name, user_id)
            if new:
                self.waiting[user_id] = new
                low = new.lower()
                out.append(act("rename_waiting", user_id=user_id, text=new, log="renamed duplicate name in waiting room"))
                out.append(act("notify_staff", text=f"Someone arrived in the waiting room as \"{name}\", and that name is already here, so I renamed them \"{new}\"."))
        if self.on("auto_admit") and user_id not in self.flagged_waiting:
            if user_id in self.blocked_ids or low in self.blocked_names:
                pass   # held, or sent back by the bot: a person decides
            elif user_id in self.seen_ids:
                # Same Zoom id = a host moved them back to the waiting room. Someone who
                # left and rejoined gets a new id and is treated as a new arrival.
                out.append(act("notify_staff", text=f"{name} was moved back to the waiting room. I won't admit them on my own; a host decides."))
            else:
                self.admit_queue.append(user_id)
        return out

    def left_waiting_room(self, user_id: int):
        self.waiting.pop(user_id, None)
        self.flagged_waiting.discard(user_id)
        self.arrived.pop(user_id, None)
        if user_id in self.admit_queue:
            self.admit_queue.remove(user_id)

    def on_join(self, user_id: int, name: str, staff: bool = False, phone: bool = False) -> list[Action]:
        self.people[user_id] = Person(user_id, name, staff)
        self.waiting.pop(user_id, None)
        self.seen_ids.add(user_id)
        self.seen_names.add(name.strip().lower())
        if self.active:   # people already here when the bot started aren't newly admitted participants
            self.joined[user_id] = self.clock()
        out: list[Action] = []
        if normalize(name) in self.anchors():
            self.anchor_present.add(user_id)
        if normalize(name) in self.watch_names:
            self.watch_ids.add(user_id)
        if not self.active:
            return out
        out += self.team_on_join(user_id, name)
        if staff or self.protected(user_id):
            return out
        if self.on("welcome"):
            delay = float(self.rule("welcome").get("delay_seconds", 0))
            if delay:   # wait out the servant's profile-picture window first
                self.timers.append(Timer(self.clock() + delay, "welcome", user_id))
            else:
                out.append(act("chat_to", user_id=user_id, text=self.msg("welcome", "Welcome. There is hope."), log="welcome sent"))
        if self.on("rename_generic") and (self._generic(name) or user_id in self.generic_from):
            # Tell the person privately they can ask a co-host for a new name. A person
            # picks and checks the name, never the bot, so a disruptive name gets a human look.
            if self._generic(name):
                new = self._next_generic()
                out.append(act("rename", user_id=user_id, text=new, log="renamed generic name"))
                out.append(act("notify_staff", text=f"Renamed \"{name}\" to {new}. I told them privately they can message a co-host to change their name."))
            else:
                was = self.generic_from.get(user_id, "")
                out.append(act("notify_staff", text=f"{name} is in (arrived as \"{was}\"). I told them privately they can message a co-host to change their name."))
            self.generic_from.pop(user_id, None)
            delay = float(self.rule("welcome").get("delay_seconds", 0)) if self.on("welcome") else 0.0
            if delay:   # goes right after the welcome
                self.timers.append(Timer(self.clock() + delay, "name_note", user_id))
            else:
                out.append(act("chat_to", user_id=user_id, text=self.msg("generic_name", self.NAME_NOTE), log="name-change note sent"))
        cam = self.rule("camera_on")
        if cam.get("enabled") and not (phone and cam.get("allow_phone", True)):
            self.timers.append(Timer(self.clock() + float(cam.get("seconds", 5)), "camera_check", user_id))
        return out

    def on_leave(self, user_id: int, quiet: bool = False) -> list[Action]:
        """Someone left. quiet=True when the bot removed them itself (no "left" alerts)."""
        p = self.people.pop(user_id, None)
        self.recent_chat.pop(user_id, None)
        self.recent_private.pop(user_id, None)
        self.last_private.pop(user_id, None)
        self.passed_chat.pop(user_id, None)
        self.passed_private.pop(user_id, None)
        self.hands.pop(user_id, None)
        self.hand_up.pop(user_id, None)
        self.joined.pop(user_id, None)
        self.last_post.pop(user_id, None)
        if not p or quiet:
            self.anchor_present.discard(user_id)
            self.watch_ids.discard(user_id)
            return []
        return self.team_on_leave(user_id, p.name)

    def on_rename(self, user_id: int, new: str) -> list[Action]:
        p = self.people.get(user_id)
        if not p:
            return []
        old, p.name = p.name, new
        return self.team_on_rename(user_id, old, new) if self.active and old != new else []

    # ---- banned words
    def _word_tier(self, text: str) -> int:
        """1 if the message has a tier 1 word (slurs, hate, threats: removed on the first try),
        2 for a tier 2 word (swearing: removed on the "strikes"th try), 0 for neither."""
        lists = self.cfg.get("lists", {})
        for tier in (1, 2):
            if self._has_listed(text, lists.get(f"tier{tier}_words", []), lists.get(f"tier{tier}_anywhere", []),
                                lists.get(f"tier{tier}_emoji", [])):
                return tier
        return 0

    def _banned(self, text: str) -> bool:
        return self._word_tier(text) > 0

    def _has_listed(self, text: str, words: list, anywhere: list, emoji: list) -> bool:
        """_words match whole words only, so "ass" won't catch "class".
        _anywhere match even inside other words or with spaces and dots between the
        letters, so "s l u r" or "s.l.u.r" is caught; use it for words that never
        show up inside ordinary words. _emoji match as-is."""
        plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
        found = set(re.findall(r"[a-z0-9']+", plain))
        for w in words:
            w = w.strip().lower()
            if w and (w in found if " " not in w else re.search(r"\b" + re.escape(w) + r"\b(?!-)", plain)):
                return True
        squashed = self._squash(text)
        if any(self._squash(w) and self._squash(w) in squashed for w in anywhere):
            return True
        # Emoji are stripped by the word matching above, so they get their own
        # list, matched as-is. Variation selectors are ignored, and skin tones
        # still match because the base emoji is in the message.
        raw = text.replace("\ufe0f", "")
        return any(e.replace("\ufe0f", "").strip() and e.replace("\ufe0f", "").strip() in raw for e in emoji)

    LEET = str.maketrans({"@": "a", "$": "s", "!": "i", "|": "i", "*": "u"})
    DIGITS = str.maketrans({"1": "i", "3": "e", "4": "a", "0": "o", "5": "s"})

    def _squash(self, text: str) -> str:
        """Lowercase, look-alike characters to letters (n1gg3r, sh!t), spaces and dots gone."""
        return normalize(text.lower().translate(self.LEET)).translate(self.DIGITS)

    def _banned_word_chat(self, msg_id: str, sender_id: int, sender, tier: int = 2, private: bool = False) -> list[Action]:
        """Tier 1: deleted and removed on the first try. Tier 2: deleted, and removed on the
        "strikes"th tier 2 try (3 in the sample settings). A tier 1 word after tier 2 words
        is still tier 1: removed."""
        r = self.rule("banned_words")
        limit = int(r.get("strikes", 3))
        name = sender.name if sender else "someone"
        if tier == 1:
            out = [] if private else [act("delete_chat", msg_id=msg_id, log="tier 1 word deleted")]
            self.strikes.pop(sender_id, None)
            out.append(self._word_removal(sender_id, r, "tier 1 word" + (" in a private message" if private else "")))
            what = "removed" if r.get("action", "remove") == "remove" else "sent to the waiting room"
            did = "sent me" if private else "posted"
            out.append(act("notify_staff", text=f"{name} {did} a tier 1 word (slur, hate or threat){' privately' if private else ''}. "
                                                f"I {'' if private else 'deleted it and '}{what} them on the first try.{self._log_ask()}"))
            return out
        self.strikes[sender_id] = self.strikes.get(sender_id, 0) + 1
        n = self.strikes[sender_id]
        if private:
            out = [act("log_only", log=f"tier 2 word in a private message, strike {n} of {limit}")]
            if n < limit:
                note = self.msg("banned_deleted", "")
                return out + ([act("chat_to", user_id=sender_id, text=note)] if note else [])
        else:
            out = [act("delete_chat", msg_id=msg_id, log=f"tier 2 word deleted, strike {n} of {limit}")]
            if n < limit:
                return out + self._deletion_notes(sender_id, "banned")
        self.strikes.pop(sender_id, None)
        out.append(self._word_removal(sender_id, r, "tier 2 words"))
        what = "removed" if r.get("action", "remove") == "remove" else "sent to the waiting room"
        out.append(act("notify_staff", text=f"{name} used tier 2 words {n} times, in chat or in private messages to me. "
                                            f"I {'' if private else 'deleted the chat ones and '}{what} them.{self._log_ask()}"))
        return out

    def _word_removal(self, sender_id: int, r: dict, why: str) -> Action:
        if r.get("action", "remove") == "remove":
            return act("remove", user_id=sender_id, log=f"{why}: person removed")
        return self._send_back(sender_id, f"{why}: person held")

    # ---- chat
    def on_chat(self, msg_id: str, sender_id: int, text: str, to_everyone: bool, to_me: bool) -> list[Action]:
        sender = self.people.get(sender_id)
        if self.active and to_me and not to_everyone and sender and sender.staff:
            extra = self.team_host_command(sender, text)
            return extra if extra is not None else self._host_command(sender, text)
        if self.active and to_me and not to_everyone:
            answer = self.verify_request(sender_id, text)
            if answer is not None:
                return answer
            return self._private_message(sender_id, text, sender)
        if not self.active or self.protected(sender_id) or not to_everyone:
            return []
        out = self._chat_rules(msg_id, sender_id, text, sender)
        busy = self._note_chat(sender_id)
        return out + self._watch_room(sender_id, out, busy)

    def _chat_rules(self, msg_id: str, sender_id: int, text: str, sender) -> list[Action]:
        tier = self._word_tier(text) if self.on("banned_words") else 0
        if tier:
            return self._banned_word_chat(msg_id, sender_id, sender, tier)
        if self._asks_for_help(text):     # no listed words: never removed for repeating, slow mode still applies
            return self._help_repeat(sender_id, text, sender) + self._chat_filters(msg_id, sender_id, text, sender, repeats=False)
        out = self._repeat_chat(msg_id, sender_id, text, sender)
        if out:
            return out
        return self._chat_filters(msg_id, sender_id, text, sender)

    # Patterns for the text-art and link filters
    LINK = re.compile(r"(https?://|www\.)\S+|\b[a-z0-9-]+(\.[a-z0-9-]+)*\.(com|net|org|io|ly|gg|me|co|xyz|ru|tk|info|site|live|tv|app|link|biz|us|uk|to)\b(/\S*)?", re.I)
    EMAIL = re.compile(r"[\w.+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+", re.I)   # email addresses are allowed, not links
    SHAPE = re.compile(r"[8B]\s*[=~-]{2,}\s*[D>3]")   # the classic text shapes

    def _has_bad_link(self, text: str) -> bool:
        allowed = [d.lower().strip() for d in self.rule("links").get("allowed_sites", [])]
        if self.rule("links").get("allow_email", True):
            text = self.EMAIL.sub(" ", text)
        for m in self.LINK.finditer(text):
            host = re.sub(r"^(https?://)?(www\.)?", "", m.group(0).lower()).split("/")[0]
            if not any(host == d or host.endswith("." + d) for d in allowed):
                return True
        return False

    def _is_text_art(self, text: str) -> bool:
        r = self.rule("text_art")
        if self.SHAPE.search(text):
            return True
        if len(text) > int(r.get("max_characters", 500)) or text.count("\n") + 1 > int(r.get("max_lines", 6)):
            return True
        marks = sum(1 for c in text if c.isascii() and not c.isalnum() and not c.isspace())
        solid = sum(1 for c in text if not c.isspace())
        return marks >= 15 and marks > solid / 2

    def _chat_filters(self, msg_id: str, sender_id: int, text: str, sender=None, repeats: bool = True) -> list[Action]:
        """Deletes only: newly admitted participant wait, text art, links, slow mode. A message
        that gets through counts toward the slow flood (the same message posted again and
        again, each time slow mode allows), unless repeats is False (a call for help)."""
        now = self.clock()
        reason = ""
        if self.on("newly_admitted_wait") and now - self.joined.get(sender_id, -1e9) < float(self.rule("newly_admitted_wait").get("seconds", 60)):
            reason = "newly_admitted"
        elif self.on("text_art") and self._is_text_art(text):
            reason = "text_art"
        elif self.on("links") and self._has_bad_link(text):
            reason = "link"
        elif self.chat_closed and now - self.last_post.get(sender_id, -1e9) < self.closed_minutes() * 60:
            reason = "chat_closed"
        elif self.on("slow_mode") and now - self.last_post.get(sender_id, -1e9) < float(self.rule("slow_mode").get("seconds", 30)):
            reason = "slow_mode"
        if not reason:
            self.last_post[sender_id] = now   # only a message that got through starts their clock
            return self._slow_flood(msg_id, sender_id, text, sender) if repeats else []
        out = [act("delete_chat", msg_id=msg_id, log=f"{reason.replace('_', ' ')}: message deleted")]
        return out + self._deletion_notes(sender_id, reason)

    REASONS = {"newly_admitted": "posted right after being admitted", "text_art": "text art or a very long message",
               "link": "a link", "slow_mode": "slow mode (posting too fast)", "banned": "a banned word",
               "chat_closed": "chat is closed (one message every few minutes)"}

    def _deletion_notes(self, sender_id: int, reason: str) -> list[Action]:
        """Tell the hosts who and why, and tell the person why. Not the message itself.
        At most one of each per person and reason every 30 seconds, so a flood doesn't
        become a flood of notes."""
        now = self.clock()
        key = (sender_id, reason)
        if now - self.noted.get(key, -1e9) < 30:
            return []
        self.noted[key] = now
        p = self.people.get(sender_id)
        name = p.name if p else "someone"
        out = []
        note = self._fill_wait(self.msg(f"{reason}_deleted", ""), reason)
        if note:   # the person first, then the hosts
            out.append(act("chat_to", user_id=sender_id, text=note))
        out.append(act("notify_staff", text=f"Deleted a message from {name}: {self.REASONS.get(reason, reason)}."))
        return out

    WAIT_RULES = {"newly_admitted": "newly_admitted_wait", "slow_mode": "slow_mode"}

    def _fill_wait(self, note: str, reason: str) -> str:
        """{seconds} becomes the wait now in effect (it changes with the slow-down stage),
        and {minutes} the chat closed time, so a note never states the wrong number."""
        if reason in self.WAIT_RULES:
            secs = self.rule(self.WAIT_RULES[reason]).get("seconds", 60 if reason == "newly_admitted" else 30)
            note = note.replace("{seconds}", str(int(float(secs))))
        if reason == "chat_closed":
            note = note.replace("{minutes}", str(self.closed_minutes()))
        return note

    HELP_WORDS = ["help", "ayuda", "auxilio", "socorro"]

    def _asks_for_help(self, text: str) -> bool:
        r = self.rule("repeat_chat")
        words = [normalize(w) for w in r.get("help_words", self.HELP_WORDS)]
        plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
        found = {normalize(w) for w in re.findall(r"[a-z0-9']+", plain)}
        return any(w and w in found for w in words)

    def _flood_window(self) -> float:
        """The chat flood window follows slow mode (so it widens in the slow-down stages).
        With slow mode off, repeat_chat seconds."""
        if self.on("slow_mode"):
            return float(self.rule("slow_mode").get("seconds", 30))
        return float(self.rule("repeat_chat").get("seconds", 30))

    @staticmethod
    def _same_in(q: deque, now: float, window: float, item: tuple) -> list:
        while q and now - q[0][0] > window:
            q.popleft()
        q.append(item)
        return [m for m in q if m[1] == q[-1][1] and m[1]]

    def _slow_flood(self, msg_id: str, sender_id: int, text: str, sender) -> list[Action]:
        """The same message getting through count times, each one as soon as slow mode
        allows: count slow-mode periods (plus a little slack) is the window."""
        r = self.rule("repeat_chat")
        if not r.get("enabled") or not self.on("slow_mode"):
            return []
        now = self.clock()
        count = int(r.get("count", 3))
        window = count * self._flood_window() + 5
        same = self._same_in(self.passed_chat.setdefault(sender_id, deque()), now, window, (now, normalize(text), msg_id))
        if len(same) < count:
            return []
        self.passed_chat.pop(sender_id, None)
        return self._flood_removal(sender_id, sender, [m[2] for m in same],
                                   f"posted the same message {len(same)} times, each time slow mode allowed")

    def _flood_removal(self, sender_id: int, sender, msg_ids: list, what_they_did: str) -> list[Action]:
        r = self.rule("repeat_chat")
        name = sender.name if sender else "someone"
        out: list[Action] = []
        if r.get("delete_copies", True):
            out += [act("delete_chat", msg_id=m) for m in msg_ids if m]
        self.recent_chat.pop(sender_id, None)
        self.passed_chat.pop(sender_id, None)
        if r.get("action", "remove") == "remove":
            out.append(act("remove", user_id=sender_id, log="chat flood: copies deleted, person removed"))
            what = "removed"
        else:
            out.append(self._send_back(sender_id, "chat flood: copies deleted, person held"))
            what = "sent to the waiting room"
        out.append(act("notify_staff", text=f"{name} {what_they_did}. I deleted every copy and {what} them.{self._log_ask()}"))
        return out

    def _help_repeat(self, sender_id: int, text: str, sender) -> list[Action]:
        """Someone repeating a call for help may be in crisis, not spamming: they're never
        removed for repeating. When it reaches the repeat count, the hosts are asked to reach
        out (at most every 5 minutes per person)."""
        r = self.rule("repeat_chat")
        if not r.get("enabled"):
            return []
        now = self.clock()
        window = self._flood_window()
        q = self.recent_chat.setdefault(sender_id, deque())
        while q and now - q[0][0] > window:
            q.popleft()
        q.append((now, normalize(text), ""))
        if len(q) < int(r.get("count", 3)) or now - self.noted.get((sender_id, "help"), -1e9) < 300:
            return []
        self.noted[(sender_id, "help")] = now
        name = sender.name if sender else "someone"
        return [act("notify_staff", text=f"{name} keeps asking for help in chat. They may need someone: please reach out "
                                         "privately. I won't remove them for repeating.", log="repeated help: hosts asked to reach out")]

    def _repeat_chat(self, msg_id: str, sender_id: int, text: str, sender) -> list[Action]:
        """The fast flood: the same message tried count times within one slow-mode period
        (including tries slow mode deletes)."""
        r = self.rule("repeat_chat")
        if not r.get("enabled"):
            return []
        now = self.clock()
        window = self._flood_window()
        same = self._same_in(self.recent_chat.setdefault(sender_id, deque()), now, window, (now, normalize(text), msg_id))
        if len(same) < int(r.get("count", 3)):
            return []
        return self._flood_removal(sender_id, sender, [m[2] for m in same],
                                   f"posted the same message {len(same)} times in {int(window)} seconds")

    # ---- private messages to the bot from members
    EMAIL_OR_CODE = re.compile(r"[\w.+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+|\b\d{6}\b", re.I)

    def _private_message(self, sender_id: int, text: str, sender) -> list[Action]:
        """A member's private message to the bot (not a verification request). The same
        word rules as chat to everyone. A flood of the same message removes the person,
        except a call for help. A message that passes is passed on to the hosts and
        co-hosts, at most one per person per slow-mode time. Messages that break a rule
        are never passed on."""
        r = self.rule("private_messages")
        if not r.get("enabled", True) or self.protected(sender_id):
            return []
        tier = self._word_tier(text) if self.on("banned_words") else 0
        if tier:
            return self._banned_word_chat("", sender_id, sender, tier, private=True)
        now = self.clock()
        name = sender.name if sender else "someone"
        rep_rule = self.rule("repeat_chat")
        wait = float(r.get("seconds", self.rule("slow_mode").get("seconds", 30)))
        count = int(rep_rule.get("count", 3))
        flood = rep_rule.get("enabled") and not self._asks_for_help(text)
        if flood:   # fast: count tries within one wait; slow: count passed on, each as soon as allowed
            same = self._same_in(self.recent_private.setdefault(sender_id, deque()), now, wait, (now, normalize(text)))
            if len(same) >= count:
                return self._private_flood(sender_id, name, f"the same private message {len(same)} times in {int(wait)} seconds")
        if now - self.last_private.get(sender_id, -1e9) < wait:
            return [act("log_only", log="private message to the bot: too soon after the last, not passed on")]
        self.last_private[sender_id] = now
        if flood:
            same = self._same_in(self.passed_private.setdefault(sender_id, deque()), now, count * wait + 5, (now, normalize(text)))
            if len(same) >= count:
                return self._private_flood(sender_id, name, f"the same private message {len(same)} times, each time it was allowed")
        if not r.get("pass_on", True):
            return []
        shown = self.EMAIL_OR_CODE.sub("[removed]", text.strip())[:500]
        out = [act("notify_staff", text=f"{name} sent me this privately: {shown}", log="private message passed on to hosts")]
        thanks = self.msg("private_passed_on", "Thank you. I passed your message to the hosts and co-hosts.")
        if thanks and now - self.noted.get((sender_id, "private_passed_on"), -1e9) >= 300:
            self.noted[(sender_id, "private_passed_on")] = now
            out.append(act("chat_to", user_id=sender_id, text=thanks))
        return out

    def _private_flood(self, sender_id: int, name: str, what: str) -> list[Action]:
        self.recent_private.pop(sender_id, None)
        self.passed_private.pop(sender_id, None)
        return [self._word_removal(sender_id, self.rule("repeat_chat"), "repeated private messages"),
                act("notify_staff", text=f"{name} sent me {what}, so I removed them. The repeats weren't passed on."
                                         f"{self._log_ask()}")]

    def _early_hand(self, user_id: int) -> list[Action]:
        """A hand raised within the first few minutes after being admitted is lowered,
        with a kind note. After that, hands stay up."""
        r = self.rule("new_hand_wait")
        joined = self.joined.get(user_id)
        if not r.get("enabled") or joined is None or self.clock() - joined >= float(r.get("seconds", 300)):
            return []
        out = [act("lower_hand", user_id=user_id, log="hand raised soon after arriving: lowered")]
        key = (user_id, "early_hand")
        if self.clock() - self.noted.get(key, -1e9) >= 60:
            self.noted[key] = self.clock()
            note = self.msg("early_hand", "Welcome. You just got here, so take some time to listen for the meeting's topic and the "
                                          "discussion, then feel free to raise your hand to share. If you're in distress or need "
                                          "help right away, send a private chat message to a co-host.")
            if note:
                out.append(act("chat_to", user_id=user_id, text=note))
        return out

    # ---- hands
    def on_hand(self, user_id: int, raised: bool = True) -> list[Action]:
        """Counts raises only, and only a real change: Zoom can send the same
        signal more than once, so a raise counts only after a lower."""
        p = self.people.get(user_id)
        r = self.rule("hand_spam")
        was_up = self.hand_up.get(user_id, False)
        self.hand_up[user_id] = raised
        if not raised or was_up:
            return []
        if not self.active or self.protected(user_id):
            return []
        watched = self.team_on_hand(user_id) + self._early_hand(user_id)
        if not r.get("enabled"):
            return watched
        now = self.clock()
        q = self.hands.setdefault(user_id, deque())
        q.append(now)
        while q and now - q[0] > float(r.get("seconds", 10)):
            q.popleft()
        if len(q) < int(r.get("count", 4)):
            return watched
        self.hands.pop(user_id, None)
        name = p.name if p else "someone"
        if r.get("action", "remove") == "remove":
            first, what = act("remove", user_id=user_id, log="hand spam: person removed"), "removed them"
        else:
            first, what = self._send_back(user_id, "hand spam: person held"), "sent them to the waiting room"
        out = [first,
               act("notify_staff", text=f"{name} raised their hand {len(q)} times in a few seconds, so I {what}.{self._log_ask()}")]
        return out + self._watch_room(user_id, out)

    # ---- profile pictures changed after entry (backgrounds can't be detected)
    def on_picture_change(self, user_id: int) -> list[Action]:
        p = self.people.get(user_id)
        if not self.active or not self.on("picture_watch") or not p or self.protected(user_id):
            return []
        now = self.clock()
        r = self.rule("picture_watch")
        joined = self.joined.get(user_id)
        if joined is not None and now - joined < float(r.get("grace_seconds", 15)):
            return []   # the picture loading as they come in, not a change
        last = getattr(self, "_pic_alerts", {})
        self._pic_alerts = last
        if now - last.get(user_id, -1e9) < float(self.rule("picture_watch").get("quiet_seconds", 10)):
            return []
        last[user_id] = now
        if r.get("action", "alert") == "remove":
            return [act("remove", user_id=user_id, log="profile picture changed: person removed"),
                    act("notify_staff", text=f"{p.name} changed their profile picture after being admitted, so I removed them.{self._log_ask()}")]
        return [act("notify_staff", text=f"{p.name} just changed their profile picture. Please check it.", log="profile picture changed")]

    # ---- slow-down stages
    CALM = ("slow mode", "newly admitted")   # deletions that are the slow-down working, not trouble

    def _note_chat(self, sender_id: int) -> bool:
        """Count every message to everyone. True when the chat is busy enough to count as trouble."""
        r = self.rule("auto_slowdown")
        if not r.get("enabled"):
            return False
        now = self.clock()
        window = float(r.get("busy_seconds", 30))
        self.chat_times.append((now, sender_id))
        while self.chat_times and now - self.chat_times[0][0] > window:
            self.chat_times.popleft()
        people = {u for _, u in self.chat_times}
        if len(self.chat_times) >= int(r.get("busy_messages", 20)) and len(people) >= int(r.get("busy_people", 6)):
            self.chat_times.clear()   # a fresh count for the next step
            return True
        return False

    def _watch_room(self, user_id: int, actions: list[Action], busy: bool = False) -> list[Action]:
        """Step up a stage when several different people cause trouble close together,
        or the chat gets very busy. Slow-mode and new-arrival deletions don't count:
        they're the slow-down doing its job."""
        r = self.rule("auto_slowdown")
        if not r.get("enabled") or not self.active:
            return []
        trouble = any(a.kind == "remove" for a in actions) or any(
            a.kind == "delete_chat" and a.log and not a.log.startswith(self.CALM) for a in actions)
        if not trouble and not busy:
            return []
        now = self.clock()
        self.last_trouble = now   # any trouble restarts the quiet clock
        reason = "the chat got very busy" if busy else ""
        if trouble:
            window = float(r.get("seconds", 60))
            self.trouble.append((now, user_id))
            while self.trouble and now - self.trouble[0][0] > window:
                self.trouble.popleft()
            people = {u for _, u in self.trouble}
            if len(people) >= int(r.get("people", 2)):
                reason = f"{len(people)} different people broke chat rules within {int(window)} seconds"
        if not reason or self.stage >= 2 or self.held:
            return []
        self.trouble.clear()   # the next step needs fresh trouble
        return self._set_stage(self.stage + 1, reason)

    HOST_HELP = ("Send me one of these privately: \"chat reset\" (back to standard, automatic slow-down on), "
                 "\"slow 1\" or \"slow 2\" (that stage, held until \"chat reset\").")

    def _host_command(self, host, text: str) -> list[Action]:
        """A host or co-host sets the slow-down by private chat to the bot. Three commands:
        "chat reset", "slow 1", "slow 2". Members' private messages are ignored, with no reply."""
        words = re.sub(r"[^a-z0-9 ]", " ", text.lower()).split()
        cmd = " ".join(words[:2])
        who = f"{host.name} set it by hand"
        if cmd == "chat reset":
            self.held = False
            self.trouble.clear()          # it takes new trouble to slow down again
            self.chat_times.clear()
            self.last_trouble = self.clock()
            out = self._set_stage(0, who) if self.stage else [
                act("notify_staff", text=f"{host.name} reset the chat. It was already standard.", log="slow-down: reset")]
            reply = "Back to standard. Automatic slow-down is on, and it takes new trouble to start it again."
        elif cmd in ("slow 1", "slow 2"):
            stage = int(words[1])
            self.held = True
            out = self._set_stage(stage, who) if self.stage != stage else [
                act("notify_staff", text=f"{host.name} set chat to stage {stage}. It was already there.", log="slow-down: held by host")]
            reply = f"Chat is at stage {stage} until a host sends \"chat reset\"."
        else:
            return [act("chat_to", user_id=host.user_id, text=self.HOST_HELP)]
        return out + [act("chat_to", user_id=host.user_id, text=reply)]

    STAGE_NOTES = {
        0: "Chat is back to normal. Thank you for your patience.",
        1: "Chat is slowed down for a few minutes: one message every {seconds} seconds.",
        2: "Chat is slowed down further: one message every {seconds} seconds.",
    }
    STAGE_NAMES = {0: "standard", 1: "stage 1 (slow)", 2: "stage 2 (slower)"}

    def _set_stage(self, stage: int, reason: str) -> list[Action]:
        self.stage = stage
        key = "slowdown_standard" if stage == 0 else f"slowdown_stage{stage}"
        seconds = int(float(self.rule("slow_mode").get("seconds", 30)))
        note = self.msg(key, self.STAGE_NOTES[stage]).replace("{seconds}", str(seconds))
        out = []
        if note and not self.chat_closed:      # while chat is closed, the closed notice stands
            out.append(act("chat_all", text=note))
        out.append(act("notify_staff", text=f"Chat moved to {self.STAGE_NAMES[stage]}{self._at()}: {reason}.",
                       log=f"slow-down: now {self.STAGE_NAMES[stage]}"))
        return out

    # ---- time passing; called about once a second
    def tick(self, wall: str = "") -> list[Action]:
        """Called about once a second: timers and the one-at-a-time admits."""
        out: list[Action] = []
        now = self.clock()
        due = [t for t in self.timers if t.due <= now]
        self.timers = [t for t in self.timers if t.due > now]
        if self.active:
            for t in due:
                if t.kind == "welcome":
                    if t.user_id in self.people:      # still here, not sent back
                        out.append(act("chat_to", user_id=t.user_id, text=self.msg("welcome", "Welcome. There is hope."), log="welcome sent"))
                elif t.kind == "name_note":
                    if t.user_id in self.people:
                        out.append(act("chat_to", user_id=t.user_id, text=self.msg("generic_name", self.NAME_NOTE), log="name-change note sent"))
                elif t.kind == "camera_check":
                    out.append(act("camera_check", user_id=t.user_id))
            sd = self.rule("auto_slowdown")
            if self.stage and sd.get("enabled") and not self.held:
                quiet = float(sd.get(f"stage{self.stage}_quiet_minutes", 5 if self.stage == 1 else 10)) * 60
                if now - self.last_trouble >= quiet:
                    out += self._set_stage(0, f"{int(quiet // 60)} quiet minutes")
        out += self.team_tick(wall)
        r = self.rule("auto_admit")
        # drop anyone who left the waiting room or was blocked, then admit the next
        # person once they've waited long enough and the last admit was long enough ago
        while self.admit_queue and (self.admit_queue[0] not in self.waiting or self.admit_queue[0] in self.blocked_ids):
            self.admit_queue.popleft()
        # One person at a time: each person spends at least "wait_before_seconds"
        # in the waiting room, and admits are at least "seconds_between_admits"
        # apart, whoever is next. That gap is also the servant's window to act on
        # the last person's profile picture.
        before = float(r.get("wait_before_seconds", 10))
        gap = float(r.get("seconds_between_admits", 10))
        if (self.active and r.get("enabled") and self.admit_queue
                and now - self.arrived.get(self.admit_queue[0], now) >= before
                and now - self.last_admit >= gap):
            uid = self.admit_queue.popleft()
            self.last_admit = now
            out.append(act("admit", user_id=uid, log="admitted"))
            out.append(act("notify_staff", text=f"Admitted {self.waiting.get(uid, 'someone')}{self._at()}."))
        return out

    def camera_result(self, user_id: int, video_on: bool) -> list[Action]:
        if video_on or user_id not in self.people:
            return []
        name = self.people[user_id].name
        return [self._send_back(user_id, "camera rule: back to waiting room"),
                act("notify_staff", text=f"{name} had no camera on after admitting, so I sent them back to the waiting room.")]

    # ---- names
    NAME_NOTE = ("To change your screen name, send a private chat message to a co-host. "
                 "We suggest first name, last initial, and state, like Pat S - OH.")
    GENERIC = re.compile(r"^(zoom user|iphone|ipad)( \d+)?$", re.I)

    def _generic(self, name: str) -> bool:
        return bool(self.GENERIC.match(name.strip())) and not re.search(r"\d", name)

    def _next_generic(self) -> str:
        self.generic_count += 1
        return f"Zoom User {self.generic_count}"

    def _next_duplicate(self, name: str, user_id: int) -> str:
        """If the name is already in the meeting or the waiting room, return it with
        the next number ("Pat S" -> "Pat S 1", then "Pat S 2"). Otherwise ""."""
        base = name.strip()
        if not base:
            return ""
        taken = [p.name.strip() for p in self.people.values()]
        taken += [n.strip() for uid, n in self.waiting.items() if uid != user_id]
        if base.lower() not in (t.lower() for t in taken):
            return ""
        pat = re.compile(r"^" + re.escape(base) + r"(?: (\d+))?$", re.I)
        nums = [int(m.group(1) or 0) for t in taken if (m := pat.match(t))]
        return f"{base} {max(nums) + 1}"
