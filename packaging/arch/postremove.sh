#!/bin/sh
set -eu

if command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload >/dev/null 2>&1 || true
fi
printf '%s\n' 'DoseHearth data in /var/lib/dosehearth was intentionally retained.'
