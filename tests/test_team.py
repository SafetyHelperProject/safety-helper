"""Tests for the team features. Run from the project folder: python3 -m unittest discover tests"""
import hashlib
import hmac
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from safetybot.engine import Engine  # noqa: E402
from safetybot.messengers import parse_telegram_update, parse_whatsapp_webhook, whatsapp_signature_ok  # noqa: E402
from safetybot.report import summarize  # noqa: E402
from safetybot.voalists import VoaLists  # noqa: E402
from safetybot.namelists import NameLists  # noqa: E402
from safetybot.chatdrops import DropStore, parse_add  # noqa: E402
from datetime import datetime  # noqa: E402


def cfg(**over):
    c = {
        "meeting": {"anchors": ["Anna Anchor"]},
        "rules": {
            "repeat_chat": {"enabled": True, "count": 3, "seconds": 30, "action": "remove"},
            "hand_spam": {"enabled": True, "count": 3, "seconds": 10, "action": "remove"},
            "auto_admit": {"enabled": True, "wait_before_seconds": 10, "seconds_between_admits": 10},
            "banned_words": {"enabled": True, "strikes": 3},
            "name_lists": {"enabled": True},
        },
        "lists": {"tier2_words": ["ass"]},
        "team": {"lanes": ["waiting room", "chat", "video"], "summary_minutes": 60},
        "telegram": {"servants": {"111": "Sam Servant", "222": "Pat Peer"}},
        "whatsapp": {"servants": {"+1 555 000 1111": "Wanda W"}},
        "messages": {},
    }
    for k, v in over.items():
        c[k] = v
    return c


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def kinds(actions):
    return [a.kind for a in actions]


def texts(actions, kind):
    return [a.text for a in actions if a.kind == kind]


class TeamTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.e = Engine(cfg(), clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)
        self.e.on_join(2, "Member Max")

    def tg(self, account, text, chat="-100"):
        return self.e.on_team_message("telegram", account, f"telegram:{chat}", text)

    # ---- speaking up
    def test_losing_cohost_tells_everyone_and_the_team(self):
        out = self.e.set_active(False)
        self.assertIn("chat_all", kinds(out))
        self.assertIn("team_post", kinds(out))
        self.assertIn("stopped", texts(out, "chat_all")[0])

    # ---- host safety net
    def test_bot_made_host_passes_it_to_a_human_cohost(self):
        out = self.e.set_host(True)
        self.assertEqual([(a.kind, a.user_id) for a in out if a.kind == "make_host"], [("make_host", 1)])

    def test_bot_host_with_no_human_cohost_alerts(self):
        e = Engine(cfg(), clock=self.clock)
        e.set_active(True)
        e.on_join(2, "Member Max")
        out = e.set_host(True)
        self.assertNotIn("make_host", kinds(out))
        self.assertTrue(any("no human co-host" in t for t in texts(out, "team_post")))

    def test_host_passed_when_a_human_cohost_arrives_later(self):
        e = Engine(cfg(), clock=self.clock)
        e.set_active(True)
        e.set_host(True)                     # nobody to pass to yet
        e.on_join(4, "Late Larry", staff=True)
        out = e.tick("2026-12-06 15:07")
        self.assertIn(("make_host", 4), [(a.kind, a.user_id) for a in out])

    def test_keep_mode_keeps_host(self):
        e = Engine(cfg(team={"host_mode": "keep"}), clock=self.clock)
        e.on_join(1, "Host Hannah", staff=True)
        e.set_active(True)
        self.assertNotIn("make_host", kinds(e.set_host(True)))

    # ---- co-host on request
    def test_cohost_for_a_listed_servant_in_the_meeting(self):
        self.e.on_join(5, "Sam Servant")
        self.e.set_host(True)            # passes host to Hannah in pass mode...
        self.e.is_host = True            # ...but say the group lets the bot keep it
        out = self.tg("111", "/cohost@Safety_Helper_bot")
        self.assertIn(("make_cohost", 5), [(a.kind, a.user_id) for a in out])
        self.assertTrue(any("Done" in t for t in texts(out, "team_reply")))

    def test_cohost_refused_when_a_look_alike_name_is_here(self):
        self.e.is_host = True
        self.e.on_join(5, "Sam Servant")
        self.e.on_join(6, "Sam Servant 1")
        out = self.tg("111", "/cohost")
        self.assertNotIn("make_cohost", kinds(out))
        self.assertIn("notify_staff", kinds(out))
        self.assertTrue(any("name like" in t for t in texts(out, "team_reply")))

    def test_cohost_refused_for_someone_not_on_the_list(self):
        out = self.tg("999", "/cohost")
        self.assertNotIn("make_cohost", kinds(out))
        self.assertTrue(any("servant list" in t for t in texts(out, "team_reply")))

    def test_cohost_needs_the_bot_to_be_host(self):
        self.e.on_join(5, "Sam Servant")
        out = self.tg("111", "/cohost")
        self.assertNotIn("make_cohost", kinds(out))
        self.assertTrue(any("not host" in t for t in texts(out, "team_reply")))

    def test_cohost_servant_not_in_meeting(self):
        self.e.is_host = True
        out = self.tg("111", "/cohost")
        self.assertTrue(any("don't see" in t for t in texts(out, "team_reply")))

    def test_whatsapp_commands_work_without_a_slash(self):
        self.e.is_host = True
        self.e.on_join(7, "Wanda W")
        out = self.e.on_team_message("whatsapp", "15550001111", "whatsapp:15550001111", "cohost")
        self.assertIn(("make_cohost", 7), [(a.kind, a.user_id) for a in out])

    def test_plain_telegram_chatter_is_ignored(self):
        self.assertEqual(self.tg("111", "hey all, anyone on the 3:30?"), [])

    # ---- two co-hosts agree on a guest
    def test_two_cohosts_make_a_guest_cohost(self):
        self.e.is_host = True
        self.e.on_join(3, "Pat Peer", staff=True)
        self.e.on_join(8, "Bill S")
        first = self.e.on_chat("p1", 1, "override cohost Bill S", to_everyone=False, to_me=True)
        self.assertNotIn("make_cohost", kinds(first))
        second = self.e.on_chat("p2", 3, "override cohost Bill S", to_everyone=False, to_me=True)
        self.assertIn(("make_cohost", 8), [(a.kind, a.user_id) for a in second])

    def test_same_cohost_twice_is_not_two(self):
        self.e.is_host = True
        self.e.on_join(8, "Bill S")
        self.e.on_chat("p1", 1, "override cohost Bill S", to_everyone=False, to_me=True)
        out = self.e.on_chat("p2", 1, "override cohost Bill S", to_everyone=False, to_me=True)
        self.assertNotIn("make_cohost", kinds(out))

    def test_override_expires_after_two_minutes(self):
        self.e.is_host = True
        self.e.on_join(3, "Pat Peer", staff=True)
        self.e.on_join(8, "Bill S")
        self.e.on_chat("p1", 1, "override cohost Bill S", to_everyone=False, to_me=True)
        self.clock.t += 121
        out = self.e.on_chat("p2", 3, "override cohost Bill S", to_everyone=False, to_me=True)
        self.assertNotIn("make_cohost", kinds(out))

    # ---- Anchors
    def test_anchor_is_never_policed(self):
        self.e.on_join(9, "Anna Anchor")
        for mid in "abc":
            self.assertEqual(self.e.on_chat(mid, 9, "same thing", to_everyone=True, to_me=False), [])
        self.assertEqual(self.e.on_chat("d", 9, "ass", to_everyone=True, to_me=False), [])
        for _ in range(4):
            self.e.on_hand(9, True)
            self.e.on_hand(9, False)
        self.assertNotIn(9, self.e.hands)

    def test_anchor_leaving_alerts_the_team(self):
        self.e.on_join(9, "Anna Anchor")
        out = self.e.on_leave(9)
        self.assertTrue(any("Anchor" in t for t in texts(out, "team_post")))

    # ---- lanes
    def test_lane_board(self):
        self.tg("111", "/take wr")
        self.tg("222", "/in chat")
        board = texts(self.tg("111", "/lanes"), "team_reply")[0]
        self.assertIn("waiting room: Sam Servant", board)
        self.assertIn("chat: Pat Peer", board)
        self.assertIn("video: OPEN", board)
        out = self.tg("111", "/pass")
        self.assertTrue(any("passing waiting room" in t for t in texts(out, "team_post")))

    def test_servant_dropping_out_uncovers_their_lane(self):
        self.e.on_join(5, "Sam Servant")
        self.tg("111", "/take waiting room")
        out = self.e.on_leave(5)
        self.assertTrue(any("Uncovered now: waiting room" in t for t in texts(out, "team_post")))

    # ---- watch flags
    def test_watch_flags_alert_on_rename_hand_and_leaving(self):
        self.e.on_chat("w", 1, "watch Member Max", to_everyone=False, to_me=True)
        out = self.e.on_rename(2, "Totally Someone Else")
        self.assertIn("notify_staff", kinds(out))
        self.assertTrue(any("Member Max" in t for t in texts(out, "notify_staff")))
        self.assertFalse(any("Member Max" in t for t in texts(out, "team_post")))     # no names in team chat by default
        self.assertIn("notify_staff", kinds(self.e.on_hand(2, True)))
        self.assertIn("team_post", kinds(self.e.on_leave(2)))

    def test_watched_name_back_in_the_waiting_room(self):
        self.tg("111", "/watch Member Max")
        self.e.on_leave(2)
        out = self.e.on_waiting_room(30, "Member Max")
        self.assertTrue(any("waiting room" in t for t in texts(out, "notify_staff")))

    def test_watch_list_forgotten_by_a_new_meeting(self):
        self.tg("111", "/watch Member Max")
        self.assertEqual(Engine(cfg(), clock=self.clock).watch_names, set())

    # ---- no re-admit, hold list, incident drafts
    def test_removed_person_back_in_waiting_room_is_held(self):
        out = self.e.note_removed(2, "Member Max", "removed")
        self.assertTrue(any("Incident draft" in t for t in texts(out, "team_post")))
        self.assertFalse(any("Member Max" in t for t in texts(out, "team_post")))
        self.e.on_leave(2, quiet=True)
        out = self.e.on_waiting_room(31, "member max.")
        self.assertNotIn(31, self.e.admit_queue)
        self.assertTrue(any("removed earlier" in t for t in texts(out, "notify_staff")))

    def test_no_readmit_can_remove_again(self):
        e = Engine(cfg(rules={**cfg()["rules"], "no_readmit": {"enabled": True, "action": "remove"}}), clock=self.clock)
        e.set_active(True)
        e.note_removed(2, "Member Max")
        self.assertIn("remove", kinds(e.on_waiting_room(31, "Member Max")))

    # ---- verification
    def test_verification_window_link_and_late_reply(self):
        e = Engine(cfg(verification={"enabled": True, "form_url": "https://example.org/form", "window_minutes": 15}),
                   clock=self.clock)
        e.on_join(1, "Host Hannah", staff=True)
        e.set_active(True)
        e.on_join(2, "Member Max")
        out = e.tick("2026-12-06 15:00")
        self.assertTrue(any("verification is open" in t.lower() for t in texts(out, "chat_all")))
        out = e.on_chat("v1", 2, "can I get a VOA please", to_everyone=False, to_me=True)
        self.assertTrue(any("example.org/form" in t for t in texts(out, "chat_to")))
        out = e.tick("2026-12-06 15:15")
        self.assertTrue(any("1 form link" in t for t in texts(out, "team_post")))
        out = e.on_chat("v2", 2, "verify", to_everyone=False, to_me=True)
        self.assertTrue(any("first 15 minutes" in t for t in texts(out, "chat_to")))
        self.assertIn("sent me this privately: hello bot",
                      " ".join(texts(e.on_chat("v3", 2, "hello bot", to_everyone=False, to_me=True), "notify_staff")))

    def test_verification_listed_start_times(self):
        e = Engine(cfg(verification={"enabled": True, "form_url": "x", "starts": ["15:30"], "window_minutes": 10}),
                   clock=self.clock)
        e.set_active(True)
        self.assertNotIn("chat_all", kinds(e.tick("2026-12-06 15:00")))
        self.assertIn("chat_all", kinds(e.tick("2026-12-06 15:31")))
        self.assertIn("chat_all", kinds(e.tick("2026-12-06 15:40")))     # closed

    # ---- languages
    def test_messages_in_two_languages(self):
        e = Engine(cfg(meeting={"languages": ["en", "es"]},
                       messages={"welcome": "Welcome.", "es": {"welcome": "Bienvenidos."}}), clock=self.clock)
        self.assertEqual(e.msg("welcome", ""), "Welcome.\nBienvenidos.")

    # ---- summary and status
    def test_hourly_summary_has_counts_not_names(self):
        self.e.counts = {"admitted": 4, "removed": 1}
        out = self.e.tick("2026-12-06 16:00")
        post = texts(out, "team_post")
        self.assertTrue(post and "4 admitted" in post[0] and "1 removed" in post[0])
        self.assertNotIn("Member Max", post[0])
        self.assertEqual(texts(self.e.tick("2026-12-06 16:00"), "team_post"), [])   # once per hour

    def test_status_from_zoom_and_team_chat(self):
        out = self.e.on_chat("s", 1, "status", to_everyone=False, to_me=True)
        self.assertTrue(any("running" in t for t in texts(out, "chat_to")))
        self.assertTrue(any("running" in t for t in texts(self.tg("111", "/status"), "team_reply")))

    def test_team_chat_can_slow_the_chat(self):
        self.tg("111", "/slow2")
        self.assertEqual(self.e.stage, 2)
        self.tg("111", "/chatreset")
        self.assertEqual(self.e.stage, 0)


class NameListTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.e = Engine(cfg(), clock=self.clock)
        self.e.name_lists = NameLists("k")
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)

    def tg(self, text, account="111"):
        return self.e.on_team_message("telegram", account, "telegram:-100", text)

    def test_add_with_or_without_quotes_and_variants_match(self):
        self.tg('/remove_list_add "Ben Dover"')
        self.tg("/remove_list_add Mike Hunt")
        out = self.e.on_waiting_room(7, "bendover")                  # spacing and case ignored
        self.assertIn("remove", kinds(out))
        out = self.e.on_waiting_room(8, "Micheal Hunt")              # a different spelling is a different name
        self.assertNotIn("remove", kinds(out))
        out = self.tg("/remove_list_add Micheal Hunt")
        self.assertIn("It has 3 names", texts(out, "team_reply")[0])
        self.assertIn("remove", kinds(self.e.on_waiting_room(9, "MICHEAL  HUNT")))

    def test_file_holds_no_readable_names(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "n.json")
            lists = NameLists("secret", path)
            lists.add("remove", "Ben Dover")
            with open(path) as f:
                text = f.read()
            self.assertNotIn("ben", text.lower())
            self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
            self.assertTrue(NameLists("secret", path).has("remove", "Ben.Dover"))
            self.assertFalse(NameLists("other key", path).has("remove", "Ben Dover"))

    def test_running_bot_sees_command_line_adds_and_keeps_them(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "n.json")
            bot = NameLists("secret", path)
            bot.add("remove", "First Name")
            tool = NameLists("secret", path)               # the command line, while the bot runs
            tool.add("remove", "Second Name")
            os.utime(path, ns=(1, 1))                      # make sure the change is noticed even within one clock tick
            self.assertTrue(bot.has("remove", "Second Name"))
            bot.add("remove", "Third Name")
            self.assertEqual(NameLists("secret", path).count("remove"), 3)

    def test_key_check_spots_a_lost_or_changed_key(self):
        from safetybot.namelists import file_key_status
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "n.json")
            NameLists("secret", path).add("remove", "Ben Dover")
            self.assertEqual(file_key_status(path, "secret"), ("ok", 1))
            self.assertEqual(file_key_status(path, "")[0], "missing key")
            self.assertEqual(file_key_status(path, "new key")[0], "wrong key")
            self.assertEqual(file_key_status(os.path.join(d, "none.json"), "secret")[0], "none")

    def test_adding_a_name_already_waiting_removes_them(self):
        self.e.on_waiting_room(7, "Ben Dover")
        out = self.tg("/remove_list_add Ben Dover")
        self.assertIn("remove", kinds(out))
        self.assertIn("I removed them", texts(out, "team_reply")[0])

    def test_delete_works(self):
        self.tg("/remove_list_add Some Name")
        out = self.tg("/remove_list_delete Some Name")
        self.assertIn("Taken off", texts(out, "team_reply")[0])
        self.assertFalse(self.e.on_list("remove", "Some Name"))

    def test_only_servants_and_counts_and_check(self):
        out = self.tg("/remove_list_add Ben Dover", account="999")
        self.assertIn("not on the servant list", texts(out, "team_reply")[0])
        self.assertEqual(self.e.name_lists.count("remove"), 0)
        self.tg("/remove_list_add Ben Dover")
        self.assertIn("Remove list: 1", texts(self.tg("/lists"), "team_reply")[0])
        self.assertIn("is on the remove list", texts(self.tg("/list_check ben dover"), "team_reply")[0])

    def test_host_private_chat_command(self):
        out = self.e.on_chat("Host Hannah", 1, "remove list add Ben Dover", to_everyone=False, to_me=True)
        self.assertTrue(any("Added" in t for t in texts(out, "chat_to")))
        self.assertTrue(self.e.on_list("remove", "Ben Dover"))

    def test_screen_name_action_alert_only_holds_and_tells_hosts(self):
        self.e.cfg["rules"]["name_lists"]["screen_name_action"] = "alert"
        self.tg("/remove_list_add Ben Dover")
        out = self.e.on_waiting_room(7, "Ben Dover")
        self.assertNotIn("remove", kinds(out))
        self.assertIn("notify_staff", kinds(out))
        self.assertIn(7, self.e.flagged_waiting)                     # never auto-admitted

    def test_renaming_themselves_is_turned_off_and_kept_off(self):
        e = Engine(cfg(), clock=self.clock)
        out = e.set_active(True)
        self.assertIn(("allow_rename", False), [(a.kind, a.flag) for a in out])
        out = e.on_rename_setting(True)                               # someone turned it back on
        self.assertIn("allow_rename", kinds(out))
        self.assertIn("notify_staff", kinds(out))
        self.assertEqual(e.on_rename_setting(False), [])             # our own turn-off: nothing more

    def test_incident_note_only_when_the_group_sets_one(self):
        self.tg("/remove_list_add Ben Dover")
        note = " ".join(texts(self.e.on_waiting_room(7, "Ben Dover"), "notify_staff"))
        self.assertNotIn("form", note)
        self.e.cfg["team"]["incident_note"] = "Please log it in the incident form."
        note = " ".join(texts(self.e.on_waiting_room(8, "Ben Dover"), "notify_staff"))
        self.assertIn("waiting room: Ben Dover. Please log it in the incident form.", note)

    def test_log_never_has_the_name(self):
        out = self.tg("/remove_list_add Ben Dover")
        self.assertFalse(any("Ben" in a.log for a in out if a.log))


class ChatOpenCloseTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.e = Engine(cfg(team={"chat_closed_minutes": 5}), clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.on_join(2, "Member Max")
        self.e.set_active(True)
        self.e.on_chat_setting(True)

    def tg(self, text):
        return self.e.on_team_message("telegram", "111", "telegram:-100", text)

    def post(self, n):
        return self.e.on_chat(f"m{n}", 2, f"hello {n}", to_everyone=True, to_me=False)

    def test_close_posts_notice_tells_team_and_hosts_to_keep_everyone(self):
        out = self.tg("/chatclose")
        self.assertTrue(any("because of disruptions" in t and "every 5 minutes" in t for t in texts(out, "chat_all")))
        self.assertTrue(any("Everyone" in t for t in texts(out, "notify_staff")))
        self.assertTrue(any("Sam Servant closed chat" in t for t in texts(out, "team_post")))

    def test_closed_means_one_message_every_few_minutes(self):
        self.tg("/chatclose")
        self.assertNotIn("delete_chat", kinds(self.post(1)))
        self.clock.t += 60
        self.assertIn("delete_chat", kinds(self.post(2)))
        self.clock.t += 5 * 60
        self.assertNotIn("delete_chat", kinds(self.post(3)))
        self.tg("/chatopen")
        self.clock.t += 31                                      # back to the usual slow mode
        self.assertNotIn("delete_chat", kinds(self.post(4)))

    def test_zoom_set_to_hosts_only_closes_our_way_and_asks_for_everyone(self):
        out = self.e.on_chat_setting(False)
        self.assertTrue(self.e.chat_closed)
        self.assertTrue(any("set it back" in t for t in texts(out, "notify_staff")))
        self.assertEqual(self.e.on_chat_setting(False), [])    # the regular check: no repeat

    def test_already_closed_and_reminder(self):
        self.tg("/chatclose")
        self.assertIn("already closed", texts(self.tg("/chatclose"), "team_reply")[0])
        self.clock.t += 14 * 60
        self.assertFalse(any("closed for 15" in t for t in texts(self.e.team_tick("2026-12-06 15:14"), "team_post")))
        self.clock.t += 61
        self.assertTrue(any("closed for 15" in t for t in texts(self.e.team_tick("2026-12-06 15:15"), "team_post")))
        self.assertFalse(any("closed for 15" in t for t in texts(self.e.team_tick("2026-12-06 15:16"), "team_post")))

    def test_host_private_chat_and_status(self):
        out = self.e.on_chat("Host Hannah", 1, "chat open", to_everyone=False, to_me=True)
        self.assertTrue(any("already open" in t for t in texts(out, "chat_to")))
        self.e.on_chat("Host Hannah", 1, "chat close", to_everyone=False, to_me=True)
        self.assertIn("Chat closed (one message every 5 minutes)", self.e.status_text())


class CohostLaneTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.e = Engine(cfg(team={"lanes": ["chair", "waiting room", "chat", "video"], "lane_in_screen_name": True}),
                        clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)
        self.e.is_host = True
        self.e.on_join(5, "Sam Servant")

    def tg(self, text, account="111"):
        return self.e.on_team_message("telegram", account, "telegram:-100", text)

    def test_cohost_with_a_lane_and_own_name_in_front(self):
        out = self.tg("/cohost Sam Servant chair")
        self.assertIn("make_cohost", kinds(out))
        self.assertEqual(self.e.lanes.get("chair"), "Sam Servant")
        self.assertIn(("rename", "Sam Servant - chair"), [(a.kind, a.text) for a in out])
        self.assertIn("You have chair", texts(out, "team_reply")[0])

    def test_plural_lane_and_renamed_servant_still_recognized(self):
        self.tg("/cohost videos")
        self.assertEqual(self.e.lanes.get("video"), "Sam Servant")
        self.e.on_rename(5, "Sam Servant - video")
        self.e.people[5].staff = False
        out = self.tg("/cohost")                                   # still found under the lane name
        self.assertIn("make_cohost", kinds(out))
        out = self.tg("/out")
        self.assertIn(("rename", "Sam Servant"), [(a.kind, a.text) for a in out])

    def test_unknown_lane_asks(self):
        out = self.tg("/cohost bananas")
        self.assertNotIn("make_cohost", kinds(out))
        self.assertIn("Which lane?", texts(out, "team_reply")[0])

    def test_no_renames_when_setting_off(self):
        self.e.cfg["team"]["lane_in_screen_name"] = False
        out = self.tg("/cohost chat")
        self.assertNotIn("rename", kinds(out))
        self.assertEqual(self.e.lanes.get("chat"), "Sam Servant")


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        c = cfg(anchor_slots={"Anna Anchor": 1, "Ben Backup": 2})
        self.e = Engine(c, clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.on_join(9, "Anna Anchor")
        self.e.set_active(True)
        self.e.on_join(2, "Member Max")

    def tg(self, text):
        return self.e.on_team_message("telegram", "111", "telegram:-100", text)

    def test_handoff_needs_the_new_anchor_in_the_meeting(self):
        out = self.tg("/handoff Ben Backup")
        self.assertNotIn("handoff", kinds(out))
        self.assertTrue(any("isn't in the meeting" in t for t in texts(out, "team_reply")))

    def test_handoff_passes_host_first_when_the_bot_is_host(self):
        self.e.on_join(10, "Ben Backup")
        self.e.is_host = True
        out = self.tg("/handoff ben")
        self.assertEqual(kinds(out)[0], "make_host")
        self.assertEqual(out[0].user_id, 10)
        h = [a for a in out if a.kind == "handoff"][0]
        self.assertEqual((h.user_id, h.text, h.to), (2, "Ben Backup", "telegram:-100"))

    def test_handoff_without_host_just_switches(self):
        self.e.on_join(10, "Ben Backup")
        self.assertNotIn("make_host", kinds(self.tg("/handoff Ben Backup")))

    def test_unknown_anchor_lists_the_choices(self):
        out = self.tg("/handoff Nobody")
        self.assertTrue(any("Anna Anchor" in t and "Ben Backup" in t for t in texts(out, "team_reply")))

    def test_memory_kept_across_handoff_but_not_a_new_meeting(self):
        self.e.set_watch("Member Max", True, "Sam")
        self.e.note_removed(3, "Raid Ron")
        self.tg("/take wr")
        self.e._host_command(self.e.people[1], "slow 2")
        out = self.e.begin_handoff("Ben Backup")
        self.assertIn("chat_all", kinds(out))
        self.assertNotIn("team_post", kinds(out))              # no "stopped" alarm for a planned switch
        self.assertEqual(self.e.people, {})
        self.e.on_join(21, "Member Max")                        # rejoined: new ids
        self.e.set_active(True)
        self.assertEqual(self.e.stage, 2)                       # chat stage kept
        self.assertIn(21, self.e.watch_ids)                     # watch list kept, matched by name
        self.assertEqual(self.e.lanes.get("waiting room"), "Sam Servant")
        self.e.meeting_over()
        self.assertEqual((self.e.watch_names, self.e.removed_names, self.e.stage), (set(), set(), 0))
        self.assertEqual(self.e.lanes.get("waiting room"), "Sam Servant")   # lanes are about shifts, not meetings

    def test_anchor_join_and_status_commands(self):
        self.assertEqual(kinds(self.tg("/anchor")), ["anchor_status"])
        self.assertEqual(kinds(self.tg("/join")), ["join_now"])
        e = Engine(cfg(), clock=self.clock)
        e.presence = "Not in the meeting. Trying again every 60 seconds."
        self.assertIn("Trying again", e.status_text())

    def test_anchor_slots_count_as_anchors(self):
        self.assertTrue(self.e.is_anchor(9))


class AnchorNameSpoofTest(unittest.TestCase):
    """Names can be copied, so an Anchor is trusted only by the exact screen name, and a
    name that merely looks like an Anchor's or a servant's is held for a person to admit."""
    LOOKALIKES = ["Anna.Anchor", "AnnaAnchor", "Anna_Anchor", "Anna Anchor - chat", "Anna Anchor!", "Annä Anchor"]

    def setUp(self):
        self.clock = Clock()
        self.e = Engine(cfg(), clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)

    def test_exact_name_is_still_an_anchor_whatever_the_capitals(self):
        for uid, name in ((9, "Anna Anchor"), (10, "ANNA ANCHOR"), (11, " anna anchor ")):
            self.e.on_join(uid, name)
            self.assertTrue(self.e.protected(uid), name)
            self.assertTrue(self.e.is_anchor(uid), name)
            self.assertIn(uid, self.e.anchor_present)

    def test_a_look_alike_name_is_not_protected(self):
        for i, name in enumerate(self.LOOKALIKES):
            uid = 20 + i
            self.e.on_join(uid, name)
            self.assertFalse(self.e.protected(uid), name)
            self.assertFalse(self.e.is_anchor(uid), name)
            self.assertNotIn(uid, self.e.anchor_present, name)

    def test_a_look_alike_gets_the_chat_rules(self):
        self.e.on_join(20, "Anna.Anchor")
        out = self.e.on_chat("m1", 20, "ass", to_everyone=True, to_me=False)
        self.assertIn("delete_chat", kinds(out))
        for _ in range(2):
            self.e.on_hand(20, True)
            self.e.on_hand(20, False)
        self.assertIn("remove", kinds(self.e.on_hand(20, True)))

    def test_hosts_are_told_when_a_look_alike_joins(self):
        out = self.e.on_join(20, "Anna Anchor - chat")
        self.assertTrue(any("very close" in t for t in texts(out, "notify_staff")))
        out = self.e.on_join(9, "Anna Anchor")           # the real one: no alert
        self.assertFalse(any("very close" in t for t in texts(out, "notify_staff")))

    def test_a_look_alike_does_not_hide_the_real_anchor_leaving(self):
        self.e.on_join(9, "Anna Anchor")
        self.e.on_join(20, "Anna.Anchor")
        out = self.e.on_leave(9)
        self.assertTrue(any("Anchor" in t for t in texts(out, "team_post")))

    def test_a_look_alike_in_the_waiting_room_is_held_not_admitted(self):
        for i, name in enumerate(self.LOOKALIKES + ["Anna Anchor", "Sam Servant", "sam.servant", "Sam Servant - video"]):
            uid = 40 + i
            out = self.e.on_waiting_room(uid, name)
            self.assertNotIn(uid, self.e.admit_queue, name)
            self.assertIn(uid, self.e.flagged_waiting, name)
            self.assertTrue(any("a host decides" in t for t in texts(out, "notify_staff")), name)

    def test_ordinary_names_are_still_admitted(self):
        self.e.on_waiting_room(50, "Member Max")
        self.e.on_waiting_room(51, "Sam Smith")           # shares a first name with a servant
        self.assertIn(50, self.e.admit_queue)
        self.assertIn(51, self.e.admit_queue)

    def test_holding_trusted_names_can_be_turned_off(self):
        c = cfg()
        c["team"]["hold_trusted_names"] = False
        e = Engine(c, clock=self.clock)
        e.set_active(True)
        e.on_waiting_room(60, "Anna.Anchor")
        self.assertIn(60, e.admit_queue)

    def test_servant_arrival_alert_needs_the_exact_name(self):
        out = self.e.on_join(70, "Sam Servant")
        self.assertTrue(any("Sam Servant is in the meeting" in t for t in texts(out, "team_post")))
        out = self.e.on_join(71, "Sam.Servant")
        self.assertFalse(any("is in the meeting" in t for t in texts(out, "team_post")))
        self.assertTrue(any("very close" in t for t in texts(out, "notify_staff")))

    def test_a_real_servant_who_is_cohost_gets_no_look_alike_alert(self):
        out = self.e.on_join(72, "Sam Servant", staff=True)
        self.assertFalse(any("very close" in t for t in texts(out, "notify_staff")))

    def test_anchor_slots_names_are_exact_too(self):
        e = Engine(cfg(anchor_slots={"Ben Backup": 2}), clock=self.clock)
        e.set_active(True)
        e.on_join(80, "Ben Backup")
        e.on_join(81, "Ben.Backup")
        self.assertTrue(e.protected(80))
        self.assertFalse(e.protected(81))


class DropsTest(unittest.TestCase):
    DROPS = [
        {"name": "opening", "at": [":00"], "text": "Welcome to the meeting.\n\nPlease mute unless sharing.",
         "text_es": "Bienvenidos."},
        {"name": "seventh tradition", "at": ["15:30"], "days": ["Sat"], "text": "Seventh Tradition: link in the group page."},
        {"name": "lead closed", "at": [], "text": "Chat is closed during the lead."},
    ]

    def setUp(self):
        self.clock = Clock()
        self.e = Engine(cfg(chat_drops=self.DROPS, meeting={"languages": ["en", "es"]}), clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)

    def test_hourly_drop_splits_messages_and_adds_spanish(self):
        out = self.e.tick("2026-12-05 16:00")
        self.assertEqual(texts(out, "chat_all"), ["Welcome to the meeting.", "Please mute unless sharing.", "Bienvenidos."])
        self.assertEqual(texts(self.e.tick("2026-12-05 16:00"), "chat_all"), [])      # never twice

    def test_set_time_only_on_its_day(self):
        self.assertEqual(texts(self.e.tick("2026-12-04 15:30"), "chat_all"), [])     # a Friday
        self.assertTrue(texts(self.e.tick("2026-12-05 15:30"), "chat_all"))          # Saturday

    def test_drop_by_command_and_list(self):
        out = self.e.on_team_message("telegram", "111", "telegram:-1", "/post lead")
        self.assertEqual(texts(out, "chat_all"), ["Chat is closed during the lead."])
        out = self.e.on_chat("d", 1, "post ?", to_everyone=False, to_me=True)
        self.assertTrue(any("opening" in t and "seventh tradition" in t for t in texts(out, "chat_to")))

    def test_post_question_mark_lists_the_names(self):
        for text in ("/post ?", "/post"):
            reply = texts(self.e.on_team_message("telegram", "111", "telegram:-1", text), "team_reply")[0]
            self.assertEqual(reply, "Chats you can post: opening, seventh tradition, lead closed. Send /post NAME.")
        out = self.e.on_chat("d", 1, "post ?", to_everyone=False, to_me=True)
        self.assertTrue(any(t.startswith("Chats you can post") for t in texts(out, "chat_to")))

    def test_no_drops_when_not_cohost(self):
        e = Engine(cfg(chat_drops=self.DROPS), clock=self.clock)
        self.assertEqual(texts(e.tick("2026-12-05 16:00"), "chat_all"), [])


class AddChatTest(unittest.TestCase):
    """Chat drops added from the team chat with /add_chat."""
    def setUp(self):
        self.clock = Clock()
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "chat-drops.json")
        self.e = Engine(cfg(meeting={"starts": ["19:00", "20:00"]}), clock=self.clock)
        self.e.drop_store = DropStore(self.path)
        self.e.local_now = lambda: datetime(2026, 12, 7, 19, 15)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)

    def tg(self, text, account="111", admin=True):
        return self.e.on_team_message("telegram", account, "telegram:-100", text, "", admin)

    def test_only_group_admins_change_chat_posts(self):
        out = self.tg('/add_chat chat_x "x"', admin=False)
        self.assertIn("Only the team group's admins", texts(out, "team_reply")[0])
        self.assertFalse(os.path.exists(self.path))
        self.tg('/add_chat chat_x "x"')
        self.assertEqual(texts(self.tg("/chat_x", admin=False), "chat_all"), ["x"])     # anyone can post it

    def test_parse_forms(self):
        d, _ = parse_add('/chat_big_book "If you would like a Big Book, fill out the form." [none]')
        self.assertEqual((d["name"], d["text"], d["at"]), ("chat_big_book", "If you would like a Big Book, fill out the form.", []))
        d, _ = parse_add("chat_voa_closed \u201cClosed. Next one at {next_meeting}.\u201d +15")
        self.assertEqual((d["text"], d["at"]), ("Closed. Next one at {next_meeting}.", ["+15"]))
        d, _ = parse_add("hello Plain words with no quotes 19:30")
        self.assertEqual((d["text"], d["at"]), ("Plain words with no quotes", ["19:30"]))
        self.assertIsNone(parse_add("big-book text")[0])               # name must be snake_case
        self.assertIsNone(parse_add('chat_x "open quote only')[0])
        self.assertIsNone(parse_add('chat_x "text" 25:00')[0])

    def test_add_then_post_by_its_own_command_and_keep_across_restart(self):
        reply = texts(self.tg('/add_chat /chat_big_book "Big Book requests: fill out the form." none'), "team_reply")[0]
        self.assertIn("Saved /chat_big_book", reply)
        out = self.tg("/chat_big_book")
        self.assertEqual(texts(out, "chat_all"), ["Big Book requests: fill out the form."])
        e2 = Engine(cfg(), clock=self.clock)
        e2.drop_store = DropStore(self.path)
        self.assertIn("chat_big_book", e2.post_names())

    def test_plus_minutes_after_each_start_and_next_meeting_filled(self):
        self.tg('/add_chat chat_voa_closed "Verification is closed. Next chance: {next_meeting} US Eastern time." +15')
        self.assertEqual(texts(self.e.tick("2026-12-07 18:15"), "chat_all"), [])     # 18:00 isn't a start
        out = self.e.tick("2026-12-07 19:15")
        self.assertEqual(texts(out, "chat_all"), ["Verification is closed. Next chance: 8:00 PM US Eastern time."])
        self.assertEqual(texts(self.e.tick("2026-12-07 19:15"), "chat_all"), [])     # never twice

    def test_hourly_meetings_by_default(self):
        e = Engine(cfg(), clock=self.clock)
        e.local_now = lambda: datetime(2026, 12, 7, 19, 15)
        self.assertEqual(e.next_meeting().strftime("%H:%M"), "20:00")

    def test_cant_shadow_a_command_and_remove_works(self):
        self.assertIn("already a command", texts(self.tg('/add_chat status "x"'), "team_reply")[0])
        self.tg('/add_chat chat_x "x"')
        self.assertIn("Removed", texts(self.tg("/remove_chat chat_x"), "team_reply")[0])
        self.assertIn("don't know", texts(self.tg("/chat_x"), "team_reply")[0])

    def test_only_servants(self):
        out = self.tg('/add_chat chat_x "x"', account="999")
        self.assertIn("not on the servant list", texts(out, "team_reply")[0])
        self.assertFalse(os.path.exists(self.path))


