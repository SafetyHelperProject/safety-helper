"""Counts from the action log, by month. No names: the log has none to give.

    python3 -m safetybot.report            this month
    python3 -m safetybot.report 2026-12    a given month

The team chat command /report [YYYY-MM] gives the same.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

# (label, test on the log line's text), checked in order; the first match counts
KINDS = [
    ("meetings joined", lambda t: t.startswith("in meeting")),
    ("times made co-host", lambda t: t == "bot became co-host"),
    ("times it lost co-host", lambda t: t.startswith("bot lost co-host")),
    ("people admitted", lambda t: t == "admitted"),
    ("removed", lambda t: "removed" in t and "FAILED" not in t and "draft" not in t),
    ("held or sent to the waiting room", lambda t: ("held" in t or "back to waiting room" in t) and "FAILED" not in t),
    ("chat messages deleted", lambda t: "deleted" in t and "FAILED" not in t),
    ("chat slow-down changes", lambda t: t.startswith("slow-down: now")),
    ("co-host requests granted", lambda t: t.startswith("co-host granted")),
    ("co-host requests refused", lambda t: t.startswith("co-host refused")),
    ("verification links sent", lambda t: t == "verification link sent"),
    ("late verification requests", lambda t: t == "late verification request answered"),
    ("FAILED lines (something to check)", lambda t: t.startswith("FAILED")),
]


def summarize(path: str, month: str = "") -> str:
    month = month or datetime.now().strftime("%Y-%m")
    counts = {label: 0 for label, _ in KINDS}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return f"No action log found, so no report for {month}."
    for line in lines:
        if not line.startswith(month):
            continue
        text = line[20:] if len(line) > 20 else ""
        for label, test in KINDS:
            if test(text):
                counts[label] += 1
                break
    parts = [f"{n} {label}" for label, n in counts.items() if n]
    if not parts:
        return f"Nothing in the action log for {month}."
    return f"Safety Helper report for {month}: " + "; ".join(parts) + "."


if __name__ == "__main__":
    path = os.environ.get("ACTION_LOG", os.path.join("logs", "actions.log"))
    print(summarize(path, sys.argv[1] if len(sys.argv) > 1 else ""))
