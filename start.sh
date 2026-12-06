#!/bin/bash
# One command to run the live dashboard:   ./start.sh
# Then open http://localhost:8000
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q -r requirements.txt
exec .venv/bin/python scripts/serve.py "$@"
