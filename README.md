# Safety Helper

An open-source co-host for open Zoom meetings that get bombed. Built for recovery meetings, where anyone must be able to walk in, and useful for any open meeting.

It joins a Zoom meeting as an extra participant, waits until a host makes it co-host, and then helps the people keeping the meeting safe. It does a few repetitive jobs at the door and in the chat. It does not replace anyone in the room.

**No AI.** It follows fixed rules that your group writes in its settings file. It doesn't use artificial intelligence, doesn't learn or guess, and sends nothing from the meeting to any AI service.

Contact: safetyhelperproject@gmail.com, or open an issue at https://github.com/SafetyHelperProject/safety-helper

Shared freely, as is: a finished model for groups to copy ("fork") and adapt, with no support or updates promised.

**Status, 2026-12-07:** the waiting-room and chat rules were tested live in practice meetings from 2026-11-27 to 2026-12-04, with people trying to break it. The team features (Telegram, WhatsApp, co-host on request, lanes, watch flags, chat posts, verification) and the newest rules (early hands, private messages to the bot, the slow chat flood) are covered by the automated tests (165 pass) but haven't been tried in a live meeting. Test everything in a practice meeting before relying on it, and run the self-check first.

## What it does

Every rule below can be turned on or off, and its numbers changed, in the settings file (`config.example.toml`). Nothing happens until a host makes the bot co-host.

At the door (waiting room):

- **Admits people one at a time,** in the order they arrived. Each person waits at least 10 seconds, and admits are at least 10 seconds apart, so a person watching the waiting room can look at each name and picture first.
- **Never admits a name on the group's lists** or anyone a host sent back to the waiting room. Those wait for a person.
- **Remove list:** an exact name match is removed from the waiting room, and the hosts are told by private chat. The team adds names from the team chat while the bot runs (/remove_list_add NAME), and they're stored only as fingerprints, so nobody can read the list off the server.
- **Disruptor names list:** a name containing a listed word (for example "zoom support") is removed from the waiting room, and the hosts are told.
- **Duplicate names** are renamed with a number ("Pat S" becomes "Pat S 1"), and the hosts are told.
- **Generic names** ("Zoom User", "iPhone", "iPad") are numbered, and the person gets a private note: to change their screen name, send a private chat message to a co-host. The bot never renames people on request.
- **A private welcome** goes to each person 10 seconds after they're admitted: "Welcome to the meeting. If you have questions, please ask the host."
- **Every admit** sends the hosts a private note with the time.
- **No re-admitting** someone the bot removed this meeting, even if Zoom's rejoin setting would let them back. They wait for a host (or can be set to be removed again).

In the meeting:

- **Chat flood:** after the word tiers are checked, the same message from one person counts as a flood two ways. Fast: tried 3 times within one slow-mode period (30 seconds, longer in the slow-down stages), including tries slow mode deleted. Slow: posted 3 times in a row, each time slow mode allowed, which slow mode alone never stops. Every copy is deleted and the person is removed. Private messages to the bot follow the same two rules. The exception is a call for help: a repeated message with "help" (or "ayuda") and no listed words is never removed for repeating, because the person may be in crisis. Slow mode still applies, and the hosts are asked to reach out privately.
- **Hand spam:** raising a hand 3 times in 10 seconds removes the person.
- **New hands wait 5 minutes.** A hand raised in the first 5 minutes after being admitted is lowered, and the person gets a kind private note: listen for the topic and the discussion first, and if they're in distress or need help right away, message a co-host. After 5 minutes, hands stay up.
- **Private messages to the bot** follow the same word tiers as chat to everyone. The same message repeated (3 times in 30 seconds) removes the person, except a call for help. A message that passes is passed on to the hosts and co-hosts privately, at most one per person every 30 seconds, with email addresses and 6-number codes taken out. Messages that break a rule are never passed on. Verification requests are answered first and never passed on.
- **Word tiers:** the message is always deleted. **Tier 1** (slurs, hate, threats): the person is removed on the first try. **Tier 2** (swearing): removed on the third tier 2 try. A tier 1 word after tier 2 words is still tier 1. Each group fills in its own lists.

Chat rules that only delete the message, never remove anyone:

