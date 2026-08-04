#!/bin/sh
set -eu

if ! getent group dosehearth >/dev/null 2>&1; then
  groupadd --system dosehearth
fi
if ! getent passwd dosehearth >/dev/null 2>&1; then
  useradd --system --gid dosehearth --home-dir /var/lib/dosehearth \
    --shell /usr/sbin/nologin dosehearth
fi

install -d -m 0750 -o dosehearth -g dosehearth /var/lib/dosehearth

if command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload
  systemctl enable --now dosehearth.service
fi

printf '%s\n' \
  'DoseHearth Server is installed; Docker is not required.' \
  'Open http://127.0.0.1:8765 or run: dosehearth status'