class GroupTrustTest(unittest.TestCase):
    """Telegram with no servant list: the team group is the vetting."""
    def setUp(self):
        self.clock = Clock()
        c = cfg(telegram={"team_chat_ids": [-100]}, team={"lanes": ["chair", "chat"], "host_mode": "keep"})
        self.e = Engine(c, clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.on_join(5, "Pat S")
        self.e.set_active(True)
        self.e.set_host(True)

    def tg(self, text, account="555", where="telegram:-100", display="Pat"):
        return self.e.on_team_message("telegram", account, where, text, display)

    def test_private_messages_are_turned_away(self):
        out = self.tg("/status", where="telegram:555")
        self.assertIn("only take commands in the team group", texts(out, "team_reply")[0])

    def test_anyone_in_the_group_can_use_commands(self):
        self.assertIn("running", texts(self.tg("/status", account="999"), "team_reply")[0].lower())

    def test_cohost_needs_the_zoom_name_once_then_remembers_in_memory_only(self):
        self.assertIn("Which Zoom screen name", texts(self.tg("/cohost chair"), "team_reply")[0])
        out = self.tg("/cohost Pat S chair")
        self.assertIn("make_cohost", kinds(out))
        self.assertIn("You have chair", texts(out, "team_reply")[0])
        self.assertIn("Pat S", texts(self.tg("/lanes"), "team_reply")[0])
        out = self.tg("/pass chair")
        self.assertNotIn("Tell me your Zoom name", " ".join(a.text or "" for a in out))
        self.assertNotIn("Pat S: chair", texts(self.tg("/lanes"), "team_reply")[0])
        self.e.meeting_over()
        self.assertEqual(self.e.claimed, {})

    def test_two_people_cant_claim_the_same_name(self):
        self.tg("/in Pat S")
        out = self.tg("/in Pat S", account="777")
        self.assertIn("already said they're Pat S", texts(out, "team_reply")[0])

    def test_lane_command_before_saying_a_name(self):
        self.assertIn("Tell me your Zoom name first", texts(self.tg("/out"), "team_reply")[0])


class EmailVerificationTest(unittest.TestCase):
    V = {"enabled": True, "mode": "email", "window_minutes": 10, "send_after_minutes": 50, "reminder_minute": 40,
         "remember_days": 14, "meeting_name": "the 3 PM meeting"}

    def setUp(self):
        self.clock = Clock()
        self.now = [1_000_000.0]
        self.e = Engine(cfg(verification=dict(self.V)), clock=self.clock)
        self.e.voa_lists = VoaLists("k", None, clock=lambda: self.now[0])
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)
        self.e.on_join(2, "Pat S")
        self.e.on_join(3, "Lee R")
        self.e.tick("2026-12-06 15:00")                         # window opens

    def pm(self, uid, text):
        return self.e.on_chat("x", uid, text, to_everyone=False, to_me=True)

    def code_for(self, out):
        body = [a.text for a in out if a.kind == "send_email"][0]
        return re.search(r"code is (\d{6})", body).group(1)

    def test_full_flow_code_confirm_remember_and_send(self):
        out = self.pm(2, "pat@example.org")
        mail = [a for a in out if a.kind == "send_email"][0]
        self.assertEqual(mail.to, "pat@example.org")
        self.assertNotIn("Alcoholics", mail.text)                   # the code email names no meeting or group
        self.assertNotIn("AA", mail.text)
        self.assertTrue(any("check your email" in t for t in texts(out, "chat_to")))
        out = self.pm(2, self.code_for(out))
        self.assertTrue(any("remembered for 14 days" in t for t in texts(out, "chat_to")))
        self.pm(2, "yes")
        self.assertTrue(self.e.voa_lists.is_remembered("PAT@example.org"))
        out = self.e.tick("2026-12-06 15:50")
        sent = [a for a in out if a.kind == "send_email"]
        self.assertEqual(len(sent), 1)
        self.assertIn("Pat S attended the 3 PM meeting on", sent[0].text)   # no meeting number: no ID line
        self.assertIn("keeps no attendance records", sent[0].text)
        self.assertIn("can't be checked against anyone's legal name", sent[0].text)
        self.assertEqual(self.e.voa, {})                             # addresses forgotten
        self.assertFalse(any("example.org" in t for t in texts(out, "team_post")))

    def test_verification_names_the_meeting_id(self):
        self.e.cfg["meeting"]["number"] = "12345678901"
        out = self.pm(2, "pat@example.org")
        self.pm(2, self.code_for(out))
        sent = [a for a in self.e.tick("2026-12-06 15:50") if a.kind == "send_email"]
        self.assertIn("the 3 PM meeting (Zoom meeting ID 123 4567 8901) on", sent[0].text)

    def test_no_code_no_verification(self):
        self.pm(3, "lee@example.org")
        out = self.e.tick("2026-12-06 15:50")
        self.assertNotIn("send_email", kinds(out))
        self.assertTrue(any("1 never confirmed" in t for t in texts(out, "team_post")))

    def test_left_before_the_end_gets_nothing_but_a_rejoin_with_a_number_counts(self):
        out = self.pm(2, "pat@example.org")
        self.pm(2, self.code_for(out))
        self.e.on_leave(2)
        self.assertNotIn("send_email", kinds(self.e.tick("2026-12-06 15:50")))
        # again, but Pat rejoins as "Pat S 1" after a dropped connection
        self.e.tick("2026-12-06 16:00")
        self.e.on_join(5, "Pat S")
        out = self.pm(5, "pat@example.org")
        self.pm(5, self.code_for(out))
        self.e.on_leave(5)
        self.e.on_join(6, "Pat S 1")
        self.assertIn("send_email", kinds(self.e.tick("2026-12-06 16:50")))

    def test_remembered_address_skips_the_code(self):
        self.e.voa_lists.remember("pat@example.org", 14)
        out = self.pm(2, "pat@example.org")
        self.assertNotIn("send_email", kinds(out))
        self.assertIn("send_email", kinds(self.e.tick("2026-12-06 15:50")))

    def test_remembered_expires(self):
        self.e.voa_lists.remember("pat@example.org", 14)
        self.now[0] += 15 * 86400
        self.e.voa_lists.purge()
        self.assertFalse(self.e.voa_lists.is_remembered("pat@example.org"))

    def test_blocked_address_gets_nothing(self):
        self.e.voa_lists.block("pat@example.org")
        out = self.pm(2, "pat@example.org")
        self.assertNotIn("send_email", kinds(out))

    def test_codes_per_address_capped_per_day(self):
        for uid in (2, 3, 1):
            pass
        for n in range(3):
            self.e.voa_lists.note_code("target@example.org")
        out = self.pm(2, "target@example.org")
        self.assertNotIn("send_email", kinds(out))

    def test_wrong_code_and_too_many_tries(self):
        self.pm(2, "pat@example.org")
        for _ in range(4):
            self.pm(2, "000000" if self.e.voa[2]["code"] != "000000" else "111111")
        out = self.pm(2, "000000" if self.e.voa[2]["code"] != "000000" else "111111")
        self.assertTrue(any("last try" in t for t in texts(out, "chat_to")))
        self.assertNotIn(2, self.e.voa)

    def test_one_request_per_person_and_late_requests(self):
        self.pm(2, "pat@example.org")
        out = self.pm(2, "other@example.org")
        self.assertNotIn("send_email", kinds(out))
        self.e.tick("2026-12-06 15:10")                         # window closed
        out = self.pm(3, "lee@example.org")
        self.assertNotIn("send_email", kinds(out))
        self.assertTrue(any("first 10 minutes" in t for t in texts(out, "chat_to")))

    def test_reminder_at_40_for_unconfirmed(self):
        self.pm(2, "pat@example.org")
        out = self.e.tick("2026-12-06 15:40")
        self.assertTrue(any("Reminder" in t for t in texts(out, "chat_to")))

    def test_fingerprints_hide_addresses(self):
        lists = VoaLists("secret", None)
        lists.remember("pat@example.org", 14)
        self.assertNotIn("pat", str(lists.data))
        self.assertFalse(VoaLists("other key", None).is_remembered("pat@example.org"))


