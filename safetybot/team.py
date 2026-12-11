"""The team side of the rules: the bot as one member of the facilitation team.

Everything here is plain rules with no Zoom, Telegram or WhatsApp code, like
engine.py, so it can be read and tested without a meeting. Engine inherits
these methods (class Engine(TeamRules)).

What's here:
  - co-host on request from the team chat (/cohost), checked against the
    servant list, refused when a look-alike name is in the meeting
  - two co-hosts agreeing to make a guest co-host ("override cohost NAME")
  - the host safety net: never leave a meeting with only the bot as host
  - speaking up when the bot stops being co-host
  - Anchors: never removed, and the team is told when one leaves
  - the lane board: who has the waiting room, chat, video...
  - watch flags for one meeting: alerts on rename, hand, leaving, rejoining
  - no re-admitting someone the bot removed
  - incident drafts after every removal; an hourly handoff summary
  - attendance verification windows and form links
  - "status", for hosts in Zoom and servants in the team chat

Names: participants' names go to hosts inside Zoom, as before. In the team
chat (Telegram, WhatsApp) they're left out unless the group turns on
[team] names_in_team_chat. Servants' own names (from the servant list) are
used in the team chat, since servants are already known there.
"""
from __future__ import annotations

import re
import secrets
from collections import deque
from datetime import datetime, timedelta

from .engine_base import Action, act, normalize


VOA_EMAIL_DEFAULT = "This confirms that {screen_name} attended {meeting_name} (Zoom meeting ID {meeting_id}) on {date}, from {start} to {end} {timezone}.\n\nThis is an open meeting of Alcoholics Anonymous. The group keeps no attendance records.\n\nMembers are anonymous. The name above is the screen name used in the meeting, and it can't be checked against anyone's legal name.\n\nAttendance was checked automatically: this person asked for verification at the start of the meeting and was still present at {deadline}."


def _spaced_id(number) -> str:
    """Zoom meeting ID written the way Zoom shows it: 123 4567 8901, 123 456 7890 or 123 456 789."""
    d = "".join(c for c in str(number) if c.isdigit())
    if len(d) == 11:
        return f"{d[:3]} {d[3:7]} {d[7:]}"
    if len(d) == 10:
        return f"{d[:3]} {d[3:6]} {d[6:]}"
    if len(d) == 9:
        return f"{d[:3]} {d[3:6]} {d[6:]}"
    return d


