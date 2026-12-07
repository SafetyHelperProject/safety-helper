"""Reads config.toml (the rules and messages) and .env (the secrets)."""
from __future__ import annotations

import os

try:
    import tomllib            # Python 3.11 and later
except ModuleNotFoundError:   # older Python
    import tomli as tomllib


def load_config(path: str) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_env(path: str) -> dict:
    """KEY=value lines; real environment variables win."""
    env = {}
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items()
                if k in env or k.startswith(("ZOOM_", "TELEGRAM_", "WHATSAPP_", "VOA_"))})
    return env