- **Slow chat:** one message per person every so many seconds (30 in the sample settings).
- **Chat closed:** /chatclose in the team chat, or "chat close" by private chat from a host, posts the "chat closed due to disruption" notice and lets each person post only once every few minutes (5 in the sample settings). Zoom's own chat stays on "Everyone", so members can always message hosts and co-hosts privately for phone numbers and help. If a host sets Zoom's chat to hosts only, the helper closes chat its own way and asks them to set it back. /chatopen opens it again, and the team chat gets a reminder if chat stays closed 15 minutes.
- **Newly admitted:** someone just admitted can't post to everyone for 60 seconds.
- **Links:** deleted unless they go to an allowed site (aa.org and aa-intergroup.org in the sample settings; each group sets its own). Email addresses are allowed.
- **Text art:** pictures made of keyboard characters, or very long messages, are deleted.

Automatic slow-down:

- **Standard** at the start. **Stage 1** begins when 2 different people break chat rules within 60 seconds, or the chat gets very busy (20 messages from 6 or more people in 30 seconds). More trouble moves it to **stage 2**, which is slower and removes on the second banned word. It goes back to standard after 5 quiet minutes (stage 1) or 10 (stage 2). Each change posts a message to everyone.
- **Host commands,** by private chat to the bot, only these three: "chat reset" (back to standard), "slow 1", and "slow 2" (held until "chat reset").

Whenever a message is deleted, the hosts get a private note with the name and the reason, and the sender gets a short note, such as "Decorum tool is running." Hosts and co-hosts are never affected by the chat rules. The bot only sees chat sent to everyone, never private messages between other people.

