#!/usr/bin/env bash
# Sets up the safety bot on a fresh Ubuntu 24.04 server (Intel/AMD, not ARM).
# Run as root:  bash setup.sh
# It makes a "safetybot" user, installs everything in /opt/safetybot,
# and installs a service that keeps the bot running and restarts it.
set -euo pipefail

if [ "$(uname -m)" != "x86_64" ]; then
  echo "This server is $(uname -m). The Zoom toolkit needs an Intel/AMD (x86_64) server." >&2
  exit 1
fi

apt-get update
apt-get install -y python3 python3-venv python3-gi gir1.2-glib-2.0 \
  libglib2.0-0 libdbus-1-3 libgbm1 libgl1 libegl1 libx11-xcb1 libxcb-image0 libxcb-keysyms1 \
  libxcb-randr0 libxcb-shape0 libxcb-shm0 libxcb-xfixes0 libxcb-xtest0 libxfixes3 \
  libasound2t64 pulseaudio ufw

id safetybot >/dev/null 2>&1 || useradd --system --create-home --home-dir /opt/safetybot safetybot
cp -r "$(dirname "$0")/.."/safetybot "$(dirname "$0")/.."/requirements.txt /opt/safetybot/
[ -f /opt/safetybot/config.toml ] || cp "$(dirname "$0")/../config.example.toml" /opt/safetybot/config.toml
[ -f /opt/safetybot/.env ] || cp "$(dirname "$0")/../.env.example" /opt/safetybot/.env
mkdir -p /opt/safetybot/logs
# Only the bot's own user can read the keys, the settings (names on lists) and the logs.
chmod 600 /opt/safetybot/.env /opt/safetybot/config.toml
chmod 700 /opt/safetybot/logs

python3 -m venv --system-site-packages /opt/safetybot/venv
/opt/safetybot/venv/bin/pip install --upgrade pip
/opt/safetybot/venv/bin/pip install -r /opt/safetybot/requirements.txt
chown -R safetybot:safetybot /opt/safetybot

cp "$(dirname "$0")/zoom-safety-bot.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable zoom-safety-bot

# The bot only makes outgoing connections. Allow SSH in, nothing else.
# WhatsApp commands are the one exception: see "WhatsApp on a server" in the README
# (it opens 80 and 443 for Caddy, never the bot's webhook_port itself).
ufw allow OpenSSH
ufw --force enable

echo
echo "Installed. Next:"
echo "  1. nano /opt/safetybot/.env         (paste the Zoom app keys and refresh token)"
echo "  2. nano /opt/safetybot/config.toml  (meeting number, passcode, rules)"
echo "  3. systemctl start zoom-safety-bot"
echo "  4. journalctl -u zoom-safety-bot -f (watch it; Ctrl-C stops watching, not the bot)"
