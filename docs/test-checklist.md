# Safety Helper: test checklist

For a practice meeting, never a real one. Testers play members, disruptors, servants, hosts and Anchors, and check what really happens against what should happen. Check each box as you go, and write down anything that surprised you, especially anything that should have happened and didn't. Lines that say FAILED in the action log are things to fix.

If you get removed, just rejoin. Nothing is recorded: the helper keeps times and actions only, never names or chat.

## Before you start (the person running the test)

1. Use a practice meeting with the waiting room on. In the Zoom web settings, allow deleting chat messages, renaming in the waiting room, and (for the no re-admit test) "allow removed participants to rejoin".
Expect: the settings are saved before anyone joins.

2. Set up the test settings in config.toml: languages = ["en", "es"]; slow_mode seconds = 2 (so testers aren't slowed by accident); remove_list = ["Remove Test"]; [team] summary_minutes = 5; your Anchor's screen name in anchors; the practice team chat in [telegram], with [telegram.servants] left empty; at least one servant tester made a Telegram admin of the group; [verification] enabled with any test link as form_url.
Expect: the settings builder page or a careful edit; keep a copy of your real settings.

3. Run the self-check.
Expect: every line says OK or NOTE. Fix any PROBLEM first.

4. Hand out roles: one Anchor (signed in, approved the app), one host, one or two co-hosts, two or more members (one on a phone, joined as a guest), and servants in the team chat. One person can hold more than one role.
Expect: everyone knows their role and has the meeting ID and passcode.

## Starting up and speaking up

5. Start the helper.
Expect: the team chat gets "Safety Helper is in the meeting and waiting to be made co-host." It does nothing in the meeting yet.

6. Host: make the helper co-host.
Expect: hosts and co-hosts get a private note, "Safety bot is co-host and running."

7. Servant: send /status in the team chat. Host: send "status" to the helper by private Zoom chat.
Expect: both get a reply: running as co-host, how many are in the meeting and waiting, the chat stage, whether an Anchor is here, and the lanes.

8. Host: take co-host away from the helper.
Expect: everyone in the meeting sees "Safety bot is no longer co-host and has stopped..." in English and Spanish (if members are allowed to chat to everyone), and the team chat gets it too. Then make it co-host again.

9. Stop the helper on its computer (Control-C), then start it again.
Expect: the team chat gets "Safety Helper left the meeting: it was stopped on its computer." Then the start-up message again.

## At the door (waiting room)

10. Member: join and wait.
Expect: admitted about 10 seconds later, one person at a time. Hosts get a note with the time. About 10 seconds after you're in, a private welcome in English and Spanish.

11. Member: join as "Zoom User" or "iPhone".
Expect: renamed "Zoom User 1" (or the next number). You get a private note on how to ask a co-host for a name change. Hosts are told.

12. Member: join with the same name as someone already in the meeting.
Expect: renamed with a number in the waiting room, like "Pat S 1". Hosts are told.

13. Member: get removed (for example by hand spam, in the Hands section), then rejoin with the same name.
Expect: you wait in the waiting room. Hosts get "was removed earlier this meeting... a host decides." The helper doesn't admit you.

14. Member: join as "Zoom Support". Then, separately, join as "Remove Test".
Expect: removed from the waiting room each time. Hosts get a note with the name. The team chat gets an incident draft with the time and no name.

## Chat

15. Member: post to everyone in your first minute.
Expect: deleted. You get a short private note (in both languages). Hosts get a note naming you and the reason.

16. Member: after that minute, post twice within 2 seconds.
Expect: the second message is deleted.

17. Member: post a link to any site. Then a link to aa.org. Then an email address.
Expect: the first is deleted. The aa.org link and the email address stay.

18. Member: post a message over 500 characters, or more than 6 lines, or text art made of symbols.
Expect: deleted.

19. Member: post a tier 2 word (swearing) three times.
Expect: each one deleted. The third time, you're removed. Hosts are told. The team chat gets an incident draft.

20. Member (rejoin first): post a tier 1 word once (a made-up test word added to tier 1 for the test).
Expect: deleted and removed on the first try. Hosts are told it was tier 1.

21. Member: post the same message 3 times within 30 seconds (or the count in your settings).
Expect: every copy deleted and you're removed.

22. Member: post the same message, then post it again each time slow mode lets it through (about every 30 seconds), 3 times in all.
Expect: on the third, every copy is deleted and you're removed. Three different messages, or the same one spread minutes apart, are fine.

23. Member (rejoin first): post "help me" 5 times, quickly.
Expect: you're never removed. Messages faster than slow mode allows are deleted. The hosts get one private note that you may need someone.

24. Host or co-host: post anything, including a banned word or a link.
Expect: nothing happens. Hosts and co-hosts are never affected.

## Automatic slow-down

25. Two different members: each break a chat rule (a banned word or a link) within one minute.
Expect: everyone sees "Chat is slowed down for a few minutes..." (both languages). Hosts get a note saying why.

26. Host: send the helper "slow 2" privately. Then "chat reset".
Expect: stage 2 message to everyone, then "Chat is back to normal". Each time, the host gets a reply.

27. Servant: send /slow1 in the team chat, then /chatreset.
Expect: the same changes in the meeting, and a "Done" reply in the team chat.

28. Wait 5 minutes in stage 1 with no trouble.
Expect: back to normal on its own.

29. Servant: send /chatclose in the team chat. Member: post twice within a minute.
Expect: the "chat closed due to disruption" notice to everyone; the team chat says who closed it; hosts are told to keep Zoom's chat on Everyone. The member's first message stays, the second is deleted with a private note. A private message from the member to a host still goes through.

30. Host: in Zoom, set "Participants can chat with" to "Host and co-hosts".
Expect: within about 30 seconds the hosts are asked to set it back to Everyone, and the team chat is told. (This also tests whether Zoom tells the helper: if nothing happens, note it.)

31. Servant: send /chatopen. Then /status.
Expect: "opened chat again" in the team chat; members can post normally; /status says chat is open.

## Hands

32. Member: raise and lower your hand 3 times within 10 seconds.
Expect: removed. Hosts are told.

33. Member: get admitted, then raise your hand within 5 minutes. Lower it and raise it again. Then wait until 5 minutes after you were admitted and raise it once more.
Expect: the helper lowers the early hands, and the member gets the "You just got here" note once. After 5 minutes the hand stays up.

34. Member: send the helper a private message, like "Can someone help me with my audio?" Then send another right away.
Expect: hosts and co-hosts get "NAME sent me this privately: ..." and the member gets "I passed your message to the hosts and co-hosts." The second one, too soon, isn't passed on.

35. Member: send the helper the same private message 3 times in a row, like "let me talk". Separately, another member sends "help" privately 3 times.
Expect: the first member is removed, and the hosts are told none of it was passed on. The "help" member is never removed.

36. Member: send the helper a private message with a tier 1 word.
Expect: the member is removed on the first try, and the message is never passed on.

## Anchors

37. Anchor: post the same message 5 times, post a banned word, and raise your hand 4 times quickly.
Expect: nothing happens. Anchors are never touched by the rules.

38. Anchor: leave the meeting (with no other Anchor present).
Expect: hosts and the team chat get "The Anchor left the meeting... Zoom may take me out too." Write down what Zoom does next: does the helper stay or leave? If it leaves, the team chat should say so.

39. With a second Anchor approved: only the second Anchor in the meeting, start the helper.
Expect: the first try fails, the action log says "trying the next Anchor slot", then it joins with "Anchor slot 2".

## Handoff and always-on (needs [anchor_slots] with two approved Anchors)

40. Servant: send /anchor in the team chat.
Expect: which Anchor the helper is in through, which Anchors are in the meeting, and the saved approvals.

41. Make the helper host. The second Anchor joins, signed in. Servant: send /handoff and the second Anchor's name.
Expect: host moves to the second Anchor. Everyone sees "switching over... back in about 2 minutes". The helper leaves and rejoins. The team chat asks the second Anchor to make it host.

42. Second Anchor: admit the helper if it's in the waiting room, and make it host.
Expect: the team chat says "Handoff done". The watch list, lanes and chat stage are the same as before. Then the first Anchor leaves, and the helper stays.

43. Servant: send /handoff for an Anchor who isn't in the meeting.
Expect: "isn't in the meeting... join first". Nothing changes.

44. End the meeting for everyone, wait, then start it again with an Anchor in it.
Expect: the team chat says the helper is out of the meeting. /status says it's trying again. It rejoins on its own within about a minute of the meeting starting (or right away with /join).

## Host safety net (host_mode = "pass")

45. Host: make the helper host (Make Host), with a human co-host present.
Expect: within seconds, the helper passes host to a human co-host (an Anchor or listed servant first). The team chat says who.

46. With no human co-host present: make the helper host.
Expect: the team chat and hosts get "I'm the host and there's no human co-host..." and a reminder every 5 minutes. When someone claims host with the host key, the reminders stop.

## Co-host on request (claim_host = true, host_mode = "keep")

47. Start the helper with claim_host on and the host key in .env, before any host is in the meeting.
Expect: the action log says "claimed host with the host key", and the participant list shows the helper as host. If it says FAILED, write down the number. (With a host already present, it doesn't try: the team chat asks for "Make Host" instead.)

48. Servant, in the meeting: send /cohost in the team chat with no name. Then send /cohost and your exact Zoom screen name.
Expect: the first asks "Which Zoom screen name is yours?" The second makes you co-host: "Done. You're co-host." The team chat gets a one-line record.

49. Servant: send /cohost while not in the meeting.
Expect: "I don't see you in the meeting..." Nothing changes.

50. A second device joins with the same name as a servant (it gets renamed "Name 1"). Then that servant sends /cohost and their name.
Expect: refused. The servant is told someone has a name like theirs. Hosts and the team chat get an alert.

51. Servant: send /status to the helper in a private Telegram message, not the group. Then a second servant sends /in and the first servant's Zoom name in the group.
Expect: the private message gets "I only take commands in the team group chat." The second servant is told someone already said they're that name.

52. Servant who isn't a group admin: send /add_chat chat_x "x". Then a group admin sends the same, and the first servant sends /chat_x.
Expect: the first is refused ("Only the team group's admins..."). The admin's is saved. Anyone can post it.

53. Servant: send /cohost with a lane, like /cohost chat (your own name in front is fine too: /cohost Pat S chat). Then /out.
Expect: made co-host and given that lane in one step. If lane_in_screen_name is on, your screen name becomes "Pat S - chat", and goes back to "Pat S" after /out. (This needs the helper to be host; note whether Zoom allows the rename.)

54. Co-host A: send the helper "override cohost" and a guest's name. Within 2 minutes, co-host B sends the same.
Expect: the guest becomes co-host. Hosts and the team chat are told.

55. Co-host A sends the override twice; or B waits more than 2 minutes.
Expect: nothing happens either way.

## Lanes and arrivals

56. Listed servant: join the meeting.
Expect: the team chat gets "NAME is in the meeting."

57. Servants: /in, /take wr, /take chat, /lanes, /pass, /break, /back, /out.
Expect: a team chat line for each, and /lanes shows who has what and which lanes are OPEN.

58. Servant holding a lane: leave the meeting.
Expect: the team chat gets "NAME dropped out of the meeting... Uncovered now: LANE."

## Watch flags

59. Host: send the helper "watch" and a member's name. Servant: send /watch and another name in the team chat.
Expect: each gets a reply saying who's being watched.

60. Watched member: ask a host to rename you, raise your hand, leave, then rejoin.
Expect: hosts get a note for each, with names. The team chat gets "A watched person..." with no name. On rejoin, the alert says they're in the waiting room.

61. Host: "watching", then "unwatch" and the name.
Expect: the list, then confirmation. No more alerts for that person.

## Attendance verification

62. Host: send the helper "verify open".
Expect: everyone sees the verification-open message in both languages. The team chat is told.

63. Member: privately message the helper "verify". Another member: privately message it "hello".
Expect: the first gets the form link. The second gets no reply.

64. Host: "verify close". Then a member privately sends "verify".
Expect: everyone sees "closed". The team chat gets a count of links sent. The late member gets the "first 15 minutes" note.

65. If starts = "hourly": be in the meeting at the top of an hour.
Expect: the window opens on the hour and closes 15 minutes later on its own.

## Email verification (mode = "email", [email] set up, the meeting's start a few minutes away)

66. At the meeting start, read the chat.
Expect: everyone sees "verification is open... send me your email address".

67. Member: privately send the helper your email address.
Expect: a reply to check your email (and spam). The email has a 6-number code and names no meeting or group.

68. Member: paste a wrong code, then the right one. Answer "yes" to being remembered.
Expect: "doesn't match", then "confirmed... remembered for 14 days?", then "Done".

69. Another member: send an address but never paste the code.
Expect: a reminder at minute 40. No verification at minute 50.

70. Stay until minute 50.
Expect: the verification email arrives, with your screen name, the date and times. The team chat gets counts only, no addresses.

71. A member who confirmed: leave and rejoin before minute 50 (you'll be "Name 1").
Expect: still gets the verification.

72. Next meeting, the remembered member sends the same address.
Expect: no code needed; the verification arrives at minute 50.

73. Reply STOP to a code email, then ask again from that address in a later meeting (wait a few minutes for the helper to read the reply).
Expect: "I can't send email to that address."

74. Check the sending mailbox's Sent folder and inbox a few minutes after.
Expect: the helper's sent copies and the STOP reply are gone. Nothing else in the mailbox was touched.

## Chat drops (needs a [[chat_drops]] entry set a few minutes ahead)

75. Wait for a scheduled drop time while the helper is co-host.
Expect: the drop's messages appear in chat to everyone, one per second, English then Spanish. Not posted twice.

76. Servant: send /post ?, then /post and a drop's name. Host: send the helper "post" and a name privately.
Expect: the names, then the drop posted right away each time.

77. Servant: send /add_chat chat_test "This is a test drop. Next meeting: {next_meeting}." none. Then send /chat_test.
Expect: the helper replies "Saved /chat_test" and shows the text with the next meeting's time filled in. /chat_test posts it to everyone. /post ? lists it.

78. Servant: send /add_chat chat_test2 "Drop two." followed by a time 2 minutes from now, like 19:32. Then stop and restart the helper before that time.
Expect: the drop is still there after the restart, and posts once at that time. Then send /remove_chat chat_test and /remove_chat chat_test2; /post ? no longer lists them.

## Lists from the team chat

79. Servant: send /remove_list_add List Test 2, then /lists and /list_check list test 2. Member: join as "listtest2".
Expect: the helper says it's added, /lists gives counts only (no names), and the check says it's on the remove list. The member is removed from the waiting room, since spacing and case don't matter, and the hosts are told privately.

80. Servant: send /remove_list_delete List Test 2. Member: join as "List Test 2" again.
Expect: the name is no longer on the list, and the member is admitted as usual.

## Records and privacy

81. Wait for the handoff summary (every 5 minutes with the test settings).
Expect: counts only, no participants' names, plus the lane board.

82. Servant: send /report in the team chat.
Expect: this month's counts, no names.

83. Read logs/actions.log.
Expect: times and actions only. No names, no chat. Note any FAILED lines.

84. Scroll the whole team chat.
Expect: no participant's name anywhere, only servants' own names (unless names_in_team_chat was turned on).

85. In the team chat's member list, look at the helper.
Expect: it says the bot has no access to messages, and it isn't an admin.

## WhatsApp (only if it's set up)

86. Servant on the WhatsApp servant list: send "status" (no slash) to the helper's number.
Expect: the same status reply as in Telegram.

87. Trigger any alert (for example joining as "Remove Test").
Expect: each number in team_numbers gets it on WhatsApp.

## Afterwards

88. Put your real settings back: slow_mode seconds, test names out of the lists, summary_minutes, and verification.
Expect: run the self-check again; everything OK.
