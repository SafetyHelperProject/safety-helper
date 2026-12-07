"""Small shared pieces for engine.py and team.py: actions, people, timers, name matching."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


# ---------------------------------------------------------------- actions

@dataclass
class Action:
    kind: str                 # what to do; see zoombot.Bot.do for the list
    user_id: int = 0
    text: str = ""
    msg_id: str = ""
    flag: bool = False
    log: str = ""             # one line for the action log: times and actions, no names
    to: str = ""              # team chat address for team_reply, like "telegram:12345"


def act(kind, log="", **kw):
    return Action(kind=kind, log=log, **kw)


# ---------------------------------------------------------------- helpers

def normalize(text: str) -> str:
    """Make near-copies match: ignore case, spacing, punctuation and accents."""
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[\W_]+", "", t.lower())


@dataclass
class Timer:
    due: float
    kind: str
    user_id: int = 0
    text: str = ""


@dataclass
class Person:
    user_id: int
    name: str
    staff: bool = False       # host or co-host
