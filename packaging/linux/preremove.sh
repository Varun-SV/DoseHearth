#!/bin/sh
set -eu

case "${1:-}" in
  remove|0)
    if command -v systemctl >/dev/null 2>&1; then
      systemctl disable dosehearth >/dev/null 2>&1 || true
    fi
    ;;
esac
