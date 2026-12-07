"""Tests for the rules. Run from the project folder: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from safetybot.engine import Engine, normalize  # noqa: E402

CFG = {
    "rules": {
        "repeat_chat": {"enabled": True, "count": 3, "seconds": 30, "action": "remove", "delete_copies": True},
        "hand_spam": {"enabled": True, "count": 4, "seconds": 10, "action": "remove"},
        "auto_admit": {"enabled": True, "wait_before_seconds": 10, "seconds_between_admits": 10},
        "welcome": {"enabled": True},
        "rename_generic": {"enabled": True},
        "name_lists": {"enabled": True},
        "camera_on": {"enabled": False},
        "picture_watch": {"enabled": True, "quiet_seconds": 10},
        "banned_words": {"enabled": True, "strikes": 5, "action": "remove"},
    },
    "lists": {"remove_list": ["Bad Actor"], "disruptor_names": ["zoom support"],
              "tier2_words": ["ass", "go away"], "tier2_anywhere": ["zzslur"],
              "tier2_emoji": ["🍆", "🖕", "👉👌"], "tier1_words": ["zzhate"], "tier1_anywhere": ["zzworse"]},
    "messages": {"welcome": "Welcome to the meeting. If you have questions, please ask the host."},
}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def kinds(actions):
    return [a.kind for a in actions]


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.e = Engine({k: (v.copy() if isinstance(v, dict) else list(v)) for k, v in CFG.items()}, clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)
        self.e.on_join(2, "Spammer")

    def chat(self, uid, text, msg_id):
        return self.e.on_chat(msg_id, uid, text, to_everyone=True, to_me=False)

    def test_normalize_catches_near_copies(self):
        self.assertEqual(normalize("BUY NOW!!"), normalize("buy  now."))
        self.assertEqual(normalize("f.r.e.e"), normalize("FREE"))

    def test_three_repeats_delete_all_and_remove(self):
        self.assertEqual(self.chat(2, "spam spam", "m1"), [])
        self.assertEqual(self.chat(2, "SPAM spam!", "m2"), [])
        out = self.chat(2, "spam  spam", "m3")
        self.assertEqual([a.msg_id for a in out if a.kind == "delete_chat"], ["m1", "m2", "m3"])
        self.assertIn("remove", kinds(out))
        self.assertIn("notify_staff", kinds(out))

    def test_repeats_outside_window_dont_count(self):
        self.chat(2, "hi", "m1")
        self.clock.t += 31
        self.chat(2, "hi", "m2")
        self.assertEqual(self.chat(2, "hi", "m3"), [])

    def test_three_people_same_message_is_fine(self):
        self.e.on_join(3, "Ann")
        self.e.on_join(4, "Bob")
        for uid, mid in ((2, "a"), (3, "b"), (4, "c")):
            self.assertEqual(self.chat(uid, "Happy birthday!", mid), [])

    def test_staff_chat_is_never_policed(self):
        for mid in "abc":
            self.assertEqual(self.chat(1, "Welcome everyone", mid), [])

    def test_private_messages_are_not_policed(self):
        for mid in "abc":
            self.assertEqual(self.e.on_chat(mid, 2, "hi", to_everyone=False, to_me=False), [])

    def test_members_cannot_command(self):
        out = self.e.on_chat("c1", 2, "remove host hannah", to_everyone=False, to_me=True)
        self.assertEqual([a.kind for a in out if a.kind not in ("notify_staff", "chat_to")], [])   # only passed on

    def test_nothing_happens_before_cohost(self):
        e = Engine(CFG, clock=self.clock)
        e.on_join(2, "Spammer")
        for mid in "abc":
            self.assertEqual(e.on_chat(mid, 2, "x", True, False), [])

    def test_hand_spam_removes(self):
        for _ in range(3):
            self.assertEqual(self.e.on_hand(2, raised=True), [])
            self.assertEqual(self.e.on_hand(2, raised=False), [])
        self.assertEqual(kinds(self.e.on_hand(2, raised=True))[0], "remove")   # 4 raises, the old test's count

    def test_generic_names_renamed_in_order(self):
        a = self.e.on_join(7, "iPhone")
        b = self.e.on_join(8, "Zoom User")
        self.assertEqual([x.text for x in a + b if x.kind == "rename"], ["Zoom User 1", "Zoom User 2"])
        self.assertEqual([x for x in self.e.on_join(9, "Zoom User 4") if x.kind == "rename"], [])

    def test_generic_name_gets_private_name_change_note(self):
        out = self.e.on_join(7, "iPhone")
        notes = [x for x in out if x.kind == "chat_to" and x.user_id == 7]
        self.assertTrue(any("co-host" in x.text and "Pat S - OH" in x.text for x in notes))
        self.assertTrue(any(x.kind == "notify_staff" for x in out))
        self.assertFalse(any("co-host" in x.text for x in self.e.on_join(8, "Nina N") if x.kind == "chat_to"))

    def test_renamed_in_waiting_room_gets_note_after_admit(self):
        self.e.on_waiting_room(30, "iPad")
        out = self.e.on_join(30, "Zoom User 1")
        self.assertTrue(any(x.kind == "chat_to" and "co-host" in x.text for x in out))
        self.assertTrue(any(x.kind == "notify_staff" and "iPad" in x.text for x in out))

    def test_welcome_goes_to_the_person(self):
        out = self.e.on_join(10, "Nina N")
        self.assertEqual((out[0].kind, out[0].user_id), ("chat_to", 10))

    def test_remove_list_ignores_punctuation_but_needs_whole_name(self):
        self.assertIn("remove", kinds(self.e.on_waiting_room(12, "bad actor.")))
        self.assertIn("remove", kinds(self.e.on_waiting_room(13, "Bad-Actor")))
        self.assertNotIn("remove", kinds(self.e.on_waiting_room(14, "Bad Actor Jones")))

    def test_remove_list_removes_and_tells_the_hosts(self):
        out = self.e.on_waiting_room(11, "Bad Actor")
        self.assertEqual(kinds(out)[:2], ["remove", "notify_staff"])

    def test_disruptor_names_are_flagged_not_removed(self):
        out = self.e.on_waiting_room(12, "Real Zoom Support")
        self.assertEqual(kinds(out), ["notify_staff"])

    def test_one_at_a_time_10_in_waiting_room_10_between(self):
        for uid, name in ((20, "Ann"), (21, "Bob")):
            self.e.on_waiting_room(uid, name)
        self.clock.t += 9
        self.assertEqual(self.e.tick(), [])                      # Ann hasn't waited 10 seconds
        self.clock.t += 1
        self.assertEqual([(a.kind, a.user_id) for a in self.e.tick() if a.kind == "admit"], [("admit", 20)])
        self.clock.t += 9
        self.assertEqual(self.e.tick(), [])                      # 10 seconds between admits
        self.clock.t += 1
        self.assertEqual([(a.kind, a.user_id) for a in self.e.tick() if a.kind == "admit"], [("admit", 21)])

    def test_every_admit_tells_the_hosts_with_the_time(self):
        self.e.time_label = lambda: "10:41 PM EST"
        self.e.on_waiting_room(22, "Cal")
        self.clock.t += 10
        out = self.e.tick()
        self.assertIn(("notify_staff", "Admitted Cal at 10:41 PM EST."), [(a.kind, a.text) for a in out])

    def test_late_arrival_still_waits_its_own_10_seconds(self):
        self.e.on_waiting_room(50, "Dee")
        self.clock.t += 60
        self.e.tick()                                            # Dee admitted
        self.clock.t += 60
        self.e.on_waiting_room(51, "Eve")
        self.assertEqual(self.e.tick(), [])
        self.clock.t += 10
        self.assertEqual([(a.kind, a.user_id) for a in self.e.tick() if a.kind == "admit"], [("admit", 51)])

    def test_welcome_waits_and_skips_anyone_sent_back(self):
        self.e.cfg["rules"]["welcome"] = {"enabled": True, "delay_seconds": 15}
        self.assertEqual([a for a in self.e.on_join(70, "Gil") if a.kind == "chat_to"], [])
        self.e.on_join(71, "Hal")
        self.e.on_leave(71)                                      # servant sent Hal back for his picture
        self.clock.t += 15
        self.assertEqual([a.user_id for a in self.e.tick() if a.kind == "chat_to"], [70])

    def test_blacklisted_names_are_not_admitted(self):
        self.e.on_waiting_room(30, "Bad Actor")
        self.e.on_waiting_room(31, "Real Zoom Support")
        self.assertEqual([a for a in self.e.tick() if a.kind == "admit"], [])

    def test_moved_back_by_a_host_waits_for_a_person(self):
        self.e.on_leave(2)                      # a host moved Spammer to the waiting room: same id
        out = self.e.on_waiting_room(2, "Spammer")
        self.assertIn("won't admit them", out[-1].text)
        self.clock.t += 60
        self.assertEqual([a for a in self.e.tick() if a.kind == "admit"], [])

    def test_left_and_rejoined_is_a_new_arrival(self):
        self.e.on_leave(2)                      # Spammer left; rejoining gives a new id
        self.e.on_waiting_room(40, "Spammer")
        self.clock.t += 10
        self.assertEqual([(a.kind, a.user_id) for a in self.e.tick() if a.kind == "admit"], [("admit", 40)])


class PictureTest(unittest.TestCase):
    setUp = EngineTest.setUp
    def test_picture_change_alerts_staff_once_per_10_seconds(self):
        self.clock.t += 20                                          # past the arrival grace
        out = self.e.on_picture_change(2)
        self.assertIn("changed their profile picture", out[0].text)
        self.assertEqual(self.e.on_picture_change(2), [])
        self.clock.t += 10
        self.assertEqual(len(self.e.on_picture_change(2)), 1)


class BannedWordTest(unittest.TestCase):
    setUp = EngineTest.setUp
    chat = EngineTest.chat

    def test_banned_word_deleted_person_stays(self):
        out = self.chat(2, "you are an ASS!", "b1")
        self.assertEqual(kinds(out), ["delete_chat", "notify_staff"])   # deleted, hosts told, nobody removed
        self.assertEqual(out[0].msg_id, "b1")
        self.assertEqual(out[1].text, "Deleted a message from Spammer: a banned word.")

    def test_banned_words_are_whole_words(self):
        self.assertEqual(self.chat(2, "great class today, thanks", "b1"), [])
        self.assertEqual(kinds(self.chat(2, "please go away now", "b2"))[0], "delete_chat")

    def test_banned_anywhere_catches_spelled_out(self):
        self.assertEqual(kinds(self.chat(2, "z z s.l-u r", "b1"))[0], "delete_chat")
        self.assertEqual(kinds(self.chat(2, "xzzslurx", "b2")), ["delete_chat"])        # note already sent

    def test_banned_emoji(self):
        self.assertEqual(kinds(self.chat(2, "nice 🍆", "e1"))[0], "delete_chat")
        self.assertEqual(kinds(self.chat(2, "🖕🏽", "e2"))[0], "delete_chat")       # skin tone still matches
        self.assertEqual(kinds(self.chat(2, "look 👉👌", "e3"))[0], "delete_chat")
        self.assertEqual(self.chat(2, "thank you 🙏❤️", "e4"), [])
        self.assertEqual(self.chat(2, "👉 over there", "e5"), [])                   # half a pair is fine

    def test_fifth_banned_word_removes_and_leaves_other_messages(self):
        self.chat(2, "hello all", "ok1")
        for i in range(4):
            self.assertNotIn("remove", kinds(self.chat(2, f"ass {i}", f"b{i}")))
        out = self.chat(2, "ass again", "b4")
        self.assertIn("remove", kinds(out))
        self.assertEqual([a.msg_id for a in out if a.kind == "delete_chat"], ["b4"])
        self.assertIn("notify_staff", kinds(out))

    def test_staff_banned_words_not_policed(self):
        self.assertEqual(self.chat(1, "ass", "s1"), [])

    def test_tier1_word_removes_on_first_try(self):
        out = self.chat(2, "you zzhate", "t1")
        self.assertEqual(kinds(out)[:2], ["delete_chat", "remove"])
        self.assertTrue(any("tier 1" in t for t in [a.text for a in out if a.kind == "notify_staff"]))

    def test_tier1_anywhere_catches_spelled_out(self):
        self.assertIn("remove", kinds(self.chat(2, "z z w o r s e", "t1")))

    def test_tier2_then_tier1_removes(self):
        self.assertNotIn("remove", kinds(self.chat(2, "ass", "a1")))
        self.assertIn("remove", kinds(self.chat(2, "zzhate", "a2")))

    def test_tier2_removes_on_the_strikes_count(self):
        self.e.cfg["rules"]["banned_words"] = {"enabled": True, "strikes": 3, "action": "remove"}
        self.assertNotIn("remove", kinds(self.chat(2, "ass", "a1")))
        self.assertNotIn("remove", kinds(self.chat(2, "go away", "a2")))   # any tier 2 word counts
        self.assertIn("remove", kinds(self.chat(2, "ass", "a3")))


class HelpRepeatTest(unittest.TestCase):
    setUp = EngineTest.setUp
    chat = EngineTest.chat

    def test_repeated_help_is_never_removed_and_hosts_are_asked_to_reach_out(self):
        outs = [self.chat(2, "help me please", f"h{i}") for i in range(6)]
        self.assertFalse(any("remove" in kinds(o) for o in outs))
        notes = [a.text for o in outs for a in o if a.kind == "notify_staff"]
        self.assertEqual(len(notes), 1)                                  # once, not every time
        self.assertIn("keeps asking for help", notes[0])

    def test_help_still_follows_slow_mode(self):
        self.e.cfg["rules"]["slow_mode"] = {"enabled": True, "seconds": 30}
        self.assertNotIn("delete_chat", kinds(self.chat(2, "help", "h1")))
        self.assertIn("delete_chat", kinds(self.chat(2, "help", "h2")))   # too soon
        self.clock.t += 31
        self.assertNotIn("delete_chat", kinds(self.chat(2, "help", "h3")))

    def test_help_with_a_listed_word_gets_the_word_rule(self):
        out = self.chat(2, "help zzhate", "h1")
        self.assertIn("remove", kinds(out))

    def test_spanish_and_ordinary_repeats(self):
        self.assertFalse(any("remove" in kinds(self.chat(2, "ayuda", f"s{i}")) for i in range(4)))
        outs = [self.chat(2, "buy now", f"b{i}") for i in range(3)]       # not a call for help: usual repeat rule
        self.assertIn("remove", kinds(outs[-1]))


class EarlyHandAndPrivateTest(unittest.TestCase):
    """2026-12-07: hands wait 5 minutes after admission; members' private messages to the
    bot follow the chat rules and are passed on to hosts only when they pass."""

    def setUp(self):
        self.clock = Clock()
        cfg = {k: (v.copy() if isinstance(v, dict) else list(v)) for k, v in CFG.items()}
        cfg["rules"] = dict(cfg["rules"])
        cfg["rules"].update({
            "hand_spam": {"enabled": True, "count": 3, "seconds": 10, "action": "remove"},
            "banned_words": {"enabled": True, "strikes": 3, "action": "remove"},
            "slow_mode": {"enabled": True, "seconds": 30},
            "new_hand_wait": {"enabled": True, "seconds": 300},
            "private_messages": {"enabled": True, "pass_on": True, "seconds": 30},
        })
        self.e = Engine(cfg, clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.on_join(2, "Old Timer")           # here before the bot started
        self.e.set_active(True)
        self.e.on_join(5, "New Person")

    def dm(self, uid, text):
        return self.e.on_chat("p", uid, text, to_everyone=False, to_me=True)

    def test_early_hand_lowered_with_a_kind_note_once(self):
        out = self.e.on_hand(5, True)
        self.assertIn("lower_hand", kinds(out))
        self.assertTrue(any("You just got here" in a.text for a in out if a.kind == "chat_to"))
        self.e.on_hand(5, False)
        self.clock.t += 20
        out = self.e.on_hand(5, True)
        self.assertIn("lower_hand", kinds(out))
        self.assertNotIn("chat_to", kinds(out))          # the note goes once a minute at most

    def test_hand_stays_up_after_five_minutes_and_for_people_already_here(self):
        self.clock.t += 300
        self.assertNotIn("lower_hand", kinds(self.e.on_hand(5, True)))
        self.assertNotIn("lower_hand", kinds(self.e.on_hand(2, True)))

    def test_clean_private_message_passed_on_without_email_or_code(self):
        out = self.dm(2, "Can someone call me? my email is pat@example.com code 123456")
        staff = [a.text for a in out if a.kind == "notify_staff"]
        self.assertEqual(staff, ["Old Timer sent me this privately: Can someone call me? my email is [removed] code [removed]"])
        self.assertIn("passed your message", [a.text for a in out if a.kind == "chat_to"][0])

    def test_private_messages_too_fast_are_not_passed_on(self):
        self.dm(2, "one")
        self.clock.t += 5
        self.assertNotIn("notify_staff", kinds(self.dm(2, "two")))
        self.clock.t += 30
        self.assertIn("notify_staff", kinds(self.dm(2, "three")))

    def test_tier1_in_private_removes_and_is_never_passed_on(self):
        out = self.dm(2, "you zzhate")
        self.assertIn("remove", kinds(out))
        self.assertNotIn("delete_chat", kinds(out))
        self.assertFalse(any("zzhate" in (a.text or "") for a in out))

    def test_tier2_strikes_count_in_private(self):
        self.dm(2, "ass")
        self.clock.t += 31
        self.dm(2, "ass")
        self.clock.t += 31
        self.assertIn("remove", kinds(self.dm(2, "ass")))

    def test_private_slow_flood_removes(self):
        for i in range(2):
            self.assertIn("notify_staff", kinds(self.dm(2, "let me share")))
            self.clock.t += 31
        out = self.dm(2, "let me share")
        self.assertIn("remove", kinds(out))
        self.assertNotIn("sent me this privately", " ".join(a.text or "" for a in out))

    def test_private_flood_removes_but_help_never_does(self):
        self.dm(2, "let me in")
        self.dm(2, "let me in")
        out = self.dm(2, "let me in")
        self.assertIn("remove", kinds(out))
        self.assertNotIn("Old Timer sent me this privately", " ".join(a.text or "" for a in out))
        for _ in range(5):
            out = self.dm(5, "help please")
            self.assertNotIn("remove", kinds(out))


class NewRulesTest(unittest.TestCase):
    """Rules added 2026-11-27: slow mode, links, newly admitted participant wait, text art,
    duplicate names, disruptor-name removal, 3 hand changes, 3 banned-word tries."""

    def setUp(self):
        self.clock = Clock()
        cfg = {k: (v.copy() if isinstance(v, dict) else list(v)) for k, v in CFG.items()}
        cfg["rules"] = dict(cfg["rules"])
        cfg["rules"].update({
            "hand_spam": {"enabled": True, "count": 3, "seconds": 10, "action": "remove"},
            "banned_words": {"enabled": True, "strikes": 3, "action": "remove"},
            "slow_mode": {"enabled": True, "seconds": 30},
            "links": {"enabled": True, "allowed_sites": ["aa.org", "aa-intergroup.org"]},
            "text_art": {"enabled": True, "max_lines": 6, "max_characters": 500},
            "newly_admitted_wait": {"enabled": True, "seconds": 60},
            "duplicate_names": {"enabled": True},
            "name_lists": {"enabled": True, "disruptor_action": "remove"},
        })
        self.e = Engine(cfg, clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.on_join(2, "Old Timer")          # here before the bot started: not newly admitted
        self.e.set_active(True)

    def chat(self, uid, text, msg_id):
        return self.e.on_chat(msg_id, uid, text, to_everyone=True, to_me=False)

    def deleted(self, out):
        return [a.msg_id for a in out if a.kind == "delete_chat"]

    def test_slow_mode_deletes_within_30_seconds_never_removes(self):
        self.assertEqual(self.chat(2, "hi all", "m1"), [])
        self.clock.t += 10
        out = self.chat(2, "how is everyone", "m2")
        self.assertEqual(self.deleted(out), ["m2"])
        self.assertNotIn("remove", kinds(out))
        self.clock.t += 21                       # 31 seconds after the one that got through
        self.assertEqual(self.chat(2, "ok now", "m3"), [])

    def test_slow_mode_skips_hosts(self):
        self.e.on_chat("h1", 1, "welcome", True, False)
        self.assertEqual(self.e.on_chat("h2", 1, "everyone", True, False), [])

    def test_flood_still_removes_with_slow_mode_on(self):
        self.chat(2, "spam", "f1")
        self.chat(2, "spam", "f2")
        out = self.chat(2, "spam", "f3")
        self.assertIn("remove", kinds(out))
        self.assertEqual(sorted(self.deleted(out)), ["f1", "f2", "f3"])

    def test_slow_flood_same_message_each_time_slow_mode_allows(self):
        self.assertEqual(self.chat(2, "buy my stuff", "s1"), [])
        self.clock.t += 31
        self.assertEqual(self.chat(2, "buy my stuff", "s2"), [])
        self.clock.t += 31
        out = self.chat(2, "buy my stuff", "s3")
        self.assertIn("remove", kinds(out))
        self.assertEqual(sorted(self.deleted(out)), ["s1", "s2", "s3"])

    def test_slow_flood_not_for_different_messages_or_spread_out_repeats(self):
        for i, text in enumerate(["hi", "thanks", "hi"]):
            self.assertNotIn("remove", kinds(self.chat(2, text, f"d{i}")))
            self.clock.t += 31
        self.clock.t += 200
        self.assertNotIn("remove", kinds(self.chat(2, "hi", "d9")))

    def test_flood_window_follows_slow_mode(self):
        self.e.cfg["rules"]["slow_mode"]["seconds"] = 60
        self.chat(2, "again", "w1")
        self.clock.t += 40
        self.chat(2, "again", "w2")
        self.clock.t += 15
        self.assertIn("remove", kinds(self.chat(2, "again", "w3")))      # 3 tries within 60 seconds

    def test_email_addresses_allowed_but_not_links_beside_them(self):
        self.assertEqual(self.chat(2, "write me at pat.s+aa@gmail.com anytime", "e1"), [])
        self.clock.t += 31
        self.assertEqual(self.deleted(self.chat(2, "pat@gmail.com or badsite.xyz", "e2")), ["e2"])

    def test_links_deleted_except_allowed_sites(self):
        self.assertEqual(self.deleted(self.chat(2, "go to badsite.xyz now", "l1")), ["l1"])
        self.clock.t += 31
        self.assertEqual(self.deleted(self.chat(2, "http://evil.example.com/x", "l2")), ["l2"])
        self.clock.t += 31
        self.assertEqual(self.chat(2, "the book: https://www.aa.org/the-big-book", "l3"), [])
        self.clock.t += 31
        self.assertEqual(self.chat(2, "aa-intergroup.org has meetings", "l4"), [])
        self.clock.t += 31
        self.assertEqual(self.chat(2, "I feel fine. Thanks.", "l5"), [])

    def test_newly_admitted_waits_a_minute_to_post(self):
        self.e.on_join(5, "New Person")
        self.assertEqual(self.deleted(self.chat(5, "hi", "n1")), ["n1"])
        self.clock.t += 60
        self.assertEqual(self.chat(5, "hi", "n2"), [])

    def test_wait_notes_state_the_real_setting(self):
        self.e.cfg["messages"]["newly_admitted_deleted"] = "Chat opens for you {seconds} seconds after you arrive."
        self.e.cfg["rules"]["newly_admitted_wait"]["seconds"] = 10
        self.e.on_join(6, "Newer Person")
        out = self.chat(6, "hi", "w1")
        self.assertIn("Chat opens for you 10 seconds after you arrive.", [a.text for a in out if a.kind == "chat_to"])

    def test_text_art_deleted(self):
        art = "  ____\n /    \\\n|  ()  |\n \\____/\n   ||\n   ||\n  _||_"
        self.assertEqual(self.deleted(self.chat(2, art, "a1")), ["a1"])
        self.clock.t += 31
        self.assertEqual(self.deleted(self.chat(2, "8====D", "a2")), ["a2"])
        self.clock.t += 31
        self.assertEqual(self.deleted(self.chat(2, "#$%^&*()!@#$%^&*()_+{}|", "a3")), ["a3"])
        self.clock.t += 31
        self.assertEqual(self.chat(2, "Happy birthday!!! 🎂🎉🙏🙏🙏", "a4"), [])
        self.clock.t += 31
        self.assertEqual(self.chat(2, "Thanks for sharing :) 24 hours", "a5"), [])

    def test_three_banned_word_tries_removes(self):
        self.assertNotIn("remove", kinds(self.chat(2, "ass", "b1")))
        self.assertNotIn("remove", kinds(self.chat(2, "ass", "b2")))
        self.assertIn("remove", kinds(self.chat(2, "you ass", "b3")))

    def test_three_raises_in_10_seconds_removes(self):
        self.assertEqual(self.e.on_hand(2, raised=True), [])
        self.assertEqual(self.e.on_hand(2, raised=False), [])
        self.assertEqual(self.e.on_hand(2, raised=True), [])
        self.assertEqual(self.e.on_hand(2, raised=False), [])
        self.assertIn("remove", kinds(self.e.on_hand(2, raised=True)))

    def test_repeated_signals_from_one_raise_dont_count(self):
        for _ in range(5):                       # Zoom sending the same raise again and again
            self.assertEqual(self.e.on_hand(2, raised=True), [])
        self.assertEqual(self.e.on_hand(2, raised=False), [])
        self.assertEqual(self.e.on_hand(2, raised=True), [])    # only the second real raise

    def test_duplicate_names_get_the_next_number(self):
        out = self.e.on_waiting_room(30, "old timer")
        self.assertIn(("rename_waiting", "old timer 1"), [(a.kind, a.text) for a in out])
        out = self.e.on_waiting_room(31, "Old Timer")
        self.assertIn(("rename_waiting", "Old Timer 2"), [(a.kind, a.text) for a in out])
        self.assertEqual([a for a in self.e.on_waiting_room(32, "Sam") if a.kind == "rename_waiting"], [])

    def test_duplicate_of_a_host_name_is_renamed(self):
        out = self.e.on_waiting_room(33, "Host Hannah")
        self.assertIn(("rename_waiting", "Host Hannah 1"), [(a.kind, a.text) for a in out])

    def test_disruptor_list_name_removed_from_waiting_room(self):
        out = self.e.on_waiting_room(40, "Zoom Support Team")
        self.assertIn(("remove", 40), [(a.kind, a.user_id) for a in out])
        self.assertEqual([a for a in self.e.tick() if a.kind == "admit"], [])

    def test_picture_change_removes_after_grace(self):
        self.e.cfg["rules"]["picture_watch"] = {"enabled": True, "quiet_seconds": 10, "action": "remove", "grace_seconds": 15}
        self.e.on_join(60, "Pat")
        self.assertEqual(self.e.on_picture_change(60), [])          # loading as they come in
        self.clock.t += 20
        self.assertIn(("remove", 60), [(a.kind, a.user_id) for a in self.e.on_picture_change(60)])
    def test_deletions_tell_hosts_and_person_once(self):
        self.e.cfg["messages"]["slow_mode_deleted"] = "Chat is limited to one message every 30 seconds."
        self.chat(2, "hi", "d1")
        out = self.chat(2, "hello again", "d2")
        staff = [a.text for a in out if a.kind == "notify_staff"]
        self.assertEqual(staff, ["Deleted a message from Old Timer: slow mode (posting too fast)."])
        self.assertIn(("chat_to", 2, "Chat is limited to one message every 30 seconds."), [(a.kind, a.user_id, a.text) for a in out])
        out = self.chat(2, "and again", "d3")                     # within 30 s: deleted, no new notes
        self.assertEqual(kinds(out), ["delete_chat"])


if __name__ == "__main__":
    unittest.main()


class SlowdownTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        cfg = {k: (v.copy() if isinstance(v, dict) else list(v)) for k, v in CFG.items()}
        cfg["rules"] = dict(cfg["rules"])
        cfg["rules"].update({
            "banned_words": {"enabled": True, "strikes": 3, "action": "remove"},
            "slow_mode": {"enabled": True, "seconds": 2},
            "auto_slowdown": {"enabled": True, "people": 2, "seconds": 60, "busy_messages": 20,
                              "busy_people": 6, "busy_seconds": 30,
                              "stage1_quiet_minutes": 5, "stage2_quiet_minutes": 10},
        })
        cfg["stages"] = {"stage1": {"slow_mode": {"seconds": 30}},
                         "stage2": {"slow_mode": {"seconds": 60}, "banned_words": {"strikes": 2}}}
        self.e = Engine(cfg, clock=self.clock)
        self.e.on_join(1, "Host Hannah", staff=True)
        self.e.set_active(True)
        for uid in range(2, 12):
            self.e.on_join(uid, f"Member {uid}")

    def chat(self, uid, text, msg_id):
        return self.e.on_chat(msg_id, uid, text, to_everyone=True, to_me=False)

    def test_starts_standard_and_one_person_alone_does_not_step_up(self):
        self.assertEqual(self.e.stage, 0)
        self.chat(2, "ass", "a1")
        self.assertEqual(self.e.stage, 0)

    def test_two_people_breaking_rules_steps_up_then_again(self):
        self.chat(2, "ass", "a1")
        out = self.chat(3, "go away", "a2")
        self.assertEqual(self.e.stage, 1)
        self.assertTrue(any(a.kind == "chat_all" and "30 seconds" in a.text for a in out))
        self.assertTrue(any(a.kind == "notify_staff" for a in out))
        self.assertEqual(self.e.rule("slow_mode")["seconds"], 30)
        self.clock.t += 5
        self.chat(4, "go away", "a3")
        out = self.chat(5, "ass", "a4")
        self.assertEqual(self.e.stage, 2)
        self.assertTrue(any(a.kind == "chat_all" and "60 seconds" in a.text for a in out))
        self.assertEqual(self.e.rule("banned_words")["strikes"], 2)

    def test_slow_mode_deletions_are_not_trouble(self):
        self.chat(2, "hi", "s1")
        self.chat(2, "hello", "s2")
        self.chat(3, "hi", "s3")
        self.chat(3, "hello", "s4")
        self.assertEqual(self.e.stage, 0)

    def test_busy_chat_steps_up(self):
        n = 0
        for _ in range(4):
            for uid in range(2, 8):
                n += 1
                self.chat(uid, f"congrats {n}", f"b{n}")
            self.clock.t += 3
        self.assertEqual(self.e.stage, 1)

    def test_back_to_standard_after_quiet_minutes(self):
        self.chat(2, "ass", "a1")
        self.chat(3, "ass", "a2")
        self.clock.t += 4 * 60
        self.e.tick()
        self.assertEqual(self.e.stage, 1)
        self.clock.t += 61
        out = self.e.tick()
        self.assertEqual(self.e.stage, 0)
        self.assertTrue(any(a.kind == "chat_all" and "back to normal" in a.text for a in out))

    def test_stage2_needs_ten_quiet_minutes(self):
        for i, uid in enumerate((2, 3, 4, 5)):
            self.chat(uid, "ass", f"a{i}")
        self.assertEqual(self.e.stage, 2)
        self.clock.t += 6 * 60
        self.e.tick()
        self.assertEqual(self.e.stage, 2)
        self.clock.t += 4 * 60 + 1
        self.e.tick()
        self.assertEqual(self.e.stage, 0)

    def host(self, text):
        return self.e.on_chat("h", 1, text, to_everyone=False, to_me=True)

    def test_chat_reset_is_standard_with_automatic_on(self):
        self.chat(2, "ass", "a1")
        self.chat(3, "ass", "a2")
        self.assertEqual(self.e.stage, 1)
        out = self.host("Chat reset")
        self.assertEqual(self.e.stage, 0)
        self.assertTrue(any(a.kind == "chat_all" for a in out))
        self.assertTrue(any(a.kind == "chat_to" and a.user_id == 1 for a in out))
        self.chat(4, "ass", "a3")
        self.assertEqual(self.e.stage, 0)          # old trouble was cleared: one person isn't enough
        self.chat(5, "ass", "a4")
        self.assertEqual(self.e.stage, 1)          # new trouble starts it again

    def test_other_words_get_the_command_list(self):
        out = self.host("slow off")
        self.assertEqual(self.e.stage, 0)
        self.assertTrue(any(a.kind == "chat_to" and "chat reset" in a.text for a in out))

    def test_host_can_pick_a_stage_and_it_holds(self):
        self.host("slow 2")
        self.assertEqual(self.e.stage, 2)
        self.clock.t += 20 * 60
        self.e.tick()
        self.assertEqual(self.e.stage, 2)
        self.host("chat reset")
        self.assertEqual(self.e.stage, 0)

    def test_members_cannot_give_commands(self):
        out = self.e.on_chat("m", 2, "chat reset", to_everyone=False, to_me=True)
        self.assertEqual([a.kind for a in out if a.kind not in ("notify_staff", "chat_to")], [])   # only passed on
