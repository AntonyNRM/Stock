#!/bin/bash
# Set up the app on a new Mac or Linux computer:   ./setup.sh     (options: see scripts/setup_computer.py)
set -e
cd "$(dirname "$0")"
PY="$(command -v python3.13 || command -v python3.12 || command -v python3.11 || command -v python3 || true)"
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "Python 3.10 or newer is needed: https://www.python.org/downloads/"; exit 1
fi
[ -x .venv/bin/python ] || "$PY" -m venv .venv
echo "Installing packages ..."
.venv/bin/python -m pip install -q -r requirements.txt
exec .venv/bin/python scripts/setup_computer.py "$@"
