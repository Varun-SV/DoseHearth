#!/bin/sh
set -eu

install_dir=${QPKG_ROOT:-$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)}
data_dir="$install_dir/data"
pid_file="$data_dir/dosehearth.pid"
server="$install_dir/runtime/dosehearth-server"

case "${1:-}" in
  start)
    mkdir -p "$data_dir/logs"
    if [ -f "$pid_file" ] && kill -0 "$(cat "$pid_file")" 2>/dev/null; then
      exit 0
    fi
    "$server" serve --data-dir "$data_dir" \
      >>"$data_dir/logs/server.log" 2>>"$data_dir/logs/server-error.log" &
    printf '%s\n' "$!" > "$pid_file"
    ;;
  stop)
    if [ -f "$pid_file" ]; then
      kill "$(cat "$pid_file")" 2>/dev/null || true
      rm -f "$pid_file"
    fi
    ;;
  restart)
    "$0" stop
    "$0" start
    ;;
  status)
    [ -f "$pid_file" ] && kill -0 "$(cat "$pid_file")" 2>/dev/null
    ;;
  *)
    printf 'Usage: %s {start|stop|restart|status}\n' "$0" >&2
    exit 2
    ;;
esac
