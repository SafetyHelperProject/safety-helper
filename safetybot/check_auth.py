"""Checks the Zoom keys in .env by signing the bot in to Zoom's toolkit.
Doesn't join any meeting. Prints only success or the error, never the keys.
Run in Docker:  docker compose run --rm safetybot /venv/bin/python -m safetybot.check_auth"""
import os

import gi
import zoom_meeting_sdk as zoom

gi.require_version("GLib", "2.0")
from gi.repository import GLib  # noqa: E402

from .config import load_env  # noqa: E402
from .zoombot import sdk_jwt  # noqa: E402

env = load_env(os.path.join(os.getcwd(), ".env"))
cid, secret = env.get("ZOOM_SDK_CLIENT_ID"), env.get("ZOOM_SDK_CLIENT_SECRET")
if not cid or not secret:
    raise SystemExit("RESULT: the Client ID or Client Secret is empty in .env")

loop = GLib.MainLoop()
p = zoom.InitParam()
p.strWebDomain = "https://zoom.us"
p.strSupportUrl = "https://zoom.us"
p.emLanguageID = zoom.SDK_LANGUAGE_ID.LANGUAGE_English
zoom.InitSDK(p)
auth = zoom.CreateAuthService()


def done(result):
    if result == zoom.AUTHRET_SUCCESS:
        print("RESULT: Zoom accepted the keys. The bot can sign in.", flush=True)
    else:
        print(f"RESULT: Zoom refused the keys ({result}). Check the Client ID and Secret.", flush=True)
    loop.quit()


ev = zoom.AuthServiceEventCallbacks(onAuthenticationReturnCallback=done)
auth.SetEvent(ev)
ctx = zoom.AuthContext()
ctx.jwt_token = sdk_jwt(cid, secret)
auth.SDKAuth(ctx)
GLib.timeout_add(60000, lambda: (print("RESULT: no answer from Zoom within a minute", flush=True), loop.quit()))
loop.run()
