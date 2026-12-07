"""The OBF ("on behalf of") token Zoom requires before a bot can join a meeting.

One time: a signed-in user on the account approves the app in the browser.
Zoom sends the browser to the redirect URL (https://zoom.us) with ?code=...
at the end. Run, within a few minutes:

    python3 -m safetybot.obf CODE

That trades the code for a refresh token and saves it in .env as
ZOOM_OAUTH_REFRESH_TOKEN. Nothing secret is printed.

After that, get_obf(env, meeting_number) gets a fresh OBF token for each join.
Zoom hands out a new refresh token every time one is used, so the new one is
saved back to .env each time. The approving user must be in the meeting for
the bot to join with their token.

More than one Anchor: each Anchor approves the app once, into their own slot:

    python3 -m safetybot.obf CODE 2      (saved as ZOOM_OAUTH_REFRESH_TOKEN_2)

When joining, the bot tries slot 1, then 2, and so on, until one gets in, so
whichever Anchor is in the meeting is the one it uses.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

REDIRECT = "https://zoom.us"
ENV_PATH = os.path.join(os.getcwd(), ".env")


def _basic(env: dict) -> str:
    pair = f"{env['ZOOM_SDK_CLIENT_ID']}:{env['ZOOM_SDK_CLIENT_SECRET']}"
    return "Basic " + base64.b64encode(pair.encode()).decode()


def _token_call(env: dict, params: dict) -> dict:
    req = urllib.request.Request("https://zoom.us/oauth/token?" + urllib.parse.urlencode(params),
                                 method="POST", headers={"Authorization": _basic(env)})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def save_env_value(key: str, value: str, path: str = ENV_PATH):
    lines = open(path).read().split("\n") if os.path.exists(path) else []
    for i, line in enumerate(lines):
        if line.startswith(key + "="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    with open(path, "w") as f:
        f.write("\n".join(lines))
    os.chmod(path, 0o600)


def slot_key(slot: int = 1) -> str:
    return "ZOOM_OAUTH_REFRESH_TOKEN" if slot <= 1 else f"ZOOM_OAUTH_REFRESH_TOKEN_{slot}"


def slots(env: dict) -> list[int]:
    """The Anchor slots that have an approval saved, in order."""
    found = [1] if env.get(slot_key(1)) else []
    found += sorted(int(k.rsplit("_", 1)[1]) for k in env
                    if k.startswith("ZOOM_OAUTH_REFRESH_TOKEN_") and k.rsplit("_", 1)[1].isdigit() and env[k])
    return found


def exchange_code(env: dict, code: str, slot: int = 1) -> None:
    data = _token_call(env, {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT})
    save_env_value(slot_key(slot), data["refresh_token"])


def access_token(env: dict, slot: int = 1) -> str:
    key = slot_key(slot)
    data = _token_call(env, {"grant_type": "refresh_token", "refresh_token": env[key]})
    env[key] = data["refresh_token"]
    save_env_value(key, data["refresh_token"])
    return data["access_token"]


def get_obf(env: dict, meeting_number: str, slot: int = 1) -> str:
    if not env.get(slot_key(slot)):
        return ""
    token = access_token(env, slot)
    mid = "".join(c for c in str(meeting_number) if c.isdigit())
    req = urllib.request.Request(
        "https://api.zoom.us/v2/users/me/token?" + urllib.parse.urlencode({"type": "onbehalf", "meeting_id": mid}),
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r).get("token", "")


if __name__ == "__main__":
    from .config import load_env
    if len(sys.argv) not in (2, 3):
        raise SystemExit("Usage: python3 -m safetybot.obf CODE [SLOT]")
    code = sys.argv[1].split("code=")[-1].split("&")[0]   # a whole pasted address works too
    slot = int(sys.argv[2]) if len(sys.argv) == 3 else 1
    env = load_env(ENV_PATH)
    try:
        exchange_code(env, code, slot)
    except urllib.error.HTTPError as e:
        reason = e.read().decode(errors="replace")[:300]
        raise SystemExit(f"RESULT: Zoom refused the code ({e.code}): {reason}")
    env = load_env(ENV_PATH)
    try:
        access_token(env, slot)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"RESULT: saved, but the test refresh failed ({e.code}).")
    print(f"RESULT: approved. The refresh token is saved in .env as {slot_key(slot)} and works.")