class ReportTest(unittest.TestCase):
    def test_monthly_counts(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".log") as f:
            f.write("2026-12-01 10:00:00 admitted\n2026-12-01 10:00:10 admitted\n"
                    "2026-12-01 10:01:00 repeat chat: copies deleted, person removed\n"
                    "2026-11-30 10:00:00 admitted\n")
        try:
            r = summarize(f.name, "2026-12")
            self.assertIn("2 people admitted", r)
            self.assertIn("1 removed", r)
        finally:
            os.unlink(f.name)


class MessengerTest(unittest.TestCase):
    def test_telegram_only_team_chats_and_private(self):
        msg = {"update_id": 1, "message": {"text": "/cohost", "chat": {"id": -5, "type": "group"}, "from": {"id": 111}}}
        self.assertIsNotNone(parse_telegram_update(msg, {"-5"}))
        self.assertIsNone(parse_telegram_update(msg, {"-6"}))
        dm = {"update_id": 2, "message": {"text": "/help", "chat": {"id": 111, "type": "private"}, "from": {"id": 111}}}
        self.assertEqual(parse_telegram_update(dm, set()).reply_to, "telegram:111")

    def test_whatsapp_signature_and_parse(self):
        body = json.dumps({"entry": [{"changes": [{"value": {
            "contacts": [{"wa_id": "15550001111", "profile": {"name": "W"}}],
            "messages": [{"from": "15550001111", "type": "text", "text": {"body": "status"}}]}}]}]}).encode()
        sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
        self.assertTrue(whatsapp_signature_ok(body, sig, "secret"))
        self.assertFalse(whatsapp_signature_ok(body, sig, "wrong"))
        msgs = parse_whatsapp_webhook(json.loads(body))
        self.assertEqual((msgs[0].account, msgs[0].text), ("15550001111", "status"))


if __name__ == "__main__":
    unittest.main()
