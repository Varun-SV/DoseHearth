#!/bin/sh
set -eu

printf '%s\n' \
  'DoseHearth Server is installed; Docker is not required.' \
  'Arch convention leaves packaged services disabled by default.' \
  'Enable and start it when ready: sudo systemctl enable --now dosehearth.service'
