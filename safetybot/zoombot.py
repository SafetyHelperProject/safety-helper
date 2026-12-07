"""The Zoom side: joins the meeting, turns Zoom events into Engine calls,
and carries out the Engine's actions.

Built on the zoom-meeting-sdk Python package (Zoom Meeting SDK for Linux).
Untested against a live meeting as of 2026-11-06: test in a practice
meeting first, and watch the log for "FAILED" lines.

Run:  python3 -m safetybot.zoombot   (from the project folder, with .env and config.toml)
"""
from __future__ import annotations

import os
from collections import deque
import signal
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import gi
import jwt
import zoom_meeting_sdk as zoom

gi.require_version("GLib", "2.0")
from gi.repository import GLib  # noqa: E402

from .config import load_config, load_env  # noqa: E402
from .engine import Engine  # noqa: E402
from .zak import get_zak
from .obf import get_obf, slots  # noqa: E402
from .messengers import Messengers  # noqa: E402
from .report import summarize  # noqa: E402
from .mailer import Mailer  # noqa: E402
from .voalists import VoaLists  # noqa: E402
from .namelists import NameLists, file_key_status  # noqa: E402
from .chatdrops import DropStore  # noqa: E402

LOG_PATH = os.environ.get("ACTION_LOG", os.path.join("logs", "actions.log"))   # same default as the other tools
os.makedirs(os.path.dirname(LOG_PATH) or ".", exist_ok=True)


def log_line(text: str):
    """The action log: times and actions only, never names or chat."""
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {text}"
    print(line, flush=True)
    # iCloud sometimes locks the file briefly (Errno 35). Retry once, then
    # skip the file write rather than crash the bot mid-meeting.
    for attempt in range(2):
        try:
            with open(LOG_PATH, "a") as f:
                f.write(line + "\n")
            return
        except OSError as e:
            if attempt == 0:
                time.sleep(0.5)
            else:
                print(f"(log file write skipped: {e})", flush=True)


def sdk_jwt(client_id: str, client_secret: str) -> str:
    iat = datetime.utcnow() - timedelta(seconds=30)
    exp = iat + timedelta(hours=24)
    return jwt.encode({"appKey": client_id, "iat": iat, "exp": exp, "tokenExp": int(exp.timestamp())},
                      client_secret, algorithm="HS256")


def ok(result) -> bool:
    return result == zoom.SDKERR_SUCCESS


