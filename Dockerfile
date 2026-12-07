# The safety bot in a box, for testing on a Mac (or anywhere Docker runs).
# The Zoom toolkit only runs on Intel/AMD Linux, so this always builds as
# linux/amd64; on an Apple-chip Mac, Docker imitates Intel (slower, but fine for a test).
FROM --platform=linux/amd64 ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates tzdata python3 python3-venv python3-gi gir1.2-glib-2.0 \
      libglib2.0-0 libdbus-1-3 libgbm1 libgl1 libegl1 libx11-xcb1 libxcb-image0 libxcb-keysyms1 \
      libxcb-randr0 libxcb-shape0 libxcb-shm0 libxcb-xfixes0 libxcb-xtest0 libxfixes3 \
      libasound2t64 pulseaudio \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /bot
COPY requirements.txt .
RUN python3 -m venv --system-site-packages /venv \
    && /venv/bin/pip install --no-cache-dir -r requirements.txt
COPY safetybot ./safetybot

# config.toml and .env are NOT built in; they're attached when it runs (see compose.yaml)
ENV ACTION_LOG=/bot/logs/actions.log
# The WhatsApp webhook listens on every address inside the box; compose.yaml decides who reaches it.
ENV WEBHOOK_HOST=0.0.0.0
CMD ["/venv/bin/python", "-m", "safetybot.zoombot"]
