#!/bin/sh
set -eu

case "${1:-}" in
  remove|0)
    if command -v systemctl >/dev/null 2>&1; then
      systemctl stop dosehearth.service >/dev/null 2>&1 || true
      systemctl disable dosehearth.service >/dev/null 2>&1 || true
    fi
    ;;
esac
