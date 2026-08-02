#!/bin/sh
set -eu

if command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload || true
fi

case "${1:-}" in
  remove|0)
    printf '%s\n' 'DoseHearth data in /var/lib/dosehearth was intentionally retained.'
    ;;
esac