class TeamRules:
    # ------------------------------------------------------------ setup
    def _team_init(self):
        self.is_host = False                    # the bot itself holds host
        self.lanes: dict[str, str] = {}         # lane -> servant label
        self.on_break: dict[str, str] = {}      # servant label -> lane they stepped away from
        self.checked_in: set[str] = set()       # servant labels checked in this session
        self.watch_names: set[str] = set()      # normalized names flagged for this meeting
        self.watch_ids: set[int] = set()
        self.removed_names: set[str] = set()    # normalized names the bot removed this meeting
        self.removed_ids: set[int] = set()
        self.override: dict[str, tuple] = {}    # normalized guest name -> (time, first co-host id)
        self.counts: dict[str, int] = {}        # for the handoff summary, since the last one
        self.last_summary_key = ""
        self.last_hostless_alert = -1e9
        self.last_host_pass = -1e9
        self.anchor_present: set[int] = set()
        self.verify_open = False
        self.verify_key = ""                    # which meeting start the window belongs to
        self.verify_sent = 0
        self.verify_late = 0
        self.presence = ""                      # set by the Zoom side: where the bot is when not running
        self.resume = None                      # (stage, held) kept across a handoff
        self.drops_done: set[str] = set()       # "name@YYYY-MM-DD HH:MM" already posted
        # Email verification (mode = "email"): one session per meeting start. Addresses are
        # held in memory only until the verification is sent, then forgotten.
        self.voa: dict[int, dict] = {}          # user id -> {"email", "name", "code", "confirmed", ...}
        self.voa_start: datetime | None = None  # the meeting start this session belongs to
        self.voa_lists = None                   # VoaLists (fingerprints only), set by the Zoom side
        self.name_lists = None                  # NameLists: the hashed remove list, set by the Zoom side
        self.claimed: dict[str, str] = {}       # 'telegram:account' -> Zoom name said this meeting (memory only)
        self.drop_store = None                  # DropStore: chat drops added from the team chat, set by the Zoom side
        self.local_now = datetime.now           # the meeting's local time (the Zoom side sets the timezone)
        self.chat_open: bool | None = None      # Zoom's own chat setting: can participants chat freely?
        self.chat_closed = False                # the helper's "chat closed": a slow mode of several minutes
        self.chat_closed_since = 0.0
        self.chat_reminded = False
        self.voa_reminded = False
        self.voa_last_purge = ""

    def team(self) -> dict:
        return self.cfg.get("team", {})

    # ------------------------------------------------------------ names and lists
    def _who(self, name: str) -> str:
        """A participant's name for the team chat: only if the group allows it."""
        return name if self.team().get("names_in_team_chat", False) else "a participant"

    def anchors(self) -> set[str]:
        names = list(self.cfg.get("meeting", {}).get("anchors", [])) + list(self.cfg.get("anchor_slots", {}))
        return {normalize(a) for a in names} - {""}

    def anchor_slot(self, name: str) -> tuple[str, int] | None:
        """(listed Anchor name, approval slot) for a name typed in a command, or None."""
        n = normalize(name)
        slots = self.cfg.get("anchor_slots", {})
        for listed, slot in slots.items():
            if normalize(listed) == n:
                return listed, int(slot)
        found = [(listed, int(slot)) for listed, slot in slots.items() if n and normalize(listed).startswith(n)]
        return found[0] if len(found) == 1 else None

    @staticmethod
    def _exact(name: str) -> str:
        """A screen name compared the way the duplicate-name rule compares it: capitals
        and spaces at the ends don't matter, but punctuation, inner spaces, lane suffixes
        and look-alike letters all do. Used wherever a name alone decides who is trusted."""
        return name.strip().lower()

    def anchor_names(self) -> set[str]:
        """The Anchors' exact screen names, from [meeting] anchors and [anchor_slots]."""
        names = list(self.cfg.get("meeting", {}).get("anchors", [])) + list(self.cfg.get("anchor_slots", {}))
        return {self._exact(a) for a in names} - {""}

    def is_anchor_name(self, name: str) -> bool:
        """True only for an exact match with an Anchor's screen name ("Pat S", "pat s").
        "Pat.S", "PatS" and "Pat S - chat" are not matches: anyone can type those names."""
        return self._exact(name) in self.anchor_names()

    def trusted_lookalike(self, name: str) -> bool:
        """The name is close to an Anchor's or a listed servant's, by the loose comparison
        (punctuation, spacing and lane suffix ignored), but is not exactly it."""
        loose = normalize(self.base_name(name))
        if not loose:
            return False
        trusted = self.anchors() | {normalize(v) for v in self.servants().values()}
        exact = self.anchor_names() | {self._exact(v) for v in self.servants().values()}
        return loose in trusted and self._exact(name) not in exact

    def trusted_name(self, name: str) -> bool:
        """The name is, or looks like, an Anchor's or a listed servant's."""
        loose = normalize(self.base_name(name))
        if not loose:
            return False
        trusted = self.anchors() | {normalize(v) for v in self.servants().values()}
        return loose in trusted

    def is_anchor(self, user_id: int) -> bool:
        p = self.people.get(user_id)
        return bool(p) and self.is_anchor_name(p.name)

    def protected(self, user_id: int) -> bool:
        """Hosts, co-hosts and Anchors: the rules never touch them. An Anchor is known by
        the exact screen name only; a look-alike name gets no special treatment."""
        p = self.people.get(user_id)
        return bool(p) and (p.staff or self.is_anchor_name(p.name))

    def base_name(self, name: str) -> str:
        """A screen name without the lanes the bot added to it: "Pat S - chair, video" is "Pat S"."""
        m = re.match(r"^(.*?)\s+-\s+(.+)$", name.strip())
        lanes = {normalize(x) for x in self.team().get("lanes", ["waiting room", "chat", "video"])}
        if m and all(normalize(part) in lanes for part in m.group(2).split(",")):
            return m.group(1)
        return name

    def servants(self) -> dict[str, str]:
        """'channel:account' -> Zoom screen name, from [telegram.servants] and [whatsapp.servants]."""
        out = {}
        for channel in ("telegram", "whatsapp"):
            for account, name in self.cfg.get(channel, {}).get("servants", {}).items():
                out[f"{channel}:{normalize(str(account)) if channel == 'whatsapp' else str(account).strip()}"] = name
        return {**self.claimed, **out}

    def group_trust(self, channel: str) -> bool:
        """Telegram with no servant list: the team group is the vetting. Anyone in it can give
        commands there (not in private messages), and says their Zoom name once per meeting.
        Nothing about them is saved."""
        return channel == "telegram" and not self.cfg.get("telegram", {}).get("servants")

    def _claim(self, key: str, arg: str) -> tuple[str, str, str]:
        """Find the speaker's Zoom name at the start of arg: (name, rest of arg, problem)."""
        words = arg.split()
        for k in range(len(words), 0, -1):
            want = normalize(" ".join(words[:k]))
            here = [self.base_name(p.name) for p in self.people.values() if normalize(self.base_name(p.name)) == want]
            if here:
                other = [a for a, n in self.claimed.items() if normalize(n) == want and a != key]
                if other:
                    return "", arg, f"Someone else in the team chat already said they're {here[0]} this meeting. Please check with the team."
                return here[0], " ".join(words[k:]), ""
        return "", arg, ""

    def servant_label(self, channel: str, account: str) -> str:
        key = f"{channel}:{normalize(account) if channel == 'whatsapp' else account}"
        return self.servants().get(key, "")

    def _count(self, what: str, n: int = 1):
        self.counts[what] = self.counts.get(what, 0) + n

    def _team_alert(self, text: str, log: str = "") -> list[Action]:
        """The same alert to the hosts in Zoom and to the team chat."""
        return [act("notify_staff", text=text, log=log), act("team_post", text=text)]

    # ------------------------------------------------------------ the bot's own role
    def set_host(self, is_host: bool) -> list[Action]:
        """Called whenever roles change. If the bot ends up as host and the group
        hasn't chosen to let it keep host, pass host to a human co-host."""
        was = self.is_host
        self.is_host = is_host
        if not is_host or was:
            return []
        mode = self.team().get("host_mode", "pass")
        humans = [p for p in self.people.values() if p.staff]
        if mode == "keep":
            out = [act("log_only", log="bot is host (keep mode)")]
            if not humans:
                out += self._hostless_alert()
            return out
        if humans:
            return self._pass_host(humans)
        return self._hostless_alert()

    def _pass_host(self, humans: list) -> list[Action]:
        """Hand host to an Anchor or listed servant first, then whoever has been here longest."""
        self.last_host_pass = self.clock()
        names = {normalize(n) for n in self.servants().values()} | self.anchors()
        humans.sort(key=lambda p: (normalize(p.name) not in names, p.user_id))
        target = humans[0]
        return [act("make_host", user_id=target.user_id, log="bot was host: passed host to a human co-host"),
                act("team_post", text=f"I was host{self._at()}, so I passed host to {target.name}.")]

    def _hostless_alert(self) -> list[Action]:
        self.last_hostless_alert = self.clock()
        text = ("I'm the host and there's no human co-host in the meeting. If I stop, Zoom could hand "
                "host to anyone. Please join and claim host with the host key.")
        return [act("team_post", text=text, log="alert: bot is host with no human co-host"),
                act("notify_staff", text=text)]

    def lost_cohost(self) -> list[Action]:
        """Speak up: never let hosts think the bot is still working when it isn't."""
        note = self.msg("stopped", "Safety bot is no longer co-host and has stopped. "
                        "Hosts are on their own until it's made co-host again.")
        return [act("chat_all", text=note, log="bot lost co-host: told everyone"),
                act("team_post", text=f"{note} ({self._at().strip() or 'now'})")]

    # ------------------------------------------------------------ arrivals and departures
    def team_on_waiting_room(self, user_id: int, name: str) -> tuple[bool, list[Action]]:
        """Checks before the usual waiting-room rules. Returns (hold, actions):
        hold means the bot must not admit this person; a host decides."""
        n = normalize(name)
        out: list[Action] = []
        hold = False
        r = self.rule("no_readmit")
        if r.get("enabled", True) and n and n in self.removed_names:
            if r.get("action", "hold") == "remove":
                out += [act("remove", user_id=user_id, log="removed earlier this meeting: removed again from waiting room"),
                        act("notify_staff", text=f"{name} was removed earlier this meeting and came back. I removed them from the waiting room again.")]
            else:
                hold = True
                out += [act("notify_staff", text=f"{name} was removed earlier this meeting and is back in the waiting room. I won't admit them; a host decides.",
                            log="removed earlier this meeting: held in waiting room")]
        if n and n in self.watch_names:
            out += self._watch_alert(name, "is in the waiting room.", "watched name in waiting room")
        # A name that is, or looks like, an Anchor's or a servant's is never auto-admitted: names
        # can be copied, so a person checks. (Anchors who are users on the account can skip the
        # waiting room entirely; see the README.)
        if self.team().get("hold_trusted_names", True) and self.trusted_name(name):
            hold = True
            out.append(act("notify_staff", text=f"Someone in the waiting room has the name \"{name}\", which is an Anchor's or a servant's "
                                                "name, or very close to it. I won't admit them on my own; a host decides.",
                           log="trusted name in waiting room: held"))
        return hold, out

    def team_on_join(self, user_id: int, name: str) -> list[Action]:
        out: list[Action] = []
        n = normalize(self.base_name(name))
        if self.is_anchor_name(name):
            self.anchor_present.add(user_id)
            out.append(act("log_only", log="Anchor is in the meeting"))
        p = self.people.get(user_id)
        if self.trusted_lookalike(name) and not (p and p.staff):
            out.append(act("notify_staff", text=f"\"{name}\" joined with a name very close to an Anchor's or a servant's. "
                                                "They get no special treatment. Please check who they are.",
                           log="look-alike of a trusted name joined"))
        if n in self.watch_names:
            self.watch_ids.add(user_id)
            out += self._watch_alert(name, "was admitted.", "watched person admitted")
        servant_names = {self._exact(v): v for v in self.servants().values()}
        if self._exact(name) in servant_names and self.team().get("arrival_alerts", True):
            out.append(act("team_post", text=f"{servant_names[self._exact(name)]} is in the meeting.", log="servant arrived"))
        return out

    def team_on_leave(self, user_id: int, name: str) -> list[Action]:
        out: list[Action] = []
        n = normalize(self.base_name(name))
        if user_id in self.anchor_present:
            self.anchor_present.discard(user_id)
            if not self.anchor_present:
                out += self._team_alert(f"The Anchor ({name}) left the meeting{self._at()}. Zoom may take me out too. "
                                        "If you're an Anchor, please join.", log="Anchor left")
        if user_id in self.watch_ids:
            self.watch_ids.discard(user_id)
            out += self._watch_alert(name, "left the meeting.", "watched person left")
        for label in list(self.lanes.values()):
            if normalize(label) == n:
                lanes = [lane for lane, who in self.lanes.items() if who == label]
                for lane in lanes:
                    del self.lanes[lane]
                out.append(act("team_post", text=f"{label} dropped out of the meeting{self._at()}. "
                               f"Uncovered now: {', '.join(lanes)}. Who can take it? Send /take {lanes[0]}",
                               log="servant dropped: lane uncovered"))
        return out

    def note_removed(self, user_id: int, name: str, reason: str = "", remember: bool = True) -> list[Action]:
        """After a removal or hold goes through: remember it for no-readmit (removals only;
        someone sent to the waiting room is already never auto-admitted), count it,
        and post an incident draft to the team chat."""
        if name and remember:
            self.removed_names.add(normalize(name))
            self.removed_ids.add(user_id)
        self._count("removed")
        if not self.team().get("incident_drafts", True):
            return []
        text = (f"Incident draft{self._at()}: {self._who(name or 'someone')} was {reason or 'removed'} by the Safety Helper. "
                "Hosts have the name in Zoom. Please add what you saw to the log.")
        return [act("team_post", text=text, log="incident draft posted")]

    def team_on_rename(self, user_id: int, old: str, new: str) -> list[Action]:
        if user_id in self.watch_ids or normalize(old) in self.watch_names:
            self.watch_ids.add(user_id)
            self.watch_names.add(normalize(new))
            return self._watch_alert(old, f"renamed themselves to {new}.", "watched person renamed",
                                     team_event="renamed themselves.")
        return []

    def team_on_hand(self, user_id: int) -> list[Action]:
        if user_id in self.watch_ids:
            p = self.people.get(user_id)
            return self._watch_alert(p.name if p else "someone", "raised their hand.", "watched person raised hand")
        return []

    def _watch_alert(self, name: str, event: str, log: str, team_event: str = "") -> list[Action]:
        """Hosts in Zoom get the name. The team chat gets it only if the group allows names there."""
        staff_text = f"{name} (watched) {event}"
        if self.team().get("names_in_team_chat", False):
            team_text = staff_text
        else:
            team_text = f"A watched person {team_event or event}"
        return [act("notify_staff", text=staff_text, log=log), act("team_post", text=team_text + self._at())]

    # ------------------------------------------------------------ watch flags
    def set_watch(self, name: str, on: bool, by: str) -> str:
        n = normalize(name)
        if not n:
            return "Say who: watch Pat S"
        matches = [p for p in self.people.values() if normalize(p.name) == n] or \
                  [p for p in self.people.values() if n in normalize(p.name)]
        if on:
            self.watch_names.add(n)
            for p in matches:
                self.watch_ids.add(p.user_id)
                self.watch_names.add(normalize(p.name))
            where = f" ({len(matches)} in the meeting now)" if matches else " (not in the meeting now)"
            return f"Watching {name}{where}. I'll alert on rename, hand, leaving and rejoining until the meeting ends."
        self.watch_names.discard(n)
        for p in matches:
            self.watch_ids.discard(p.user_id)
            self.watch_names.discard(normalize(p.name))
        return f"Stopped watching {name}."

    def watch_list(self) -> str:
        names = [p.name for p in self.people.values() if p.user_id in self.watch_ids]
        if not self.watch_names:
            return "Nobody is on the watch list."
        return f"Watch list: {len(self.watch_names)} name(s); in the meeting now: {', '.join(names) or 'none'}."

    # ------------------------------------------------------------ co-host
    def _lookalikes(self, name: str) -> tuple[list, list]:
        """(exact matches in the meeting, numbered or look-alike copies in the meeting or waiting room)."""
        n = normalize(name)
        exact = [p for p in self.people.values() if normalize(self.base_name(p.name)) == n]
        pat = re.compile(r"^" + re.escape(name.strip()) + r"\s*\d+$", re.I)
        copies = [p.name for p in self.people.values() if pat.match(p.name.strip())]
        copies += [w for w in self.waiting.values() if pat.match(w.strip()) or normalize(w) == n]
        return exact, copies

    def request_cohost(self, label: str, arg: str = "") -> tuple[list[Action], str]:
        """A listed servant asked for co-host, maybe with a lane: /cohost chair, or
        /cohost Pat S chair (their own name in front is fine). Returns (actions, reply)."""
        rest = arg.strip()
        words = rest.split()
        for k in range(len(words), 0, -1):                 # drop their own name if they typed it
            if normalize(" ".join(words[:k])) == normalize(label):
                rest = " ".join(words[k:])
                break
        lane = self._lane(rest) if rest else ""
        if rest and not lane:
            return [], f"Which lane? {', '.join(self.team().get('lanes', ['waiting room', 'chat', 'video']))}"
        out, msg = self._cohost_only(label)
        if lane and (msg.startswith("Done") or msg.startswith("You're already")):
            more, _ = self._lane_command(label, "take", lane)
            out += more
            msg += f" You have {lane}."
        return out, msg

    def _cohost_only(self, label: str) -> tuple[list[Action], str]:
        if not self.active:
            return [], "I'm not running in a meeting right now (not co-host yet)."
        exact, copies = self._lookalikes(label)
        if not exact:
            return [act("log_only", log="co-host request: servant not in meeting")], \
                f"I don't see \"{label}\" in the meeting. Join first, with that exact screen name."
        if len(exact) > 1 or copies:
            text = (f"Co-host refused{self._at()}: someone else here is using a name like \"{label}\". "
                    "Please check the participant list.")
            return [act("notify_staff", text=text, log="co-host refused: look-alike name"),
                    act("team_post", text=text)], \
                "Someone else here is using a name like yours, so I didn't make anyone co-host. Please check the participant list."
        p = exact[0]
        if p.staff:
            return [], "You're already host or co-host."
        if not self.is_host:
            return [act("team_post", text=f"{label} asked for co-host, but I'm not host, so I can't. A host can do it by hand.",
                        log="co-host request: bot is not host")], \
                "Only the host can make co-hosts, and I'm not host right now. A host can do it by hand."
        self._count("co-host requests")
        return [act("make_cohost", user_id=p.user_id, log="co-host granted by request"),
                act("team_post", text=f"{label} made co-host by request{self._at()}.")], "Done. You're co-host."

    def _override(self, host, guest: str) -> list[Action]:
        """Two different co-hosts agree, within 2 minutes, to make a guest co-host."""
        n = normalize(guest)
        if not n:
            return [act("chat_to", user_id=host.user_id, text="Say who: override cohost Pat S")]
        now = self.clock()
        exact, copies = self._lookalikes(guest)
        if len(exact) != 1 or copies:
            return [act("chat_to", user_id=host.user_id,
                        text=f"I can't tell who \"{guest}\" is: {len(exact)} exact match(es), {len(copies)} look-alike(s). Nothing changed.")]
        first = self.override.get(n)
        listed = {normalize(v) for v in self.servants().values()} | self.anchors()
        if first and now - first[0] <= 120 and first[1] != host.user_id:
            if self.team().get("override_needs_listed_cohost", True) and normalize(host.name) not in listed:
                return [act("chat_to", user_id=host.user_id,
                            text="The second co-host has to be on the servant list. Nothing changed.")]
            self.override.pop(n, None)
            if not self.is_host:
                return [act("chat_to", user_id=host.user_id, text="Only the host can make co-hosts, and I'm not host. A host can do it by hand.")]
            return [act("make_cohost", user_id=exact[0].user_id, log="co-host granted by two co-hosts"),
                    act("notify_staff", text=f"{exact[0].name} was made co-host: two co-hosts agreed."),
                    act("team_post", text=f"{self._who(exact[0].name)} was made co-host by two co-hosts{self._at()}.")]
        self.override[n] = (now, host.user_id)
        return [act("notify_staff", text=f"{host.name} asks to make {exact[0].name} co-host. Another co-host who agrees, "
                                         f"send me privately within 2 minutes: override cohost {guest}",
                    log="co-host override: first co-host asked")]

    # ------------------------------------------------------------ lanes
    def _lane(self, arg: str) -> str:
        lanes = self.team().get("lanes", ["waiting room", "chat", "video"])
        a = normalize(arg)
        if not a:
            return ""
        for want in (a, a[:-1] if a.endswith("s") else a):     # "videos" is "video"
            for lane in lanes:
                initials = "".join(w[0] for w in lane.split())
                if want in (normalize(lane), initials.lower()) or normalize(lane).startswith(want):
                    return lane
        return ""

    def _show_lanes(self, *labels: str) -> list[Action]:
        """[team] lane_in_screen_name: rename a servant to show their lanes, "Pat S - chair",
        and back to "Pat S" when they have none."""
        if not (self.team().get("lane_in_screen_name") and self.active):
            return []
        out = []
        for label in labels:
            if not label:
                continue
            here = [p for p in self.people.values() if normalize(self.base_name(p.name)) == normalize(label)]
            if len(here) != 1:
                continue
            mine = [lane for lane, who in self.lanes.items() if who == label]
            want = f"{label} - {', '.join(mine)}" if mine else label
            if here[0].name != want:
                out.append(act("rename", user_id=here[0].user_id, text=want, log="screen name shows lanes"))
        return out

    def lane_board(self) -> str:
        lanes = self.team().get("lanes", ["waiting room", "chat", "video"])
        parts = [f"{lane}: {self.lanes.get(lane, 'OPEN')}" for lane in lanes]
        extra = f" On a break: {', '.join(self.on_break)}." if self.on_break else ""
        return "Lanes now. " + "; ".join(parts) + "." + extra

    def _lane_command(self, label: str, cmd: str, arg: str) -> tuple[list[Action], str]:
        if cmd == "in":
            self.checked_in.add(label)
            lane = self._lane(arg)
            if lane:
                return self._lane_command(label, "take", lane)
            open_lanes = [lane for lane in self.team().get("lanes", ["waiting room", "chat", "video"]) if lane not in self.lanes]
            return [act("team_post", text=f"{label} is here for safety. Open lanes: {', '.join(open_lanes) or 'none'}.",
                        log="servant checked in")], ""
        if cmd == "out":
            self.checked_in.discard(label)
            mine = [lane for lane, who in self.lanes.items() if who == label]
            for lane in mine:
                del self.lanes[lane]
            self.on_break.pop(label, None)
            left = f" Open now: {', '.join(mine)}." if mine else ""
            return [act("team_post", text=f"{label} is signing off.{left}", log="servant signed off")] + self._show_lanes(label), ""
        if cmd == "take":
            lane = self._lane(arg)
            if not lane:
                return [], f"Which lane? {', '.join(self.team().get('lanes', ['waiting room', 'chat', 'video']))}"
            before = self.lanes.get(lane)
            self.lanes[lane] = label
            self.checked_in.add(label)
            note = f" (from {before})" if before and before != label else ""
            return [act("team_post", text=f"{label} has {lane}{note}.", log="lane taken")] + self._show_lanes(label, before or ""), ""
        if cmd == "pass":
            mine = [lane for lane, who in self.lanes.items() if who == label]
            lane = self._lane(arg) or (mine[0] if len(mine) == 1 else "")
            if not lane or self.lanes.get(lane) != label:
                return [], "Which of your lanes? " + (", ".join(mine) or "You don't have one.")
            del self.lanes[lane]
            return [act("team_post", text=f"{label} is passing {lane}. Who's taking it? Send /take {lane}", log="lane passed")] + self._show_lanes(label), ""
        if cmd == "break":
            mine = [lane for lane, who in self.lanes.items() if who == label]
            self.on_break[label] = ", ".join(mine)
            cover = f" Can someone watch {', '.join(mine)}?" if mine else ""
            return [act("team_post", text=f"{label} is stepping away for a minute.{cover}", log="servant on break")], ""
        if cmd == "back":
            self.on_break.pop(label, None)
            return [act("team_post", text=f"{label} is back.", log="servant back from break")], ""
        return [], ""

    # ------------------------------------------------------------ status
    def status_text(self) -> str:
        if not self.active:
            if self.people or self.waiting:
                return "Safety Helper is in the meeting but not co-host, so it's doing nothing. " + (self.presence or "")
            return "Safety Helper: " + (self.presence or "not in a meeting.")
        stage = self.STAGE_NAMES.get(self.stage, str(self.stage))
        held = " (set by a host)" if self.held else ""
        anchor = "an Anchor is here" if self.anchor_present else ("no Anchor here" if self.anchors() else "no Anchor set")
        verify = " Verification window open." if self.verify_open else ""
        return (f"Safety Helper is running as {'host' if self.is_host else 'co-host'}. "
                f"{len(self.people)} in the meeting, {len(self.waiting)} waiting. "
                f"Chat {'closed (one message every ' + str(self.closed_minutes()) + ' minutes)' if self.chat_closed else 'open'}, "
                f"{stage}{held}. "
                f"{anchor.capitalize()}. Watch list: {len(self.watch_names)}.{verify} " + self.lane_board())

    # ------------------------------------------------------------ host commands in Zoom (private chat)
    def team_host_command(self, host, text: str) -> list[Action] | None:
        """More private-chat commands for hosts and co-hosts. None means not one of these."""
        raw = text.strip()
        low = raw.lower()
        m = re.match(r"^(watch|unwatch)\s+(.+)$", raw, re.I)
        if m:
            reply = self.set_watch(m.group(2), m.group(1).lower() == "watch", host.name)
            return [act("chat_to", user_id=host.user_id, text=reply, log=f"{m.group(1).lower()} flag set by host")]
        if low in ("watching", "watch list"):
            return [act("chat_to", user_id=host.user_id, text=self.watch_list())]
        if low == "status":
            return [act("chat_to", user_id=host.user_id, text=self.status_text())]
        m = re.match(r"^override\s+co-?host\s+(.+)$", raw, re.I)
        if m:
            return self._override(host, m.group(1))
        if low in ("chat close", "close chat", "chat open", "open chat"):
            out, msg = self.chat_request("close" in low, host.name)
            return out + [act("chat_to", user_id=host.user_id, text=msg)]
        if low in ("verify open", "voa open", "verify close", "voa close"):
            return self._verify_window(low.endswith("open"), "set by a host")
        m = re.match(r"^(remove)[ _]list[ _](add|delete)\s+(.+)$", raw, re.I)
        if m:
            out, msg = self.list_change(m.group(1).lower(), m.group(3), m.group(2).lower() == "add", host.name)
            return out + [act("chat_to", user_id=host.user_id, text=msg)]
        if low == "lists":
            return [act("chat_to", user_id=host.user_id, text=self.lists_text())]
        m = re.match(r"^list[ _]check\s+(.+)$", raw, re.I)
        if m:
            return [act("chat_to", user_id=host.user_id, text=self.list_check(m.group(1)))]
        m = re.match(r"^post(?:\s+(.*))?$", raw, re.I)
        if m:
            out, msg = self.post_now(m.group(1) or "", host.name)
            return out + [act("chat_to", user_id=host.user_id, text=msg)]
        return None


    # ------------------------------------------------------------ chat open and closed
    # The helper's "chat closed" keeps Zoom's chat set to Everyone (so private messages to
    # servants always work and the helper can see the chat) and slows public chat to one
    # message per person every few minutes. If a host sets Zoom's chat to anything else,
    # the helper closes chat its own way and asks the hosts to set Zoom back to Everyone.
    EVERYONE_STEPS = ("In Zoom: open Chat, click the ... (or the gear) in the chat panel, then "
                      "\"Participants can chat with\", and choose \"Everyone\".")

    def closed_minutes(self) -> int:
        return max(1, int(self.cfg.get("team", {}).get("chat_closed_minutes", 5)))

    def chat_request(self, close: bool, by: str) -> tuple[list[Action], str]:
        if not self.active:
            return [], "I'm not co-host in a meeting right now."
        if self.chat_closed == close:
            return [], f"Chat is already {'closed' if close else 'open'}."
        return self._set_chat_closed(close, by), ""

    def _set_chat_closed(self, close: bool, by: str) -> list[Action]:
        self.chat_closed = close
        out: list[Action] = []
        mins = self.closed_minutes()
        if close:
            self.chat_closed_since = self.clock()
            self.chat_reminded = False
            note = self.msg("chat_closed", "Chat is closed for now because of disruptions. You can post once every {minutes} "
                                           "minutes. Private messages to hosts and co-hosts are always fine.")
            if note:
                out.append(act("chat_all", text=note.replace("{minutes}", str(mins)), log="chat closed: notice posted"))
            out.append(act("notify_staff", text=f"Chat closed by {by}: one message per person every {mins} minutes. "
                                                f"Keep Zoom's chat set to Everyone. {self.EVERYONE_STEPS}"))
            out.append(act("team_post", text=f"{by} closed chat{self._at()}: one message per person every {mins} minutes. "
                                              "/chatopen opens it again."))
        else:
            note = self.msg("chat_opened", "")
            if note:
                out.append(act("chat_all", text=note, log="chat opened: notice posted"))
            out.append(act("team_post", text=f"{by} opened chat again{self._at()}.", log="chat opened"))
        return out

    def on_chat_setting(self, allowed: bool) -> list[Action]:
        """Zoom says whether participants can chat freely (when it changes, and on a regular
        check). Not allowed means a host set Zoom's chat to "Host and co-hosts" or "No one"."""
        was, self.chat_open = self.chat_open, allowed
        if allowed or was is False or not self.active:
            return []
        out = [] if self.chat_closed else self._set_chat_closed(True, "A host")
        out += [act("notify_staff", text="Zoom's chat was set to hosts only. I close chat with slow mode instead, so "
                                         "private messages to servants keep working and I can still see the chat. "
                                         f"Please set it back: {self.EVERYONE_STEPS}", log="Zoom chat set to hosts only"),
                act("team_post", text="A host set Zoom's chat to hosts only. Please set it back to Everyone; "
                                      "I've closed chat my way (slow mode).")]
        return out

    def _chat_tick(self) -> list[Action]:
        mins = int(self.cfg.get("team", {}).get("chat_closed_reminder_minutes", 15) or 0)
        if (mins and self.active and self.chat_closed and not self.chat_reminded
                and self.clock() - self.chat_closed_since >= mins * 60):
            self.chat_reminded = True
            return [act("team_post", text=f"Chat has been closed for {mins} minutes. Open it again when it's safe: /chatopen")]
        return []

    # ------------------------------------------------------------ hashed remove list
    LIST_LABEL = {"remove": "remove"}

    def screen_name_action(self) -> str:
        """What to do with a remove-list name: "remove", or "alert" (alert only: keep it in
        the waiting room and tell the hosts)."""
        r = self.rule("name_lists")
        return str(r.get("screen_name_action", "remove")).lower()

    def on_list(self, which: str, name: str) -> bool:
        return bool(self.name_lists) and self.name_lists.has(which, name)

    def list_change(self, which: str, arg: str, add: bool, by: str) -> tuple[list[Action], str]:
        """/remove_list_add NAME and friends. Names are stored only as fingerprints, so the
        list can't be shown; the reply says how many names it holds."""
        from .namelists import clean_name
        label = self.LIST_LABEL[which]
        if not self.name_lists:
            return [], "The name lists aren't set up on this bot."
        name = clean_name(arg)
        if not normalize(name):
            return [], f"Which name? Like: /{which}_list_{'add' if add else 'delete'} Ben Dover"
        if add:
            done = self.name_lists.add(which, name)
            msg = (f"Added to the {label} list" if done else f"That name was already on the {label} list")
        else:
            done = self.name_lists.drop(which, name)
            msg = (f"Taken off the {label} list" if done else f"That name wasn't on the {label} list")
        msg += f". It has {self.name_lists.count(which)} names. Spelling variants are separate names."
        out = [act("log_only", log=f"{label} list: a name {'added' if add else 'dropped'} by {by}")] if done else []
        if add and self.active:
            n = normalize(name)
            for uid, wname in list(self.waiting.items()):
                if normalize(wname) != n or uid in self.flagged_waiting:
                    continue
                self.flagged_waiting.add(uid)
                if which == "remove" and self.screen_name_action() == "remove":
                    out.append(act("remove", user_id=uid, log="remove-list name removed from waiting room (just listed)"))
                    msg += " Someone with that name was in the waiting room, and I removed them."
                else:
                    out.append(act("notify_staff", text=f"{wname} was just added to the {label} list and is in the waiting room. "
                                                         "I won't admit them; a host decides."))
                    msg += " Someone with that name is in the waiting room. I won't admit them."
            if any(normalize(p.name) == n for p in self.people.values()):
                msg += " Someone with that name is in the meeting now. Listing them doesn't remove them; a host does."
        return out, msg

    def lists_text(self) -> str:
        if not self.name_lists:
            return "The name lists aren't set up on this bot."
        return (f"Remove list: {self.name_lists.count('remove')} names. "
                "They're stored as fingerprints, so I can't show them. To check one name: /list_check NAME")

    def list_check(self, arg: str) -> str:
        from .namelists import clean_name
        name = clean_name(arg)
        return "That name is on the remove list." if self.on_list("remove", name) else "That name isn't on the remove list."

    # ------------------------------------------------------------ team chat commands (Telegram, WhatsApp)
    TEAM_HELP = ("Commands: /cohost [YOUR ZOOM NAME] [LANE] (make me co-host, and take a lane), /in [YOUR ZOOM NAME] [lane], /out, /take LANE, /pass [LANE], /break, /back, "
                 "/lanes, /status, /watch NAME, /unwatch NAME, /watching, /chatclose, /chatopen, /chatreset, /slow1, /slow2, /report [YYYY-MM], "
                 "/anchor, /handoff ANCHOR, /join, /post NAME (/post ? for the names), /add_chat NAME TEXT [TIME], /remove_chat NAME, /remove_list_add NAME, /remove_list_delete NAME, "
                 "/lists, /list_check NAME, /help")

    ADMIN_ONLY = {"add_chat", "addchat", "remove_chat", "removechat"}

    def on_team_message(self, channel: str, account: str, reply_to: str, text: str, display: str = "",
                        admin: bool = False) -> list[Action]:
        """A message from the team chat. Only slash commands (WhatsApp: with or without the slash).
        Only servants on the list get anything done; anyone else gets one polite line."""
        t = text.strip()
        if channel == "whatsapp" and not t.startswith("/"):
            t = "/" + t
        if not t.startswith("/"):
            return []
        word, _, arg = t[1:].partition(" ")
        cmd = word.split("@")[0].lower()        # Telegram adds @botname in groups
        arg = arg.strip()
        label = self.servant_label(channel, account)

        def reply(msg):
            return [act("team_reply", to=reply_to, text=msg)] if msg else []

        if self.group_trust(channel):
            if reply_to == f"telegram:{account}":      # a private message to the bot
                return reply("I only take commands in the team group chat. Please send it there.") + \
                    [act("log_only", log="telegram command in a private message: turned away")]
            key = f"telegram:{account}"
            if cmd in ("cohost", "in") and not label:
                name, rest, problem = self._claim(key, arg)
                if problem:
                    return reply(problem) + [act("log_only", log="team chat: Zoom name already claimed")]
                if not name:
                    return reply(f"Which Zoom screen name is yours? Send /{cmd} YOUR NAME"
                                 f"{' LANE' if cmd == 'cohost' else ''}, exactly as it shows in Zoom. You need to be in the meeting.")
                self.claimed[key], label, arg = name, name, rest
            elif cmd in ("out", "take", "pass", "break", "back") and not label:
                return reply("Tell me your Zoom name first: /in YOUR NAME, or /cohost YOUR NAME.")
            label = label or display or "a team member"

        if cmd in ("help", "start"):
            return reply(self.TEAM_HELP + ("" if label else " (You're not on the servant list yet, so ask whoever keeps it.)"))
        if not label:
            return reply("You're not on the servant list, so I can't take commands from you. Ask whoever keeps the list.") + \
                [act("log_only", log=f"{channel} command from someone not on the servant list")]
        if cmd in self.ADMIN_ONLY and not admin:
            return reply("Only the team group's admins can change the chat posts. Ask one, or edit them on the server.") + \
                [act("log_only", log=f"admin-only command refused: {cmd}")]
        if cmd == "cohost":
            out, msg = self.request_cohost(label, arg)
            return out + reply(msg)
        if cmd in ("in", "out", "take", "pass", "break", "back"):
            out, msg = self._lane_command(label, cmd, arg)
            return out + reply(msg)
        if cmd == "lanes":
            return reply(self.lane_board())
        if cmd == "status":
            return reply(self.status_text())
        if cmd in ("watch", "unwatch"):
            msg = self.set_watch(arg, cmd == "watch", label)
            return [act("log_only", log=f"{cmd} flag set from team chat")] + reply(msg)
        if cmd == "watching":
            return reply(self.watch_list())
        if cmd in ("chatreset", "slow1", "slow2"):
            if not self.active:
                return reply("I'm not co-host in a meeting right now.")
            fake = type("Servant", (), {"name": label, "user_id": 0})()
            out = self._host_command(fake, {"chatreset": "chat reset", "slow1": "slow 1", "slow2": "slow 2"}[cmd])
            out = [a for a in out if not (a.kind == "chat_to" and a.user_id == 0)]
            return out + reply("Done. " + self.STAGE_NAMES.get(self.stage, "") + ".")
        if cmd == "report":
            return [act("team_report", to=reply_to, text=arg)]
        if cmd == "post":
            out, msg = self.post_now(arg, label)
            return out + reply(msg)
        if cmd in ("add_chat", "addchat"):
            out, msg = self.add_chat(arg, label)
            return out + reply(msg)
        if cmd in ("remove_chat", "removechat"):
            out, msg = self.remove_chat(arg)
            return out + reply(msg)
        m = re.match(r"^(remove)_?list_?(add|delete)$", cmd)
        if m:
            out, msg = self.list_change(m.group(1), arg, m.group(2) == "add", label)
            return out + reply(msg)
        if cmd in ("chatclose", "chatopen"):
            out, msg = self.chat_request(cmd == "chatclose", label)
            return out + reply(msg)
        if cmd == "lists":
            return reply(self.lists_text())
        if cmd in ("list_check", "listcheck"):
            return reply(self.list_check(arg))
        if cmd == "anchor":
            return [act("anchor_status", to=reply_to)]
        if cmd == "join":
            return [act("join_now", to=reply_to)]
        if cmd == "handoff":
            out, msg = self.request_handoff(arg, label)
            for a in out:
                if a.kind == "handoff":
                    a.to = reply_to
            return out + reply(msg)
        if any(d["name"] == cmd for d in self.drops()):
            out, msg = self.post_now(cmd, label)
            return out + reply(msg)
        return reply("I don't know that one. " + self.TEAM_HELP)

    # ------------------------------------------------------------ Anchor handoff
    def request_handoff(self, arg: str, by: str) -> tuple[list[Action], str]:
        """/handoff NAME: switch the Anchor the bot is joined through. The new Anchor must be
        listed in [anchor_slots] and in the meeting, signed in. If the bot is host, host goes
        to the new Anchor first, so the meeting is never left without a host. The new Anchor
        makes the bot host again after it rejoins (a host can't be claimed with the key while
        someone is host)."""
        slots = self.cfg.get("anchor_slots", {})
        if not slots:
            return [], "No Anchors are set up for handoff ([anchor_slots] in the settings)."
        found = self.anchor_slot(arg)
        if not found:
            return [], "Which Anchor? " + ", ".join(slots)
        name, slot = found
        here = [p for p in self.people.values() if normalize(p.name) == normalize(name)]
        if not here:
            return [], f"{name} isn't in the meeting. They join first, signed in to Zoom, then send /handoff again."
        out: list[Action] = []
        if self.is_host:
            out.append(act("make_host", user_id=here[0].user_id, log="handoff: host passed to the new Anchor"))
        out.append(act("team_post", text=f"{by} started a handoff to {name}{self._at()}. I'll leave and rejoin through them, "
                                         "back in about 2 minutes. The previous Anchor, please stay until I say it's done.",
                       log="handoff requested"))
        out.append(act("handoff", user_id=slot, text=name))
        return out, ""

    def begin_handoff(self, name: str) -> list[Action]:
        """The bot is about to leave for a handoff: stop quietly (no "stopped" alarm),
        tell the meeting, keep what it knows about the meeting, and forget the seat-by-seat details."""
        self.resume = (self.stage, self.held)
        self.active = False
        self.is_host = False
        self._reset_roster()
        note = self.msg("handoff", "Safety Helper is switching over and will be back in about 2 minutes. Hosts, please cover.")
        return [act("chat_all", text=note, log="handoff: told the meeting")]

    def _reset_roster(self):
        """Forget per-seat details (Zoom ids can change when the bot rejoins). Keep names:
        the watch list, who was removed, lanes and counts."""
        for d in (self.people, self.waiting, self.arrived, self.recent_chat, self.hands, self.hand_up,
                  self.joined, self.last_post, self.strikes, self.noted, self.generic_from):
            d.clear()
        self.admit_queue.clear()
        for st in (self.flagged_waiting, self.blocked_ids, self.seen_ids, self.watch_ids,
                   self.removed_ids, self.anchor_present):
            st.clear()

    def meeting_over(self) -> list[Action]:
        """The bot is out of the meeting, not by handoff: the meeting ended, or it was taken
        out. Forget the meeting (watch flags are for one meeting). Lanes and counts stay."""
        self.active = False
        self.is_host = False
        self.resume = None
        self._reset_roster()
        self.watch_names.clear()
        self.removed_names.clear()
        self.blocked_names.clear()
        self.seen_names.clear()
        self.override.clear()
        self.stage, self.held = 0, False
        self.chat_closed = False
        self.verify_open = False
        self.claimed.clear()
        return [act("log_only", log="meeting over: per-meeting memory cleared")]

    # ------------------------------------------------------------ chat drops
    DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

    def drops(self) -> list[dict]:
        """Drops from the settings, then ones added from the team chat (/add_chat).
        An added drop with the same name replaces the settings one."""
        added = self.drop_store.all() if self.drop_store else []
        names = {normalize(d["name"]) for d in added}
        base = [d for d in self.cfg.get("chat_drops", []) if d.get("name") and d.get("text")
                and normalize(d["name"]) not in names]
        return base + [dict(d, added=True) for d in added]

    # ---- meeting start times, for "+15" drops and {next_meeting}
    def meeting_starts(self):
        """[meeting] starts, else [verification] starts, else "hourly"."""
        return self.cfg.get("meeting", {}).get("starts") or self._verify_cfg().get("starts") or "hourly"

    def _is_start(self, t: datetime) -> bool:
        starts = self.meeting_starts()
        return t.minute == 0 if starts == "hourly" else t.strftime("%H:%M") in [s.zfill(5) for s in starts]

    def next_meeting(self, now: datetime | None = None) -> datetime:
        now = (now or self.local_now()).replace(second=0, microsecond=0)
        t = now + timedelta(minutes=1)
        for _ in range(2 * 24 * 60):
            if self._is_start(t):
                return t
            t += timedelta(minutes=1)
        return t

    def _fill_drop(self, text: str) -> str:
        now = self.local_now()
        fmt = lambda d: d.strftime("%I:%M %p").lstrip("0")
        return text.replace("{next_meeting}", fmt(self.next_meeting(now))).replace("{now}", fmt(now))

    def _drop_messages(self, d: dict) -> list[str]:
        """The chat messages for one drop: a blank line starts a new message. Extra
        languages ([meeting] languages) follow, from text_es and so on."""
        parts = []
        for lang in [""] + list(self.cfg.get("meeting", {}).get("languages", [])[1:]):
            text = self._fill_drop(d.get(f"text_{lang}" if lang else "text", ""))
            parts += [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        return parts

    def _post_drop(self, d: dict, why: str) -> list[Action]:
        msgs = self._drop_messages(d)
        out = [act("chat_all", text=m) for m in msgs]
        out[0].log = f"chat drop posted: {d['name']} ({why})"
        self._count("chat drops")
        if self.team().get("announce_drops", False):
            out.append(act("team_post", text=f"Chat drop \"{d['name']}\" posted{self._at()}."))
        return out

    def post_names(self) -> str:
        names = [d["name"] for d in self.drops()]
        return ("Chats you can post: " + ", ".join(names) + ". Send /post NAME.") if names else "No chats are set up to post."

    def post_now(self, name: str, by: str) -> tuple[list[Action], str]:
        """/post NAME posts a chat drop. /post or /post ? lists the names."""
        if name.strip() in ("", "?"):
            return [], self.post_names()
        if not self.active:
            return [], "I'm not co-host in a meeting, so I can't post to the chat."
        n = normalize(name)
        found = [d for d in self.drops() if normalize(d["name"]) == n] or \
                [d for d in self.drops() if n and normalize(d["name"]).startswith(n)]
        if len(found) != 1:
            return [], "I don't have a chat called that. " + self.post_names()
        return self._post_drop(found[0], f"by {by}"), f"Posted \"{found[0]['name']}\"."

    BUILT_IN = {"help", "start", "cohost", "in", "out", "take", "pass", "break", "back", "lanes", "status", "watch",
                "unwatch", "watching", "chatreset", "slow1", "slow2", "report", "post", "chatclose", "chatopen",
                "lists", "list_check", "listcheck", "anchor", "join", "handoff", "add_chat", "remove_chat",
                "remove_list_add", "remove_list_delete"}

    def add_chat(self, arg: str, by: str) -> tuple[list[Action], str]:
        """/add_chat NAME TEXT [TIME]: save a chat drop from the team chat."""
        from .chatdrops import parse_add
        if not self.drop_store:
            return [], "I can't save chat drops here (no place to keep them)."
        if not arg.strip():
            return [], ('Like this: /add_chat chat_big_book "If you would like a Big Book, ..." none. '
                        "The time at the end can be :15 (15 past every hour), 19:30 (each day), "
                        "+15 (15 minutes after each meeting starts), or none (by command only). "
                        "{next_meeting} in the text becomes the next meeting's start time.")
        drop, problem = parse_add(arg)
        if not drop:
            return [], problem
        if drop["name"] in self.BUILT_IN or re.match(r"^remove_?list_?(add|delete)$", drop["name"]):
            return [], f"/{drop['name']} is already a command. Pick another name, like chat_{drop['name']}."
        replaced = self.drop_store.put(drop)
        when = ", ".join(f"{a[1:]} minutes after each meeting starts" if a.startswith("+") else a for a in drop["at"])
        log = act("log_only", log=f"chat drop {'replaced' if replaced else 'added'} from team chat: {drop['name']}")
        return [log], (f"{'Replaced' if replaced else 'Saved'} /{drop['name']}"
                       f"{', posted ' + when if when else ', posted only by command'}. "
                       f"Post it now with /{drop['name']}. It reads: {self._fill_drop(drop['text'])}")

    def remove_chat(self, arg: str) -> tuple[list[Action], str]:
        name = arg.strip().lstrip("/").lower()
        if not self.drop_store or not name:
            return [], "Which one? /remove_chat NAME. Drops in the settings file are changed there."
        if self.drop_store.remove(name):
            return [act("log_only", log=f"chat drop removed from team chat: {name}")], f"Removed /{name}."
        if any(normalize(d["name"]) == normalize(name) for d in self.drops()):
            return [], f"{name} is in the settings file, so it's changed there, not from the chat."
        return [], f"There's no added chat drop called {name}."

    def drops_list(self) -> str:
        ds = self.drops()
        if not ds:
            return "No chat drops are set up."
        parts = []
        for d in ds:
            days = f" on {', '.join(d['days'])}" if d.get("days") else ""
            when = [f"{a[1:]} minutes after each meeting starts" if a.startswith("+") else a for a in d.get("at", [])]
            parts.append(f"{d['name']}: {', '.join(when) or 'by command only'}{days} "
                         f"({len(self._drop_messages(d))} message(s))")
        return "Chat drops. " + "; ".join(parts) + ". Post one now with /post NAME, or /NAME for ones added with /add_chat."

    def drops_tick(self, wall: str) -> list[Action]:
        """Post each drop at its times: ":MM" is that many minutes past every hour,
        "HH:MM" a set time each day. Only while co-host; never twice for the same time."""
        out: list[Action] = []
        hhmm = wall[11:16]
        try:
            day = self.DAYS[__import__("datetime").date.fromisoformat(wall[:10]).weekday()]
        except ValueError:
            return out
        for d in self.drops():
            days = [x.strip().lower()[:3] for x in d.get("days", [])]
            if days and day not in days:
                continue
            for at in d.get("at", []):
                at = at.strip()
                if at.startswith("+"):
                    try:
                        hit = self._is_start(datetime.strptime(wall[:16], "%Y-%m-%d %H:%M") - timedelta(minutes=int(at[1:])))
                    except ValueError:
                        hit = False
                else:
                    hit = (at.startswith(":") and hhmm[3:5] == at[1:3].zfill(2)) or \
                          (len(at) >= 4 and not at.startswith(":") and hhmm == at.zfill(5))
                key = f"{d['name']}@{wall[:16]}"
                if hit and key not in self.drops_done:
                    self.drops_done.add(key)
                    out += self._post_drop(d, "on schedule")
        if len(self.drops_done) > 500:          # forget old ones
            self.drops_done = {k for k in self.drops_done if k.endswith(wall[:16])}
        return out

    # ------------------------------------------------------------ attendance verification
    def _verify_cfg(self) -> dict:
        return self.cfg.get("verification", {})

    def verify_request(self, user_id: int, text: str) -> list[Action] | None:
        """A member's private message to the bot. Returns None when it isn't a verification request."""
        v = self._verify_cfg()
        if not v.get("enabled"):
            return None
        if v.get("mode", "link") == "email":
            return self._voa_email(user_id, text)
        words = [w.lower() for w in v.get("keywords", ["verify", "verification", "voa", "attendance", "court", "slip"])]
        low = text.lower()
        if not any(re.search(r"\b" + re.escape(w) + r"\b", low) for w in words):
            return None
        if self.verify_open:
            self.verify_sent += 1
            self._count("verification links")
            msg = self.msg("verify_link", "Here's the attendance verification form: {url} Please fill it in before the meeting ends.")
            return [act("chat_to", user_id=user_id, text=msg.replace("{url}", v.get("form_url", "")), log="verification link sent")]
        self.verify_late += 1
        msg = self.msg("verify_late", "Verification requests are taken in the first {minutes} minutes of the meeting. "
                                      "Please ask at the start of the next meeting.")
        return [act("chat_to", user_id=user_id, text=msg.replace("{minutes}", str(v.get("window_minutes", 15))),
                    log="late verification request answered")]

    def _verify_window(self, open_: bool, why: str) -> list[Action]:
        v = self._verify_cfg()
        if not v.get("enabled"):
            return [act("log_only", log="verification is turned off in the settings")]
        if open_ == self.verify_open:
            return []
        self.verify_open = open_
        if open_ and v.get("mode", "link") == "email":
            self.verify_sent = self.verify_late = 0
            msg = self.msg("voa_open", "Attendance verification is open for {minutes} minutes. Send me a private chat message "
                                       "with your email address, and I'll email you a code to confirm it.")
            return [act("chat_all", text=msg.replace("{minutes}", str(v.get("window_minutes", 10))), log=f"verification window open ({why})"),
                    act("team_post", text=f"Verification window open{self._at()}.")]
        if not open_ and v.get("mode", "link") == "email":
            asked = len(self.voa)
            confirmed = sum(1 for r in self.voa.values() if r.get("confirmed"))
            msg = self.msg("verify_closed", "Attendance verification is closed for this meeting.")
            return [act("chat_all", text=msg, log=f"verification window closed ({why})"),
                    act("team_post", text=f"Verification requests closed{self._at()}: {asked} asked, {confirmed} confirmed so far. "
                                          f"Verifications go out at minute {v.get('send_after_minutes', 50)}.")]
        if open_:
            self.verify_sent = self.verify_late = 0
            msg = self.msg("verify_open", "Attendance verification is open for {minutes} minutes. Send me a private chat message "
                                          "saying \"verify\" and I'll send you the form.")
            return [act("chat_all", text=msg.replace("{minutes}", str(v.get("window_minutes", 15))), log=f"verification window open ({why})"),
                    act("team_post", text=f"Verification window open{self._at()}.")]
        msg = self.msg("verify_closed", "Attendance verification is closed for this meeting.")
        return [act("chat_all", text=msg, log=f"verification window closed ({why})"),
                act("team_post", text=f"Verification closed{self._at()}: {self.verify_sent} form link(s) sent, "
                                      f"{self.verify_late} late request(s) answered.")]

    # ------------------------------------------------------------ email verification
    EMAIL_RE = re.compile(r"[\w.+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+", re.I)
    YES = {"yes", "y", "yeah", "yep", "si", "sí", "ok", "okay", "sure"}
    NO = {"no", "n", "nope", "no thanks"}

    def _voa_text(self, key: str, default: str, **fill) -> str:
        t = self.msg(key, default)
        for k, val in fill.items():
            t = t.replace("{" + k + "}", str(val))
        return t

    def _voa_times(self) -> dict:
        v = self._verify_cfg()
        start = self.voa_start or datetime.now()
        end = start + timedelta(minutes=int(v.get("meeting_minutes", 60)))
        fmt = lambda d: d.strftime("%I:%M %p").lstrip("0")
        label = self.time_label() if self.time_label else ""
        return {"date": start.strftime("%A, %B %d, %Y").replace(" 0", " "), "start": fmt(start), "end": fmt(end),
                "timezone": label.split()[-1] if label else "",
                "deadline": fmt(start + timedelta(minutes=int(v.get("send_after_minutes", 50)))),
                "meeting_name": v.get("meeting_name", "the online meeting"),
                "meeting_id": _spaced_id(self.cfg.get("meeting", {}).get("number", ""))}

    def _voa_email(self, user_id: int, text: str) -> list[Action] | None:
        v = self._verify_cfg()
        p = self.people.get(user_id)
        r = self.voa.get(user_id)
        t = text.strip()
        say = lambda msg, log="": [act("chat_to", user_id=user_id, text=msg, log=log)]
        # 1. answering "remember this address?"
        if r and r.get("ask_remember") and t.lower().strip(".! ") in self.YES | self.NO:
            r["ask_remember"] = False
            if t.lower().strip(".! ") in self.YES and self.voa_lists:
                self.voa_lists.remember(r["email"], int(v.get("remember_days", 14)))
                return say(self._voa_text("voa_remembered", "Done. This address is remembered for {days} days, so you won't need a code before then.",
                                          days=v.get("remember_days", 14)), "verification address remembered")
            return say(self._voa_text("voa_not_remembered", "OK, it won't be remembered. You'll get a new code next time."))
        # 2. pasting the code
        m = re.fullmatch(r"\s*(\d{6})\s*", t)
        if m and r and not r.get("confirmed"):
            r["tries"] = r.get("tries", 0) + 1
            if m.group(1) == r.get("code"):
                r["confirmed"] = True
                r["ask_remember"] = True
                return say(self._voa_text("voa_confirmed", "Thank you, that's confirmed. Your verification will be emailed at {deadline} "
                                          "if you're still in the meeting. Do you want this address remembered for {days} days, "
                                          "so you won't need a code next time? Reply yes or no.",
                                          days=v.get("remember_days", 14), **self._voa_times()), "verification code confirmed")
            if r["tries"] >= int(v.get("code_tries", 5)):
                self.voa.pop(user_id, None)
                return say("That code didn't match, and that was the last try for this meeting. A host can help.",
                           "verification code: too many tries")
            return say("That code doesn't match. Please check the email and paste the 6 numbers again.")
        # 3. giving an email address
        em = self.EMAIL_RE.search(t)
        if not em:
            words = [w.lower() for w in v.get("keywords", ["verify", "verification", "voa", "attendance", "court", "slip"])]
            if any(re.search(r"\b" + re.escape(w) + r"\b", t.lower()) for w in words):
                if self.verify_open:
                    return say(self._voa_text("voa_how", "Please send me your email address in a private message. I'll email you a code to confirm it."))
                return self._voa_late(user_id)
            return None
        address = em.group(0)
        if not self.verify_open:
            return self._voa_late(user_id)
        if r:
            return say("You've already asked for verification in this meeting. "
                       + ("It's confirmed." if r.get("confirmed") else "Please paste the code from your email."))
        if len(self.voa) >= int(v.get("max_requests", 60)):
            return say("Verification requests are full for this meeting. Please ask a host.", "verification: meeting limit reached")
        lists = self.voa_lists
        if lists and lists.is_blocked(address):
            return say("I can't send email to that address.", "verification: blocked address")
        name = p.name if p else ""
        if lists and lists.is_remembered(address):
            self.voa[user_id] = {"email": address, "name": name, "confirmed": True}
            self._count("verification requests")
            return say(self._voa_text("voa_known", "This address is remembered, so no code is needed. Your verification will be "
                                      "emailed at {deadline} if you're still in the meeting.", **self._voa_times()),
                       "verification request: remembered address")
        if lists and lists.codes_today(address) >= int(v.get("codes_per_address_per_day", 3)):
            return say("That address has had the most codes allowed today. Please try again tomorrow, or ask a host.",
                       "verification: daily code limit for an address")
        code = f"{secrets.randbelow(1_000_000):06d}"
        self.voa[user_id] = {"email": address, "name": name, "code": code, "confirmed": False}
        if lists:
            lists.note_code(address)
        self._count("verification requests")
        times = self._voa_times()
        body = self._voa_text("voa_code_email",
                              "Someone asked for a meeting attendance confirmation to be sent to this address.\n\n"
                              "If that was you, your code is {code}. Paste it into the private chat with the Safety Helper "
                              "before {deadline}.\n\nIf this wasn't you, you can ignore this email. To make sure this "
                              "address never gets these emails again, reply STOP.", code=code, **times)
        return [act("send_email", to=address, msg_id="Your confirmation code", text=body, log="verification code emailed"),
                act("chat_to", user_id=user_id, text=self._voa_text(
                    "voa_check_email", "Please check your email for a 6-number code (look in spam too). Paste it here, "
                    "and your verification will be emailed at {deadline} if you're still in the meeting.", **times))]

    def _voa_late(self, user_id: int) -> list[Action]:
        self.verify_late += 1
        v = self._verify_cfg()
        return [act("chat_to", user_id=user_id, log="late verification request answered", text=self._voa_text(
            "verify_late", "Verification requests are taken in the first {minutes} minutes of the meeting. "
            "Please ask at the start of the next meeting.", minutes=v.get("window_minutes", 10)))]

    def _voa_present(self, user_id: int, name: str) -> bool:
        """Still here: same seat, or back after a dropped connection under the same name
        or the same name with a number ("Pat S 1")."""
        if user_id in self.people:
            return True
        n = normalize(name)
        pat = re.compile(r"^" + re.escape(name.strip()) + r"\s*\d+$", re.I) if name.strip() else None
        return any(normalize(p.name) == n or (pat and pat.match(p.name.strip())) for p in self.people.values())

    def _voa_tick(self, now: datetime) -> list[Action]:
        v = self._verify_cfg()
        mins = (now - self.voa_start).total_seconds() / 60
        out: list[Action] = []
        if not self.voa_reminded and mins >= int(v.get("reminder_minute", 40)):
            self.voa_reminded = True
            for uid, r in self.voa.items():
                if not r.get("confirmed") and uid in self.people:
                    out.append(act("chat_to", user_id=uid, text=self._voa_text(
                        "voa_reminder", "Reminder: to get your verification, paste the 6-number code from your email here "
                        "before {deadline}.", **self._voa_times())))
        if self.voa and mins >= int(v.get("send_after_minutes", 50)):
            out += self._voa_finish("on schedule")
        if self.voa_lists and now.strftime("%Y-%m-%d") != self.voa_last_purge:
            self.voa_last_purge = now.strftime("%Y-%m-%d")
            self.voa_lists.purge()
        return out

    def _voa_finish(self, why: str) -> list[Action]:
        """Send verifications to everyone confirmed and still here; then forget every address."""
        out: list[Action] = []
        sent = not_here = unconfirmed = 0
        times = self._voa_times()
        for uid, r in self.voa.items():
            if not r.get("confirmed"):
                unconfirmed += 1
            elif self._voa_present(uid, r["name"]):
                sent += 1
                body = self._voa_text("voa_email", VOA_EMAIL_DEFAULT,
                                      screen_name=r["name"], **times)
                body = body.replace(" (Zoom meeting ID )", "")          # no meeting number set
                out.append(act("send_email", to=r["email"], msg_id=self._voa_text("voa_subject", "Meeting attendance verification"),
                               text=body, log="verification emailed"))
            else:
                not_here += 1
        self.voa = {}
        self.voa_start = None if why == "on schedule" else self.voa_start
        self._count("verification links", sent)
        out.append(act("team_post", text=f"Verification{self._at()}: {sent} sent, {not_here} not sent (left before the end), "
                                         f"{unconfirmed} never confirmed a code. Addresses forgotten.", log=f"verifications finished ({why})"))
        return out

    # ------------------------------------------------------------ once a minute
    def team_tick(self, wall: str) -> list[Action]:
        """wall is local 'YYYY-MM-DD HH:MM'. Verification windows, the hourly summary,
        and the reminder when the bot is host alone."""
        out: list[Action] = []
        if not self.active or len(wall) < 16:
            return out
        out += self._chat_tick()
        hhmm = wall[11:16]
        minute = int(hhmm[3:5])
        # verification: opens at each listed start time, closes window_minutes later
        v = self._verify_cfg()
        if v.get("enabled"):
            starts = v.get("starts", "hourly")
            win = int(v.get("window_minutes", 15))
            if starts == "hourly":
                inside, key = minute < win, wall[:13]
            else:
                inside, key = False, ""
                h, m = int(hhmm[:2]), minute
                for s in starts:
                    sh, sm = int(s[:2]), int(s[3:5])
                    delta = (h * 60 + m) - (sh * 60 + sm)
                    if 0 <= delta < win:
                        inside, key = True, wall[:11] + s
            if inside and not self.verify_open and key != self.verify_key:
                self.verify_key = key
                if v.get("mode", "link") == "email":
                    out += self._voa_finish("a new meeting started") if self.voa else []
                    start = key if len(key) == 16 else key + ":00"
                    self.voa_start = datetime.strptime(start, "%Y-%m-%d %H:%M")
                    self.voa_reminded = False
                out += self._verify_window(True, "meeting start")
            elif not inside and self.verify_open and self.verify_key:
                out += self._verify_window(False, "window ended")
            if v.get("mode", "link") == "email" and self.voa_start:
                out += self._voa_tick(datetime.strptime(wall[:16], "%Y-%m-%d %H:%M"))
        out += self.drops_tick(wall)
        # handoff summary, no names
        every = int(self.team().get("summary_minutes", 60))
        if every and self.team():
            slot = (int(hhmm[:2]) * 60 + minute) // every
            key = f"{wall[:10]}-{slot}"
            if key != self.last_summary_key and (int(hhmm[:2]) * 60 + minute) % every == 0:
                self.last_summary_key = key
                out.append(self.summary_post())
        # bot is host: in pass mode, hand host to the first human co-host who turns up;
        # with no human co-host at all, remind every 5 minutes
        humans = [p for p in self.people.values() if p.staff]
        if self.is_host and humans and self.team().get("host_mode", "pass") != "keep" \
                and self.clock() - self.last_host_pass >= 15:
            out += self._pass_host(humans)     # tries again every 15 seconds until Zoom moves host
        elif self.is_host and not humans and self.clock() - self.last_hostless_alert >= 300:
            out += self._hostless_alert()
        return out

    def summary_post(self) -> Action:
        c = self.counts
        parts = [f"{c.get('admitted', 0)} admitted", f"{c.get('removed', 0)} removed or held",
                 f"{c.get('deleted', 0)} chat messages deleted", f"{c.get('stage changes', 0)} chat slow-down changes"]
        if c.get("verification links"):
            parts.append(f"{c['verification links']} verification links")
        if c.get("chat drops"):
            parts.append(f"{c['chat drops']} chat drops")
        if c.get("co-host requests"):
            parts.append(f"{c['co-host requests']} co-host requests")
        self.counts = {}
        return act("team_post", text=f"Handoff summary{self._at()}, since the last one: " + ", ".join(parts) +
                   f". Chat is {self.STAGE_NAMES.get(self.stage, '')}. " + self.lane_board(), log="handoff summary posted")

    def count_action(self, a: Action):
        """Called by the Zoom side after each action goes through, for the summary."""
        if a.kind == "admit":
            self._count("admitted")
        elif a.kind == "delete_chat":
            self._count("deleted")
        elif a.log and a.log.startswith("slow-down: now"):
            self._count("stage changes")
