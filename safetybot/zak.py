"""Optional: a ZAK token, so the bot can join meetings that only allow
signed-in Zoom users. Uses a Server-to-Server OAuth app on the same Zoom
account (scope user:read:zak:admin). Leave the ZOOM_S2S_* lines out of .env
if the meeting doesn't require sign-in."""
from __future__ import annotations

import base64
import json
import urllib.parse
import urllib.request


def get_zak(env: dict) -> str:
    acct, cid, secret, user = (env.get("ZOOM_S2S_ACCOUNT_ID"), env.get("ZOOM_S2S_CLIENT_ID"),
                               env.get("ZOOM_S2S_CLIENT_SECRET"), env.get("ZOOM_ZAK_USER"))
    if not all((acct, cid, secret, user)):
        return ""
    basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    req = urllib.request.Request(
        "https://zoom.us/oauth/token?" + urllib.parse.urlencode({"grant_type": "account_credentials", "account_id": acct}),
        method="POST", headers={"Authorization": f"Basic {basic}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        token = json.load(r)["access_token"]
    req = urllib.request.Request(
        f"https://api.zoom.us/v2/users/{urllib.parse.quote(user)}/token?type=zak",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r).get("token", "")
