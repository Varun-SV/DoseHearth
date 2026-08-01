#!/bin/sh
set -eu

if command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload || true
fi

printf '%s\n' \
  'DoseHearth server setup files were installed.' \
  'Docker Engine with Compose v2 is required.' \
  'Run: sudo DOSEHEARTH_HOME=/var/lib/dosehearth dosehearth setup' \
  'Then optionally enable startup: sudo systemctl enable dosehearth'