Host commands by private Zoom chat to the bot (hosts and co-hosts only; members' private messages are ignored, except verification requests):

- "chat reset", "slow 1", "slow 2": the chat slow-down, as above.
- "status": what the bot is doing right now.
- "watch NAME", "unwatch NAME", "watching": watch flags (below).
- "override cohost NAME": two co-hosts agree to make a guest co-host (below).
- "verify open", "verify close": the attendance verification window by hand.

## With the team (optional)

The bot can work as one member of the facilitation team. Each of these can be turned on or off in the settings.

- **It speaks up when it stops.** If it loses co-host, it tells everyone in the meeting and the team chat: "Safety bot is no longer co-host and has stopped. Hosts are on their own until it's made co-host again." If the program stops or crashes, it tells the team chat. Nobody should think it's working when it isn't.
- **It never leaves a meeting with only itself as host.** If Zoom makes it host, it passes host to a human co-host (an Anchor or listed servant first). If there's no human co-host, it alerts the team, and reminds every 5 minutes. A group can choose to let it keep host instead, which co-host on request needs.
- **Anchors.** The trusted servants the bot stays in the meeting through (Zoom requires one of them present). The bot never removes an Anchor or deletes their chat, and tells the team when the last Anchor leaves. Several Anchors can each approve the app; the bot uses whichever one is in the meeting. An Anchor is recognized by the exact screen name in the settings (capital letters don't matter). A name that is only close to it ("Pat.S", "PatS", "Pat S - chat") gets no special treatment, the hosts are told when one joins, and one in the waiting room is never auto-admitted: a host decides (turn off with `hold_trusted_names = false` under `[team]`). The same hold applies to listed servants' names. Anchors who are users on the Zoom account skip the waiting room, so this only slows servants who aren't.
- **Anchor handoff through the day.** /handoff NAME in the team chat. The new Anchor joins first, signed in. If the bot is host, it passes host to the new Anchor, tells the meeting it's switching over, leaves, and rejoins through the new Anchor's approval (about 2 minutes). The new Anchor admits it if needed and makes it host again (Zoom doesn't allow claiming host with the key while someone is host). It keeps its memory of the meeting across the switch: watch flags, removals, lanes and the chat stage. When it's running again it says "Handoff done", and only then does the previous Anchor leave. If it isn't back in 5 minutes, it alerts the team.
- **Always on.** The program keeps running between meetings. When it isn't in the meeting, it keeps trying to get in (through each Anchor's approval in turn) and the team chat keeps working: /status says where it is, /join tries right away, /anchor shows which Anchor it's in through. When it's taken out of a meeting, it tells the team.
- **Co-host on request.** A servant types /cohost in the team chat. By default the team group itself is the vetting: anyone in it can give commands there, and the bot turns away commands sent to it privately. The first time in a meeting, each person says their Zoom name (/cohost Pat S - OH chat). The bot keeps that pairing in memory only and forgets it when the meeting ends, so no list of servants is stored on the server. Two people can't claim the same name. A group that wants a fixed list can still use [telegram.servants] (account number = exact Zoom name), and then each servant can only make themselves co-host. If someone else in the meeting or waiting room has a look-alike name ("Pat S 1"), it refuses and alerts the hosts: a doppelganger is a warning sign. Only works when the bot is host. A lane can go with it: /cohost chat makes them co-host and gives them the chat lane in one step. With `lane_in_screen_name` on, the bot also renames them to show their lanes ("Pat S - chat") and back when they pass the lane or sign off.
- **Guest co-host by two co-hosts.** For a guest who isn't on the servant list: one co-host sends the bot "override cohost NAME", and a different co-host (a listed servant) sends the same within 2 minutes.
- **The lane board.** Servants check in and out, take and pass lanes (waiting room, chat, video...), and step away for a break. /lanes shows who has what. If a servant holding a lane drops out of the meeting, the team is told the lane is uncovered.
- **Watch flags, for one meeting.** A host or servant flags a name. The bot alerts when that person renames, raises a hand, leaves, or comes back to the waiting room. Flags are forgotten when the bot stops.
- **Incident drafts.** After every removal, a draft goes to the team chat with the time and the rule, for a servant to complete in the group's log.
- **Handoff summary.** Every hour (adjustable), counts with no names: admitted, removed, deleted, slow-down changes, plus who has which lane.
- **Arrival alerts.** "Sam S is in the meeting" when a listed servant arrives.
- **Attendance verification.** Two ways. Link mode: during the window, a member who privately messages the bot "verify" gets the group's form link. Email mode: the bot itself confirms attendance. In the first 10 minutes, a member privately messages it their email address; the bot emails a code with neutral wording (no meeting or group named), and the member pastes the code back in the chat, which proves they own the address and are in the meeting. So nobody can send verifications to someone else's address, and a reply of STOP blocks an address for good. At minute 50, everyone confirmed and still present (or back under the same name, or the same name with a number) is emailed the verification, and every address is forgotten. A member can ask to be remembered for 2 weeks to skip the code; remembered and blocked addresses are kept only as keyed fingerprints that expire on schedule.
- **Chat drops.** Scripted messages (opening chats, readings, remaining chats) posted to everyone on a schedule: minutes past every hour, or set times on set days. One copy of the text lives in the settings, so it can't go missing or disagree with itself. /post ? lists the names; /post NAME posts one now. The team can also add one from the team chat while the bot runs: /add_chat chat_big_book "If you'd like a Big Book, fill out the form on our website." none. The name is lowercase with underscores, and it becomes its own command, so /chat_big_book posts it. The time at the end can be :15 (15 past every hour), 19:30 (each day), +15 (15 minutes after each meeting starts), or none. {next_meeting} in the text becomes the next meeting's start time, so "Verification is closed for this meeting. The next chance starts at {next_meeting} US Eastern time." set to +15 always names the right meeting. /remove_chat NAME takes one away. Added drops are kept in logs/chat-drops.json, so they survive a restart.
- **More than one language.** Every message to members can go out in several languages (Spanish is included).
- **Monthly report.** Counts from the action log, by month, with no names: /report in the team chat, or `python3 -m safetybot.report 2026-12`.

Team chat commands (Telegram, or WhatsApp with or without the slash): /cohost [LANE], /in [lane], /out, /take LANE, /pass [LANE], /break, /back, /lanes, /status, /watch NAME, /unwatch NAME, /watching, /chatclose, /chatopen, /chatreset, /slow1, /slow2, /report [YYYY-MM], /anchor, /handoff ANCHOR, /join, /post NAME (or /post ? for the names), /add_chat NAME TEXT [TIME], /remove_chat NAME, /remove_list_add NAME, /remove_list_delete NAME, /lists, /list_check NAME, /help. Anyone in the team group can use them, except /add_chat and /remove_chat, which only the group's Telegram admins can use: making someone a group admin in Telegram is how they get it, and nothing about it is stored on the server. Anyone with access to the server can edit everything directly: the settings file (word tiers and the rest), `python3 -m safetybot.namelists` for the remove list, and `python3 -m safetybot.chatdrops` for chat posts. WhatsApp has no groups for bots, so WhatsApp commands still need the phone number on [whatsapp.servants].

## Condition of use: no renaming themselves

Participants can't rename themselves while the Safety Helper runs. The name lists only work if a name can't change after it gets in. When the bot becomes co-host it turns "rename themselves" off, and if anyone turns it back on, it turns it off again and tells the hosts. Hosts and co-hosts can still rename people, and the bot tells newcomers with a generic name to ask a co-host. Turn it off in your Zoom meeting settings too, so it's off before the bot arrives.

## What it doesn't do (people keep these)

It doesn't judge pictures, video, or behavior. It doesn't make removal decisions beyond the rules above, lock the meeting, or handle captions or breakout rooms. It only makes someone co-host through the checks above. Zoom doesn't reliably tell a bot about profile picture or video background changes, so a person watching video has to catch those. (A picture-change rule exists in the settings but must stay off: in testing it removed people who had changed nothing.) If the bot stops or misbehaves, the meeting runs by hand, exactly as it does now.

## Privacy

The bot keeps an action log (`logs/actions.log`) with times and actions only, such as "admitted" or "slow chat: message deleted". It never writes down names or chat, and it never records audio or video. Names only appear in the private notes it sends the hosts inside Zoom.

Deleted messages are never kept or quoted anywhere, not even in incident drafts or reports, which only say why something was deleted. That's on purpose: quoting abuse to the team delivers it. A report saying "Pat is a ..." would hand the attacker's insult straight to Pat.

In the team chat, participants' names are left out unless the group turns on `names_in_team_chat`, because messages there pass through Telegram's or Meta's servers. Servants' own names are used. On Telegram, keep the bot's privacy mode on and never make it a group admin: then Telegram only delivers messages starting with "/" to it, so it can't read the team's conversation. Members can check this: the group's member list shows the bot "has no access to messages". The servant list ties chat accounts to meeting names, so it lives only in the private settings file.

## What's in the folder

- `safetybot/engine.py`: the rules. It has no Zoom code, so it can be read and tested on its own.
- `safetybot/team.py`: the team rules (co-host on request, lanes, watch flags, verification, Anchors, summaries). No Zoom or chat-app code either.
- `safetybot/engine_base.py`: small pieces both rule files share.
- `safetybot/messengers.py`: the Telegram and WhatsApp connections, behind one interface, so another app could be added.
- `safetybot/selfcheck.py`: checks the setup before a real meeting.
- `safetybot/report.py`: monthly counts from the action log.
- `tools/settings-builder.html`: a page that writes `config.toml` from plain questions. Open it in any browser; it works offline.
- `docs/test-checklist.md`: 88 tests for people to try in a practice meeting, with what should happen for each. `tools/checklist_pdf.py` turns it into a fillable PDF (needs `pip install reportlab`).
- `safetybot/zoombot.py`: the Zoom side. It joins, listens, and carries out what the rules decide.
- `safetybot/obf.py`: the sign-in Zoom requires before a bot can join (explained below).
- `safetybot/config.py`: reads the settings file.
- `safetybot/zak.py` and `safetybot/check_auth.py`: an older sign-in method Zoom no longer allows for bots. They're kept for reference.
- `config.example.toml`: every rule, list, and message, with on/off switches. The lists are empty here; each group fills in its own.
- `.env.example`: where the secret keys go.
- `Dockerfile` and `compose.yaml`: run the bot on a Mac inside Docker.
- `server/setup.sh` and `server/zoom-safety-bot.service`: install it on a server and keep it running.
- `tests/`: the tests. Run `python3 -m unittest discover tests` in this folder.

**Naming style.** Two styles show up in the code, on purpose. Names that come from Zoom's toolkit keep Zoom's own spelling, like `GetMeetingChatController` and `onChatStatusChangedNotificationCallback`, because they have to match Zoom exactly. Everything else, including every setting in `config.toml`, follows Python's usual style of lowercase words joined by underscores, like `chat_closed_minutes`. Please keep it that way in your copy: changing setting names breaks every group's settings file.

## How it gets into a meeting

Zoom requires three things:

1. **A Zoom app registered on the group's own Zoom account.** It's free and is never published. At marketplace.zoom.us: Develop, Build App, General App. Name it something neutral, like "Safety Helper". Turn on Meeting SDK, mark it as a meeting bot, set the redirect address to https://zoom.us, and add the scope user:read:token. Copy the Client ID and Client Secret into `.env`.
2. **A one-time approval.** A user on that Zoom account approves the app in a browser. The browser lands on zoom.us with `?code=` at the end of the address. Within a few minutes, run `python3 -m safetybot.obf CODE`. That saves a refresh token in `.env`.
3. **That user signed in to the meeting.** Zoom only lets the bot join while the approving user is present. This person is the Anchor. Then a host makes the bot co-host.

More Anchors: each approves the app once with `python3 -m safetybot.obf CODE 2` (then 3, and so on). When joining, the bot tries each Anchor's approval in turn, so whichever Anchor is in the meeting works. List the Anchors' screen names in `[meeting] anchors` so the bot protects them.

**Anchors outside the account.** A group can submit its own copy of the app to Zoom for approval as an unlisted app, set up with its own server and settings, so Anchors don't need to be users on the group's account. Some limits on that:

1. Zoom's review can take weeks. It needs a privacy policy, terms of use, a support contact, and a way for the reviewer to test the app.
2. Later changes to the app's permissions, features or description go back through review, so the group can't change it freely the way it can change a private app.
3. The approval belongs to the Zoom developer account that submitted it. When that person rotates out of service, it has to be handed over.
4. Whoever approves the app still has to be signed in and in the meeting. An Anchor is still needed.

Even so, the best practice is for Anchors to be users on the account. With the waiting room on as the required safety setting, Zoom can let users on the account skip it: in the waiting room settings, under who goes into the waiting room, choose "Users not in your account" (Zoom's wording may shift over time). Then any Anchor can come straight in and open the meeting, so opening is shared among all the Anchors instead of resting on one person.

To let the bot make co-hosts on request, it must be host: put the meeting's host key in `.env` as `ZOOM_HOST_KEY` and set `claim_host = true` and `[team] host_mode = "keep"`. Keep a human co-host in the meeting at all times: if the bot stops, Zoom hands host to someone else.

## Connecting the team chat

**Telegram** (recommended; outgoing connections only, nothing else to set up):

1. In Telegram, message @BotFather, send /newbot, and follow the steps. Put the key it gives you in `.env` as `TELEGRAM_BOT_TOKEN`. Don't paste it anywhere else.
2. Leave privacy mode on (the default). Add the bot to the team chat as a plain member, never an admin.
3. Put the chat's number in `[telegram] team_chat_ids` and turn `enabled` on. (Send /help in the chat; the self-check, or the bot's log, helps find the number.)
4. Each servant sends the bot /start once in a private chat. Add each servant's Telegram account number and exact Zoom screen name to `[telegram.servants]`.

**WhatsApp** (official Cloud API only): needs a Meta business account and a phone number used only for the bot. Alerts go one-to-one to each number in `team_numbers`. For commands, WhatsApp sends messages to a webhook, which needs a public https address pointing at `webhook_port`, so this realistically means a server. WhatsApp only allows free-form messages within 24 hours of a person's last message to the bot; outside that, alerts use an approved template (`alert_template`). Never use unofficial WhatsApp Web automation: it breaks WhatsApp's terms and Meta bans those numbers. Cost: the account is free, but Meta charges a fraction of a cent for each alert sent outside the 24-hour window, and pricing changes often, so check Meta's current WhatsApp pricing page. Budget for a phone number used only for the bot, and for commands, a small server. Telegram costs nothing.

Because the app stays on the group's own account, each group runs its own copy with its own keys and lists. Nobody else ever sees that group's meetings.

## Running it

**On a Mac, with Docker** (fine for a meeting or two a day, as long as the Mac stays awake):

1. Install Docker Desktop for Mac. In Settings, then General, turn on "Use Rosetta for x86_64/amd64 emulation on Apple Silicon".
2. In this folder, copy `config.example.toml` to `config.toml` and `.env.example` to `.env`, then fill them in.
3. In Terminal, in this folder: `docker compose up --build`. The first run takes several minutes.
4. Joining takes 1 to 2 minutes. It keeps running between meetings and rejoins on its own, as long as the Mac stays awake.
5. To stop it: press Control-C, then run `docker compose down`. The team chat is told it was turned off.

**On a server:** Ubuntu 24.04 on Intel or AMD (x86_64) with 2 processors and 2 to 4 GB of memory. ARM servers won't run Zoom's toolkit. No domain name or HTTPS is needed, because the bot only makes outgoing connections (WhatsApp commands are the exception, below). Copy the folder up, run `bash server/setup.sh`, fill in `/opt/safetybot/.env` and `/opt/safetybot/config.toml`, then `systemctl start zoom-safety-bot`.

The setup locks things down: only the bot's own user can read `.env`, `config.toml` and the logs folder, and the firewall lets in SSH and nothing else. Zoom's own debug log is off unless you turn on `zoom_debug_log` to chase a problem; it can hold participants' names.

**WhatsApp on a server** (only for WhatsApp commands; alerts need none of this): WhatsApp needs a public https address. Point a domain or subdomain at the server (a free one from a service like DuckDNS works), then:

1. `apt install caddy`
2. Put this in `/etc/caddy/Caddyfile`, with your own address and `webhook_port`: `bot.example.org { reverse_proxy 127.0.0.1:8080 }`, then `systemctl reload caddy`. Caddy gets the https certificate by itself.
3. `ufw allow 80,443/tcp`. Don't open `webhook_port` itself: the bot listens only inside the server, and Caddy passes messages to it.
4. In Meta's WhatsApp settings, the webhook address is `https://bot.example.org/`, with your `WHATSAPP_VERIFY_TOKEN`.

## Self-check

Before a real meeting, run the self-check. It reads the settings, tries the Zoom approval for each Anchor, checks the Telegram key, privacy mode and team chat, and the WhatsApp token, and says OK, PROBLEM or NOTE for each. It never prints a key.

- On a Mac: `docker compose run --rm safetybot /venv/bin/python -m safetybot.selfcheck`
- On a server, in the bot folder: `python3 -m safetybot.selfcheck`

## Testing it yourself

Use a practice meeting and a second device (a phone or iPad, joined as a guest) to play the disruptor. In the Zoom web settings, allow deleting chat messages and renaming in the waiting room. For a first test, set `action = "hold"` on the removal rules, so your test device goes back to the waiting room instead of being removed. Then try a chat flood, hand spam, a banned word, a link, and a duplicate name, and read `logs/actions.log`. Any line that says FAILED is something to fix. For everything else, use the full checklist in `docs/test-checklist.md`.

Never share `.env`, `config.toml`, or the `logs` folder.

## Getting help

There's no support desk. If you get stuck, an AI assistant you already use (ChatGPT, Claude, Gemini, or another) can usually help. Start a new chat, paste in the prompt below, then attach or paste this README and the file you're asking about.

Never paste in your `.env` file, your Client Secret, your refresh token, or anyone's name from a meeting. If you need to show a settings file, send `config.example.toml`, or blank out the lists in your own copy first.

The prompt:

> I'm a volunteer setting up "Safety Helper," a free Python bot that joins a Zoom meeting as co-host and helps with the waiting room and chat. It uses Zoom's Meeting SDK through the zoom-meeting-sdk Python package (version 0.0.28) and runs in Docker on a Mac, or on an Ubuntu 24.04 x86_64 server. I've attached its README and the file I'm asking about.
>
> My problem: [say what you tried, what you expected, and what happened instead. Copy any error message exactly.]
>
> Please help me in plain words, one step at a time, and wait for me to report back before going on. I'm not a programmer. If a step involves Zoom settings, tell me exactly where to click, and say so if you're not sure the setting still has that name. Don't ask me for my secret keys or tokens; I won't share them. If the fix means changing the code, show me the exact lines to change and explain what the change does before I make it. This bot is used in recovery meetings where anonymity matters, so don't suggest anything that records people, stores their names, or makes it harder for someone new to get into the meeting.


## License

MIT License (see `LICENSE`). Anyone may use, change, and share this, including in other projects, as long as the copyright and license notice stay with it. It comes with no warranty.