class Bot:
    def __init__(self, cfg: dict, env: dict):
        self.cfg, self.env = cfg, env
        self.engine = Engine(cfg)
        # Eastern time, labeled EST or EDT automatically (the [meeting] timezone setting)
        self.engine.time_label = lambda: datetime.now(self.tz).strftime("%I:%M %p %Z").lstrip("0")
        self.loop = None
        self.my_id = 0
        self.known_waiting: set[int] = set()
        self.ms = self.auth = self.settings = None
        self.parts = self.chat = self.audio = self.video = self.wr = None
        self.keep = []   # callback objects must stay alive
        self.avatars = {}       # user id -> last profile picture path seen
        self.avatar_tick = 0
        self.outbox: deque = deque()   # chat waiting to go out: Zoom refuses messages sent too fast
        self.tz = ZoneInfo(cfg.get("meeting", {}).get("timezone", "America/New_York"))
        self.msgr = Messengers(cfg, env, log_line)   # Telegram / WhatsApp, if turned on
        self.slot_list = slots(env) or [1]           # Anchor approvals to try, in order
        self.slot_i = 0
        self.joined_slot = 0                          # the Anchor slot the bot is in the meeting through
        # Where the bot is: "starting", "joining", "in", "leaving", "waiting" (between tries)
        self.state = "starting"
        self.retry_source = 0                         # GLib timer for the next try
        self.last_fail = ""
        self.handoff = None                           # {"slot", "name", "since"} while handing off
        self.was_host_before_handoff = False
        self.ticks = 0                                # seconds in the meeting loop, for the chat check
        # Email verification: fingerprints of remembered and blocked addresses, and the mailer
        self.mailer = None
        key = env.get("VOA_HASH_KEY", "")
        if not key:                                   # the secret key for every fingerprint the bot keeps
            import secrets
            from .obf import save_env_value
            key = secrets.token_hex(32)
            env["VOA_HASH_KEY"] = key
            save_env_value("VOA_HASH_KEY", key)
        # The remove list, as fingerprints (added by /remove_list_add and friends)
        names_path = os.path.join(os.path.dirname(LOG_PATH) or ".", "name-lists.json")
        if file_key_status(names_path, key)[0] == "wrong key":
            log_line("FAILED: the remove list was made with a different VOA_HASH_KEY. They won't match anyone. "
                     "Put the old key back in .env, or add the names again.")
        self.engine.name_lists = NameLists(key, names_path)
        # Chat drops added from the team chat (/add_chat), kept across restarts
        self.engine.drop_store = DropStore(os.path.join(os.path.dirname(LOG_PATH) or ".", "chat-drops.json"))
        self.engine.local_now = lambda: datetime.now(self.tz).replace(tzinfo=None)
        if cfg.get("verification", {}).get("enabled") and cfg["verification"].get("mode") == "email":
            lists = VoaLists(key, os.path.join(os.path.dirname(LOG_PATH) or ".", "voa-lists.json"))
            self.engine.voa_lists = lists
            self.mailer = Mailer(cfg, env, log_line, on_stop=lists.block)
            if not self.mailer.ready:
                log_line("FAILED: email verification is on, but [email] username or VOA_EMAIL_PASSWORD is missing")

    # ------------------------------------------------------------ start up
    def start(self):
        p = zoom.InitParam()
        p.strWebDomain = "https://zoom.us"
        p.strSupportUrl = "https://zoom.us"
        p.emLanguageID = zoom.SDK_LANGUAGE_ID.LANGUAGE_English
        # Zoom's own debug log (~/.zoomsdk/logs) can hold participants' names. Off unless
        # someone is chasing a problem: [meeting] zoom_debug_log = true.
        p.enableLogByDefault = bool(self.cfg.get("meeting", {}).get("zoom_debug_log", False))
        if not ok(zoom.InitSDK(p)):
            raise SystemExit("InitSDK failed")
        self.ms = zoom.CreateMeetingService()
        self.settings = zoom.CreateSettingService()
        ev = zoom.MeetingServiceEventCallbacks(onMeetingStatusChangedCallback=self.on_status)
        self.keep.append(ev)
        self.ms.SetEvent(ev)
        self.auth = zoom.CreateAuthService()
        aev = zoom.AuthServiceEventCallbacks(onAuthenticationReturnCallback=self.on_auth)
        self.keep.append(aev)
        self.auth.SetEvent(aev)
        ctx = zoom.AuthContext()
        ctx.jwt_token = sdk_jwt(self.env["ZOOM_SDK_CLIENT_ID"], self.env["ZOOM_SDK_CLIENT_SECRET"])
        self.auth.SDKAuth(ctx)

    def on_auth(self, result):
        if result != zoom.AUTHRET_SUCCESS:
            log_line(f"FAILED sign-in to Zoom SDK, result {result}")
            self.msgr.post_team("Safety Helper couldn't sign in to Zoom's toolkit. Check the app keys; run the self-check.")
            return self.quit()
        self.try_join(first_slot=0)

    # ------------------------------------------------------------ joining, retrying, handing off
    # The program stays running all day. When the bot isn't in the meeting it keeps
    # trying to get in, through each Anchor's approval in turn, and the team chat keeps
    # working, so /status, /join and /handoff always answer.
    def slot_name(self, slot: int) -> str:
        for name, n in self.cfg.get("anchor_slots", {}).items():
            if int(n) == slot:
                return name
        return f"Anchor slot {slot}"

    def presence(self) -> str:
        if self.state == "in":
            return f"In the meeting through {self.slot_name(self.joined_slot)}."
        if self.handoff:
            return f"Handing off to {self.handoff['name']}: rejoining now."
        if self.state == "joining":
            return "Joining the meeting now."
        last = f" Last try: {self.last_fail}." if self.last_fail else ""
        return f"Not in the meeting.{last} Trying again every {self.retry_seconds()} seconds; send /join to try now."

    def retry_seconds(self) -> int:
        return int(self.cfg.get("meeting", {}).get("retry_seconds", 60))

    def try_join(self, first_slot: int | None = None, slot: int | None = None):
        """Join with one Anchor's approval. slot=None: go through the saved slots in order."""
        if self.retry_source:
            GLib.source_remove(self.retry_source)
            self.retry_source = 0
        if slot is not None:
            self.slot_i = self.slot_list.index(slot) if slot in self.slot_list else 0
        elif first_slot is not None:
            self.slot_i = first_slot
        self.state = "joining"
        self.join()
        return False

    def schedule_retry(self):
        self.state = "waiting"
        self.retry_source = GLib.timeout_add_seconds(self.retry_seconds(), lambda: self.try_join(first_slot=0))

    def join(self):
        m = self.cfg["meeting"]
        jp = zoom.JoinParam()
        jp.userType = zoom.SDKUserType.SDK_UT_WITHOUT_LOGIN
        p = jp.param
        p.meetingNumber = int(str(m["number"]).replace(" ", ""))
        p.userName = m.get("bot_name", "Safety Helper (bot)")
        p.psw = str(m.get("passcode", ""))
        p.isVideoOff = True
        p.isAudioOff = True
        # Zoom requires an OBF ("on behalf of") token for bots. It's fetched fresh
        # for each join, and the person who approved the app must be in the meeting.
        slot = self.slot_list[self.slot_i]
        try:
            obf = get_obf(self.env, m["number"], slot)
        except Exception as e:
            obf = ""
            log_line(f"FAILED to get the OBF token for slot {slot}: {type(e).__name__}")
        if obf:
            p.onBehalfToken = obf
        else:
            zak = get_zak(self.env)      # older setup; Zoom no longer allows it for bots
            if zak:
                p.userZAK = zak
        jp.param = p
        self.joined_slot = slot
        result = self.ms.Join(jp)
        if ok(result):
            log_line(f"joining meeting (Anchor slot {slot})")
        else:
            log_line(f"FAILED to join, result {result}")
            GLib.idle_add(lambda: (self.join_failed(f"Zoom result {result}"), False)[1])

    def join_failed(self, why: str):
        """A join didn't work: try the next Anchor's approval, then wait and start over."""
        if self.handoff:
            self.msgr.post_team(f"Handoff to {self.handoff['name']}: I couldn't get back in ({why}). "
                                "Trying the other Anchors now. Hosts, please cover.")
            self.handoff = None
            self.slot_i = -1
        if self.slot_i + 1 < len(self.slot_list):
            self.slot_i += 1
            log_line("join failed; trying the next Anchor slot")
            GLib.timeout_add(3000, lambda: (self.join(), False)[1])
            return
        if self.last_fail != why:
            log_line(f"not in the meeting ({why}); trying again every {self.retry_seconds()} seconds")
        self.last_fail = why
        self.schedule_retry()

    def on_status(self, status, result):
        if status == zoom.MEETING_STATUS_INMEETING:
            self.in_meeting()
        elif status in (zoom.MEETING_STATUS_ENDED, zoom.MEETING_STATUS_FAILED):
            was_in = self.state in ("in", "leaving")
            self.reset_meeting_controls()
            if self.handoff and self.state == "leaving":
                # Left on purpose: rejoin through the new Anchor.
                log_line(f"left for handoff; rejoining through Anchor slot {self.handoff['slot']}")
                GLib.timeout_add(3000, lambda: self.try_join(slot=self.handoff["slot"]) if self.handoff else False)
                self.state = "joining"
                return
            if was_in:
                log_line(f"out of the meeting (status {status}, result {result})")
                self.do(self.engine.meeting_over())
                self.msgr.post_team(f"Safety Helper is out of the meeting (it ended, or I was removed or lost my Anchor). "
                                    f"Hosts are on their own. I'll keep trying to get back in every {self.retry_seconds()} seconds.")
                self.last_fail = "the meeting ended or I was taken out"
                self.slot_i = -1
                self.join_failed(self.last_fail)
            else:
                self.join_failed("the meeting isn't running, or no Anchor is in it" if result else f"status {status}")

    def reset_meeting_controls(self):
        self.parts = self.chat = self.audio = self.video = self.wr = None
        self.known_waiting = set()
        self.outbox.clear()

    def in_meeting(self):
        self.state = "in"
        self.last_fail = ""
        log_line("in meeting; waiting to be made co-host")
        self.parts = self.ms.GetMeetingParticipantsController()
        pev = zoom.MeetingParticipantsCtrlEventCallbacks(
            onUserJoinCallback=self.on_users_join,
            onUserLeftCallback=self.on_users_left,
            onHostChangeNotificationCallback=lambda uid: self.refresh_roles(),
            onCoHostChangeNotificationCallback=lambda uid, is_co: self.refresh_roles(),
            onLowOrRaiseHandStatusChangedCallback=self.on_hand,
            onUserNamesChangedCallback=self.on_names_changed,
            onAllowParticipantsRenameNotificationCallback=lambda allowed: self.do(self.engine.on_rename_setting(bool(allowed))),
            onInMeetingUserAvatarPathUpdatedCallback=self.on_avatar_event,
        )
        self.keep.append(pev)
        self.parts.SetEvent(pev)
        self.chat = self.ms.GetMeetingChatController()
        cev = zoom.MeetingChatEventCallbacks(onChatMsgNotificationCallback=self.on_chat,
                                             onChatStatusChangedNotificationCallback=lambda *_: self.check_chat_setting())
        self.keep.append(cev)
        self.chat.SetEvent(cev)
        self.audio = self.ms.GetMeetingAudioController()
        self.video = self.ms.GetMeetingVideoController()
        self.wr = self.ms.GetMeetingWaitingRoomController()
        me = self.parts.GetMySelfUser()
        self.my_id = me.GetUserID() if me else 0
        for uid in self.parts.GetParticipantsList():
            self.add_user(uid)
        anchor = self.slot_name(self.joined_slot)
        want_host = self.was_host_before_handoff or self.cfg.get("team", {}).get("host_mode") == "keep"
        if self.handoff:
            self.msgr.post_team(f"Back in the meeting through {anchor}. "
                                + (f"{anchor}, please make me host (Make Host on my tile)." if want_host
                                   else "Hosts, please make me co-host."))
        else:
            self.msgr.post_team(f"Safety Helper is in the meeting through {anchor} and waiting to be made "
                                + ("host." if want_host else "co-host."))
        self.refresh_roles()
        self.claim_host_if_free()

    def host_present(self) -> bool:
        for uid in self.parts.GetParticipantsList() if self.parts else []:
            info = self.user(uid)
            if uid != self.my_id and info and info.GetUserRole() == zoom.UserRole.USERROLE_HOST:
                return True
        return False

    def claim_host_if_free(self):
        """Claim host with the host key, but only when nobody is host: Zoom doesn't
        allow claiming host while there is one. Then a person makes the bot host instead."""
        key = self.env.get("ZOOM_HOST_KEY", "")
        if not (key and self.cfg.get("meeting", {}).get("claim_host", False)) or self.engine.is_host:
            return
        if self.host_present():
            log_line("a host is present, so not claiming host with the key")
            return
        r = self.parts.ReclaimHostByHostKey(key)
        log_line("claimed host with the host key" if ok(r) else f"FAILED to claim host with the host key (Zoom result {r})")

    def start_handoff(self, slot: int, name: str, reply_to: str):
        """Leave and rejoin through another Anchor. Host goes to the new Anchor first (the
        engine already did that); the bot keeps its memory of the meeting across the switch."""
        if slot not in self.slot_list:
            self.msgr.reply(reply_to, f"{name} has no saved approval (slot {slot}), so I can't join through them. "
                                      "They approve the app once first.")
            return
        if self.state != "in":
            self.msgr.reply(reply_to, "I'm not in the meeting, so there's nothing to hand off. Send /join to try now.")
            return
        if slot == self.joined_slot:
            self.msgr.reply(reply_to, f"I'm already in the meeting through {name}.")
            return
        self.handoff = {"slot": slot, "name": name, "since": time.monotonic()}
        self.was_host_before_handoff = self.engine.is_host
        self.do(self.engine.begin_handoff(name))
        self.state = "leaving"
        log_line(f"handoff to Anchor slot {slot}: leaving")
        # a moment for the "make host" and the notices to go out first
        GLib.timeout_add_seconds(4, lambda: (self.leave_now(), False)[1])

    def leave_now(self):
        self.flush_all_chat()
        try:
            self.ms.Leave(zoom.LEAVE_MEETING)
        except Exception as e:
            log_line(f"FAILED to leave for handoff: {type(e).__name__}")

    def flush_all_chat(self):
        for _ in range(len(self.outbox)):
            self.flush_chat()

    def check_handoff(self):
        """Called each second: finish the handoff, or warn if it stalls."""
        h = self.handoff
        if not h:
            return
        if self.state == "in" and self.engine.active:
            self.msgr.post_team(f"Handoff to {h['name']} done. I'm running again. The previous Anchor can leave now.")
            log_line("handoff done")
            self.handoff = None
            self.was_host_before_handoff = False
        elif time.monotonic() - h["since"] > 300 and not h.get("warned"):
            h["warned"] = True
            self.msgr.post_team(f"Handoff to {h['name']} has taken over 5 minutes and I'm not running. "
                                f"{self.presence()} Hosts, please cover. Previous Anchor, please stay if you can.")

    # ------------------------------------------------------------ events in
    def user(self, uid):
        return self.parts.GetUserByUserID(uid) if self.parts else None

    def is_staff(self, info) -> bool:
        return info is not None and info.GetUserRole() in (zoom.UserRole.USERROLE_HOST, zoom.UserRole.USERROLE_COHOST)

    def add_user(self, uid):
        info = self.user(uid)
        if not info or uid == self.my_id:
            return
        self.do(self.engine.on_join(uid, info.GetUserName() or "", staff=self.is_staff(info), phone=bool(info.IsPurePhoneUser())))

    def on_users_join(self, ids, _names):
        for uid in ids:
            self.add_user(uid)

    def on_users_left(self, ids, _names):
        for uid in ids:
            self.do(self.engine.on_leave(uid))

    def on_names_changed(self, ids):
        for uid in ids:
            info = self.user(uid)
            if info and uid in self.engine.people:
                self.do(self.engine.on_rename(uid, info.GetUserName() or ""))

    def refresh_roles(self):
        for uid, person in self.engine.people.items():
            person.staff = self.is_staff(self.user(uid))
        me = self.user(self.my_id)
        self.do(self.engine.set_active(self.is_staff(me)))
        self.do(self.engine.set_host(me is not None and me.GetUserRole() == zoom.UserRole.USERROLE_HOST))

    def on_hand(self, lowered, uid):
        log_line(f"hand {'lowered' if lowered else 'raised'} (event from Zoom)")
        self.do(self.engine.on_hand(uid, raised=not lowered))


    def on_chat(self, info, _content):
        try:
            text = info.GetContent() or ""
            sender = info.GetSenderUserId()
            to_me = (not info.IsChatToAll()) and info.GetReceiverUserId() == self.my_id
            self.do(self.engine.on_chat(info.GetMessageID(), sender, text, bool(info.IsChatToAll()), to_me))
        except Exception as e:  # never let one bad message stop the bot
            log_line(f"FAILED reading a chat message: {type(e).__name__}")

    def poll_waiting_room(self):
        """The Python package can't hear waiting-room events, so look once a second."""
        if not self.wr:
            return
        now = set(self.wr.GetWaitingRoomLst() or [])
        for uid in now - self.known_waiting:
            info = self.wr.GetWaitingRoomUserInfoByID(uid)
            self.do(self.engine.on_waiting_room(uid, info.GetUserName() if info else ""))
        for uid in self.known_waiting - now:
            self.engine.left_waiting_room(uid)
        self.known_waiting = now

    def on_avatar_event(self, uid):
        log_line("picture event from Zoom")
        self.avatars[uid] = self.avatar_path(uid)
        self.do(self.engine.on_picture_change(uid))

    def avatar_path(self, uid):
        info = self.user(uid)
        return (info.GetAvatarPath() or "") if info else None

    def poll_avatars(self):
        """Zoom doesn't always send the picture-change event to a headless
        client, so also compare each person's picture path every 2 seconds."""
        self.avatar_tick += 1
        if self.avatar_tick % 2:
            return
        for uid in list(self.engine.people):
            path = self.avatar_path(uid)
            if path is None:
                continue
            prev = self.avatars.get(uid)
            self.avatars[uid] = path
            if prev is not None and path != prev:
                log_line("picture path changed (polled)")
                self.do(self.engine.on_picture_change(uid))
        for uid in list(self.avatars):
            if uid not in self.engine.people:
                self.avatars.pop(uid, None)
        if self.avatar_tick % 120 == 0:
            seen = sum(1 for v in self.avatars.values() if v)
            log_line(f"pictures visible to the software: {seen} of {len(self.avatars)}")

    def tick(self):
        try:
            if self.parts:
                self.poll_waiting_room()
                self.ticks += 1
                if self.ticks % 30 == 0:      # Zoom also says when it changes; this is the backup
                    self.check_chat_setting()
                # poll_avatars() is off: the wrapper's GetAvatarPath returns
                # garbage memory (tested 2026-12-02), which looked like changes.
            self.engine.presence = self.presence()
            self.check_handoff()
            self.do(self.engine.tick(datetime.now(self.tz).strftime("%Y-%m-%d %H:%M")))
            for m in self.msgr.incoming():
                self.do(self.engine.on_team_message(m.channel, m.account, m.reply_to, m.text, m.display,
                                                     getattr(m, "admin", False)))
            self.flush_chat()
        except Exception as e:
            log_line(f"FAILED in tick: {type(e).__name__}: {e}")
        return True   # keep the GLib timer running

    def check_chat_setting(self):
        """Can participants chat? Zoom's toolkit gives only yes or no, not the finer level."""
        try:
            if self.parts and self.engine.active:
                self.do(self.engine.on_chat_setting(bool(self.parts.IsParticipantAllowedToChat())))
        except Exception as e:
            log_line(f"FAILED reading the chat setting: {type(e).__name__}")

    # ------------------------------------------------------------ actions out
    def send(self, text: str, to: int = 0):
        """Queue a chat message. One goes out each second (see flush_chat)."""
        self.outbox.append((text, to))
        return None

    def flush_chat(self):
        """Send the next queued message. If Zoom says too fast, try it again next second."""
        if not self.outbox or not self.chat:
            return
        text, to = self.outbox[0]
        if to and self.engine.people.get(to) is None:
            self.outbox.popleft()          # they left; drop it
            return
        r = self._send_now(text, to)
        if r == zoom.SDKERR_TOO_FREQUENT_CALL:
            return
        self.outbox.popleft()
        if not ok(r):
            log_line(f"FAILED chat message (Zoom result {r})")

    def _send_now(self, text: str, to: int = 0):
        b = self.chat.GetChatMessageBuilder()
        b.SetContent(text)
        b.SetReceiver(to)
        b.SetMessageType(zoom.SDKChatMessageType.To_Individual if to else zoom.SDKChatMessageType.To_All)
        r = self.chat.SendChatMsgTo(b.Build())
        b.Clear()
        return r

    def staff_ids(self):
        return [uid for uid, p in self.engine.people.items() if p.staff]

    def do(self, actions):
        for a in actions or []:
            try:
                r = self._do(a)
                if r is not None and not ok(r):
                    log_line(f"FAILED {a.kind} (Zoom result {r})")
                else:
                    if a.log:
                        log_line(a.log)
                    self.engine.count_action(a)
                    if a.kind in ("remove", "to_waiting_room"):
                        p = self.engine.people.get(a.user_id)
                        name = p.name if p else self.engine.waiting.get(a.user_id, "")
                        self.do(self.engine.note_removed(a.user_id, name, "removed" if a.kind == "remove" else "sent to the waiting room",
                                                         remember=a.kind == "remove"))
                    # Zoom doesn't always tell the remover that the person left,
                    # so forget them here. Otherwise a rejoin looks like a
                    # duplicate name and gets renamed "Name 1".
                    if a.kind == "remove":
                        self.engine.on_leave(a.user_id, quiet=True)
            except Exception as e:
                log_line(f"FAILED {a.kind}: {type(e).__name__}: {e}")

    def _do(self, a):
        k = a.kind
        if k == "log_only":
            return None
        if k == "chat_all":
            return self.send(a.text)
        if k == "chat_to":
            return self.send(a.text, a.user_id)
        if k == "notify_staff":
            for uid in self.staff_ids():
                self.send(a.text, uid)
            return None
        if k == "team_post":
            self.msgr.post_team(a.text)
            return None
        if k == "team_reply":
            self.msgr.reply(a.to, a.text)
            return None
        if k == "team_report":
            self.msgr.reply(a.to, summarize(LOG_PATH, a.text.strip()))
            return None
        if k == "send_email":
            if self.mailer and self.mailer.ready:
                self.mailer.send(a.to, a.msg_id, a.text)
            else:
                log_line("FAILED to send an email: the mailbox isn't set up")
            return None
        if k == "handoff":
            self.start_handoff(a.user_id, a.text, a.to)
            return None
        if k == "join_now":
            if self.state in ("waiting", "starting"):
                self.msgr.reply(a.to, "Trying to join now.")
                self.try_join(first_slot=0)
            else:
                self.msgr.reply(a.to, self.presence())
            return None
        if k == "anchor_status":
            here = [p.name for uid, p in self.engine.people.items() if uid in self.engine.anchor_present]
            self.msgr.reply(a.to, f"{self.presence()} Anchors in the meeting now: {', '.join(here) or 'none'}. "
                                  f"Saved approvals: {', '.join(self.slot_name(n) for n in self.slot_list)}.")
            return None
        if k == "make_cohost":
            return self.parts.AssignCoHost(a.user_id)
        if k == "make_host":
            return self.parts.MakeHost(a.user_id)
        if k == "delete_chat":
            return self.chat.DeleteChatMessage(a.msg_id)
        if k == "remove":
            if a.user_id in self.engine.waiting or a.user_id in self.known_waiting:
                return self.wr.ExpelUser(a.user_id)
            return self.parts.ExpelUser(a.user_id)
        if k == "admit":
            return self.wr.AdmitToMeeting(a.user_id)
        if k == "to_waiting_room":
            return self.wr.PutInWaitingRoom(a.user_id)
        if k == "rename":
            return self.parts.ChangeUserName(a.user_id, a.text, False)
        if k == "rename_waiting":
            # The wrapper's CanRenameUser takes a bool by value (C++ uses an
            # out-parameter), so it can't report anything. Just try the rename.
            return self.wr.RenameUser(a.user_id, a.text)
        if k == "stop_video":
            return self.video.StopAttendeeVideo(a.user_id)
        if k == "mute_all":
            return self.audio.MuteAudio(0, False)
        if k == "mute_on_entry":
            return self.audio.EnableMuteOnEntry(a.flag)
        if k == "lower_hand":
            return self.parts.LowerHand(a.user_id)
        if k == "lower_hands":
            try:
                return self.parts.LowerAllHands(False)
            except TypeError:
                return self.parts.LowerAllHands()
        if k == "allow_chat":
            return self.parts.AllowParticipantsToChat(a.flag)
        if k == "hide_pictures":
            return self.parts.HideParticipantProfilePictures(a.flag)
        if k == "allow_rename":
            return self.parts.AllowParticipantsToRename(a.flag)
        if k == "allow_unmute_self":
            return self.parts.AllowParticipantsToUnmuteSelf(a.flag)
        if k == "camera_check":
            info = self.user(a.user_id)
            if info:
                self.do(self.engine.camera_result(a.user_id, bool(info.IsVideoOn())))
            return None
        log_line(f"FAILED unknown action {k}")
        return None

    # ------------------------------------------------------------ run
    def quit(self, why: str = ""):
        if why:
            self.msgr.last_words(f"Safety Helper stopped: {why}. Hosts are on their own until it's started again.")
        try:
            if self.ms and self.ms.GetMeetingStatus() != zoom.MEETING_STATUS_IDLE:
                self.ms.Leave(zoom.LEAVE_MEETING)
        except Exception:
            pass
        if self.loop:
            self.loop.quit()
        return False

    def run(self):
        self.loop = GLib.MainLoop()
        GLib.timeout_add(1000, self.tick)
        signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(self.quit, "it was turned off on its computer"))
        signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(self.quit, "it was turned off on its computer"))
        self.msgr.start()
        if self.mailer:
            self.mailer.start()
        self.start()
        self.loop.run()
        try:
            zoom.CleanUPSDK()
        except Exception:
            pass


def main():
    here = os.getcwd()
    env = load_env(os.path.join(here, ".env"))
    cfg = load_config(os.path.join(here, "config.toml"))
    for key in ("ZOOM_SDK_CLIENT_ID", "ZOOM_SDK_CLIENT_SECRET"):
        if not env.get(key):
            sys.exit(f"Missing {key} in .env")
    bot = Bot(cfg, env)
    try:
        bot.run()
    except Exception as e:
        # Speak up: the team must never think the bot is working when it isn't.
        log_line(f"FAILED: stopped by an error: {type(e).__name__}: {e}")
        bot.msgr.last_words("Safety Helper stopped because of an error. Hosts are on their own until it's restarted.")
        raise
    # The bot stays running and keeps trying to get into the meeting by itself. It only
    # gets here when it was turned off, or stopped by an error; on a server the service
    # then starts it again after 30 seconds.


if __name__ == "__main__":
    main()
