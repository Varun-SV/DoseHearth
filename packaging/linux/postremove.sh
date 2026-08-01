#!/bin/sh
set -eu

if command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload || true
fi

case "${1:-}" in
  remove|0)
    printf '%s\n' 'DoseHearth containers and /var/lib/dosehearth data were intentionally left in place.'
    ;;
esac
