#!/usr/bin/env bash
# Aperio v2 installer wrapper. The shared implementation is install.py;
# this script only finds Python 3 and forwards its arguments and exit
# code. Run ./install.sh with no options for a plain install.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! command -v python3 >/dev/null 2>&1; then
  echo "install.sh: Python 3.10 or newer is required. Install Python 3, then run ./install.sh again." >&2
  exit 2
fi
exec python3 "$ROOT/install.py" --layout posix "$@"
