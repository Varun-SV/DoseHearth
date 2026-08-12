#!/bin/sh
set -eu

printf '%s\n' \
  'DoseHearth Server was upgraded.' \
  'Restart the service when ready: sudo systemctl restart dosehearth.service'
